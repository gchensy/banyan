"""Master drafts and their platform variants (docs/05 §2–§3, docs/03 §5.1–§5.2).

Variant states: ``empty`` → ``draft`` → ``valid`` → ``approved``. Every write (by a person or a
token) bumps ``version``, clears the approval and re-validates; only a person can approve, and only
the version they looked at. Writes from tokens set ``agent_modified_at`` until a person approves.
"""

import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy import CursorResult, delete, exists, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from .. import audit
from ..actors import Actor
from ..clock import utcnow
from ..db.search import full_text_search
from ..errors import ApiError, human_only, not_found
from ..models import CONTENT_TYPES, Content, ContentVariant, Material, VariantMedia
from ..platforms.registry import get_platform
from ..platforms.rules import (
    Issue,
    MediaItem,
    Validation,
    VariantDraft,
    clean_tags,
    compose_body,
    validate,
)
from . import publishing, wordlists
from .scope import get_owned, owned

MAX_TOPICS = 20
MAX_THREAD = 25
ATTACHABLE = ("image", "video")
EDITABLE = ("title", "summary", "body_md", "source_ref")


@dataclass(frozen=True)
class ContentFilter:
    status: str | None = None
    content_type: str | None = None
    platform: str | None = None
    q: str | None = None
    from_idea: bool = False  # only contents written from an idea (the ideas board)
    limit: int = 20
    offset: int = 0


@dataclass(frozen=True)
class MediaRef:
    material_id: uuid.UUID
    role: str = "inline"


@dataclass(frozen=True)
class VariantInput:
    """A whole variant, as written by PUT (fields left out are written as empty)."""

    title: str = ""
    body: str = ""
    tags: Sequence[str] = ()
    extra: dict[str, Any] = field(default_factory=dict)
    media: Sequence[MediaRef] = ()


# --- helpers -------------------------------------------------------------------------------------


def _check_content_type(content_type: str) -> None:
    if content_type not in CONTENT_TYPES:
        raise ApiError(422, "INVALID_CONTENT_TYPE", f"Content types are {', '.join(CONTENT_TYPES)}")


def _check_platform(platform: str, content_type: str) -> None:
    capability = get_platform(platform)
    if capability is None:
        raise ApiError(422, "UNKNOWN_PLATFORM", f"Unknown platform '{platform}'", {"platform": platform})
    if capability.rules(content_type) is None:
        raise ApiError(
            422,
            "UNSUPPORTED_CONTENT_TYPE",
            f"{capability.name_en} does not take '{content_type}' posts",
            {"platform": platform, "content_type": content_type, "supported": list(capability.content_types)},
        )


def _version_conflict(current: int | None) -> ApiError:
    return ApiError(
        409,
        "VERSION_CONFLICT",
        "The variant changed since you loaded it; reload and apply your edit again",
        {"current_version": current},
    )


def _updated(result: Any) -> int:
    return int(result.rowcount) if isinstance(result, CursorResult) else 0


def _thread(extra: dict[str, Any]) -> list[str]:
    thread = extra.get("thread", [])
    if not isinstance(thread, list) or not all(isinstance(item, str) for item in thread):
        raise ApiError(422, "INVALID_THREAD", "extra.thread must be a list of strings")
    if len(thread) > MAX_THREAD:
        raise ApiError(422, "INVALID_THREAD", f"A thread has at most {MAX_THREAD} follow-up posts")
    return thread


def _materials(session: Session, actor: Actor, refs: Sequence[MediaRef]) -> dict[uuid.UUID, Material]:
    """The attached materials, which must be the actor's own images or videos."""
    ids = {ref.material_id for ref in refs}
    if not ids:
        return {}
    rows = session.scalars(
        owned(
            select(Material).where(Material.id.in_(ids), Material.deleted_at.is_(None)),
            Material.owner_id,
            actor,
        )
    ).all()
    found = {m.id: m for m in rows}
    for ref in refs:
        material = found.get(ref.material_id)
        if material is None:
            raise ApiError(422, "INVALID_MEDIA", "Material not found", {"material_id": str(ref.material_id)})
        if material.kind not in ATTACHABLE:
            raise ApiError(
                422,
                "INVALID_MEDIA",
                "Only images and videos can be attached to a post",
                {"material_id": str(ref.material_id), "kind": material.kind},
            )
    return found


def _run_validation(
    session: Session,
    actor: Actor,
    platform: str,
    content_type: str,
    data: VariantInput,
    materials: dict[uuid.UUID, Material],
) -> Validation:
    sensitive, commercial = wordlists.terms_for(session, actor)
    media = [
        MediaItem(
            kind=materials[ref.material_id].kind,  # type: ignore[arg-type]
            role=ref.role,  # type: ignore[arg-type]
            width=materials[ref.material_id].width,
            height=materials[ref.material_id].height,
        )
        for ref in data.media
    ]
    draft = VariantDraft(
        content_type,
        title=data.title,
        body=data.body,
        tags=list(data.tags),
        thread=_thread(data.extra),
        media=media,
    )
    return validate(platform, draft, sensitive_terms=sensitive, commercial_terms=commercial)


def validation_json(result: Validation) -> dict[str, Any]:
    return {
        "ok": result.ok,
        "issues": [asdict(issue) for issue in result.issues],
        "checked_at": utcnow().isoformat(),
    }


def _store(variant: ContentVariant, result: Validation) -> None:
    variant.validation = validation_json(result)
    variant.validation_ok = result.ok
    variant.word_count = dict(result.word_count)
    variant.status = "valid" if result.ok else "draft"


def _stored_input(variant: ContentVariant) -> VariantInput:
    return VariantInput(
        title=variant.title,
        body=variant.body,
        tags=list(variant.tags),
        extra=dict(variant.extra),
        media=[MediaRef(m.material_id, m.role) for m in variant.media],
    )


def validate_stored(session: Session, actor: Actor, variant: ContentVariant, content_type: str) -> Validation:
    """Validate a stored variant. An attachment deleted from the library since it was attached is a
    blocking issue on the variant, not an error for the whole request: the variant still exists and
    the person needs to see what to fix."""
    stored = _stored_input(variant)
    ids = {ref.material_id for ref in stored.media}
    present = (
        {
            m.id: m
            for m in session.scalars(
                owned(
                    select(Material).where(Material.id.in_(ids), Material.deleted_at.is_(None)),
                    Material.owner_id,
                    actor,
                )
            )
        }
        if ids
        else {}
    )
    missing = [i for i, ref in enumerate(stored.media) if ref.material_id not in present]
    kept = VariantInput(
        title=stored.title,
        body=stored.body,
        tags=stored.tags,
        extra=stored.extra,
        media=[ref for ref in stored.media if ref.material_id in present],
    )
    result = _run_validation(session, actor, variant.platform_code, content_type, kept, present)
    if not missing:
        return result
    gone = [
        Issue("block", "media_missing", "An attached file was deleted from the library", f"media[{i}]")
        for i in missing
    ]
    return Validation(False, gone + result.issues, result.word_count)


def rendered_body(variant: ContentVariant) -> str:
    """The body as it will be posted (in-body tags appended), for previews and copy-paste."""
    capability = get_platform(variant.platform_code)
    rules = capability.rules(variant.content.content_type) if capability else None
    if rules is None:
        return variant.body
    return compose_body(variant.body, clean_tags(variant.tags), rules.tag_syntax)


# --- contents ------------------------------------------------------------------------------------


def create_content(
    session: Session,
    actor: Actor,
    *,
    content_type: str,
    title: str = "",
    summary: str = "",
    body_md: str = "",
    topics: Sequence[str] = (),
    platforms: Sequence[str] = (),
    source_ref: str | None = None,
    idea_id: uuid.UUID | None = None,
    ip: str | None = None,
) -> Content:
    _check_content_type(content_type)
    codes = list(dict.fromkeys(platforms))
    for code in codes:
        _check_platform(code, content_type)
    topics_clean = clean_tags(topics)
    if len(topics_clean) > MAX_TOPICS:
        raise ApiError(422, "TOO_MANY_TOPICS", f"At most {MAX_TOPICS} topics")
    content = Content(
        owner_id=actor.user_id,
        content_type=content_type,
        title=title.strip(),
        summary=summary.strip(),
        body_md=body_md,
        topics=topics_clean,
        source_ref=(source_ref or "").strip() or None,
        idea_id=idea_id,
    )
    session.add(content)
    for code in codes:
        session.add(ContentVariant(content=content, platform_code=code))
    session.flush()
    audit.record(
        session,
        actor,
        "content.created",
        target_type="content",
        target_id=content.id,
        ip=ip,
        platforms=codes,
    )
    return content


def get_content(session: Session, actor: Actor, content_id: uuid.UUID) -> Content:
    content = get_owned(session, Content, content_id, Content.owner_id, actor, what="Content")
    if content.deleted_at is not None:
        raise not_found("Content")
    return content


def list_contents(session: Session, actor: Actor, flt: ContentFilter) -> tuple[list[Content], int]:
    query = owned(select(Content).where(Content.deleted_at.is_(None)), Content.owner_id, actor)
    if flt.status is not None:
        query = query.where(Content.status == flt.status)
    if flt.content_type is not None:
        query = query.where(Content.content_type == flt.content_type)
    if flt.platform is not None:
        query = query.where(
            exists().where(
                ContentVariant.content_id == Content.id, ContentVariant.platform_code == flt.platform
            )
        )
    if flt.q:
        match = full_text_search(
            session,
            Content.id,
            (Content.title, Content.summary, Content.body_md),
            flt.q,
            fts_table="contents_fts",
        )
        if match is not None:
            query = query.where(match)
    if flt.from_idea:
        query = query.where(Content.idea_id.is_not(None))
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.options(selectinload(Content.variants))
        .order_by(Content.updated_at.desc(), Content.id.desc())
        .limit(flt.limit)
        .offset(flt.offset)
    ).all()
    return list(rows), total


def update_content(
    session: Session,
    actor: Actor,
    content_id: uuid.UUID,
    changes: dict[str, Any],
    *,
    ip: str | None = None,
) -> Content:
    content = get_content(session, actor, content_id)
    applied: list[str] = []
    for name in EDITABLE:
        if name in changes and changes[name] is not None:
            value = changes[name] if name == "body_md" else str(changes[name]).strip()
            if name == "source_ref":
                value = value or None
            if getattr(content, name) != value:
                setattr(content, name, value)
                applied.append(name)
    if changes.get("topics") is not None:
        topics = clean_tags(changes["topics"])
        if len(topics) > MAX_TOPICS:
            raise ApiError(422, "TOO_MANY_TOPICS", f"At most {MAX_TOPICS} topics")
        if topics != content.topics:
            content.topics = topics
            applied.append("topics")
    new_type = changes.get("content_type")
    if new_type is not None and new_type != content.content_type:
        _change_type(session, actor, content, new_type)
        applied.append("content_type")
    new_status = changes.get("status")
    if new_status is not None:
        # People archive and restore; "published" is set by the first successful publish (§5.1).
        target = (
            "archived" if new_status == "archived" else ("published" if content.published_at else "draft")
        )
        if target != content.status:
            content.status = target
            applied.append("status")
    if applied:
        content.updated_at = utcnow()
        audit.record(
            session,
            actor,
            "content.updated",
            target_type="content",
            target_id=content.id,
            ip=ip,
            fields=applied,
        )
    return content


def _change_type(session: Session, actor: Actor, content: Content, new_type: str) -> None:
    """The content type decides which rules every variant is checked against, so changing it is a
    write to every variant: re-validated, approval cleared, version bumped."""
    _check_content_type(new_type)
    variants = list(content.variants)
    for variant in variants:
        _check_platform(variant.platform_code, new_type)
    content.content_type = new_type
    for variant in variants:
        if variant.status == "empty":
            continue
        _bump(session, variant, variant.version)
        _store(variant, validate_stored(session, actor, variant, new_type))
        publishing.reset_for_variant(session, variant.id)
        _clear_approval(variant, actor)


def delete_content(session: Session, actor: Actor, content_id: uuid.UUID, *, ip: str | None = None) -> None:
    """Soft delete: publish history keeps pointing at it (docs/03 §4.D)."""
    content = get_content(session, actor, content_id)
    content.deleted_at = utcnow()
    audit.record(session, actor, "content.deleted", target_type="content", target_id=content.id, ip=ip)


# --- variants ------------------------------------------------------------------------------------


def get_variant(session: Session, actor: Actor, content_id: uuid.UUID, platform: str) -> ContentVariant:
    content = get_content(session, actor, content_id)
    variant = session.scalar(
        select(ContentVariant).where(
            ContentVariant.content_id == content.id, ContentVariant.platform_code == platform
        )
    )
    if variant is None:
        raise not_found("Variant")
    return variant


def _bump(session: Session, variant: ContentVariant, expected: int) -> None:
    """version += 1, but only if nobody else wrote since ``expected`` was read. On PostgreSQL the
    UPDATE waits for a concurrent writer and then re-checks the condition, so one of two racing
    writes gets the conflict instead of silently overwriting the other."""
    result = session.execute(
        update(ContentVariant)
        .where(ContentVariant.id == variant.id, ContentVariant.version == expected)
        .values(version=expected + 1)
    )
    if _updated(result) != 1:
        session.refresh(variant)
        raise _version_conflict(variant.version)


def _clear_approval(variant: ContentVariant, actor: Actor) -> None:
    variant.approved_by = None
    variant.approved_at = None
    if not actor.is_human:
        # Stays set through later human edits: only an approval clears it (docs/08 §4.2).
        variant.agent_modified_at = utcnow()


def write_variant(
    session: Session,
    actor: Actor,
    content_id: uuid.UUID,
    platform: str,
    data: VariantInput,
    *,
    expected_version: int,
    ip: str | None = None,
) -> ContentVariant:
    content = get_content(session, actor, content_id)
    _check_platform(platform, content.content_type)
    variant = session.scalar(
        select(ContentVariant).where(
            ContentVariant.content_id == content.id, ContentVariant.platform_code == platform
        )
    )
    # A stale writer hears about the conflict first: fixing its input would not help it.
    current = variant.version if variant is not None else 0
    if current != expected_version:
        raise _version_conflict(variant.version if variant is not None else None)
    materials = _materials(session, actor, data.media)
    result = _run_validation(session, actor, platform, content.content_type, data, materials)

    if variant is None:
        # A platform added by its first write: the version it was "loaded" at is 0.
        variant = ContentVariant(content_id=content.id, platform_code=platform, version=1)
        session.add(variant)
        try:
            session.flush()
        except IntegrityError as error:
            raise _version_conflict(None) from error
    else:
        _bump(session, variant, expected_version)
        session.execute(delete(VariantMedia).where(VariantMedia.variant_id == variant.id))
        # Unsubmitted publish targets wait for this new version to be approved (docs/03 §5.4).
        publishing.reset_for_variant(session, variant.id)

    variant.title = data.title.strip()
    variant.body = data.body
    variant.tags = clean_tags(data.tags)
    variant.extra = dict(data.extra)
    session.add_all(
        VariantMedia(variant_id=variant.id, material_id=ref.material_id, position=i, role=ref.role)
        for i, ref in enumerate(data.media)
    )
    if _is_empty(data):
        # Nothing written (a platform just added, or a variant cleared): ``empty``, not a draft
        # with a "the post is empty" error (docs/03 §5.2).
        variant.status, variant.validation, variant.validation_ok, variant.word_count = (
            "empty",
            None,
            False,
            {},
        )
    else:
        _store(variant, result)
    _clear_approval(variant, actor)
    content.updated_at = utcnow()
    session.flush()
    session.expire(variant, ["media"])
    audit.record(
        session,
        actor,
        "variant.written",
        target_type="content_variant",
        target_id=variant.id,
        ip=ip,
        content_id=str(content.id),
        platform=platform,
        version=variant.version,
        ok=result.ok,
    )
    return variant


@dataclass(frozen=True)
class Checked:
    validation: Validation
    rendered_body: str  # the body as it would be posted, for the editor's preview and count


def _render(platform: str, content_type: str, data: VariantInput) -> str:
    capability = get_platform(platform)
    rules = capability.rules(content_type) if capability else None
    if rules is None:
        return data.body
    return compose_body(data.body, clean_tags(data.tags), rules.tag_syntax)


def check_variant(
    session: Session,
    actor: Actor,
    content_id: uuid.UUID,
    platform: str,
    data: VariantInput | None = None,
) -> Checked:
    """Validate without writing: the stored variant, or a draft the editor has not saved yet."""
    content = get_content(session, actor, content_id)
    _check_platform(platform, content.content_type)
    if data is None:
        variant = get_variant(session, actor, content_id, platform)
        result = validate_stored(session, actor, variant, content.content_type)
        return Checked(result, _render(platform, content.content_type, _stored_input(variant)))
    result = _run_validation(
        session, actor, platform, content.content_type, data, _materials(session, actor, data.media)
    )
    return Checked(result, _render(platform, content.content_type, data))


def _is_empty(data: VariantInput) -> bool:
    # An extra with only empty values (an X thread with no posts) holds nothing either.
    filled_extra = any(value not in (None, "", [], {}) for value in data.extra.values())
    return not (data.title.strip() or data.body.strip() or data.tags or data.media or filled_extra)


def approve_variant(
    session: Session,
    actor: Actor,
    content_id: uuid.UUID,
    platform: str,
    *,
    expected_version: int,
    ip: str | None = None,
) -> ContentVariant:
    """A person signs off on exactly the version they reviewed (docs/08 §4.1: tokens never can,
    or an agent could approve its own edits)."""
    if not actor.is_human:
        raise human_only()
    variant = get_variant(session, actor, content_id, platform)
    if variant.version != expected_version:
        raise _version_conflict(variant.version)
    if variant.status == "approved":
        return variant
    if variant.status != "valid":
        raise ApiError(
            409,
            "VARIANT_NOT_VALID",
            "Only a variant that passed validation can be approved",
            {"status": variant.status},
        )
    # Re-check now: materials may have been deleted or the word lists changed since the write.
    result = validate_stored(session, actor, variant, variant.content.content_type)
    if not result.ok:
        raise ApiError(
            409,
            "VARIANT_NOT_VALID",
            "The variant no longer passes validation; save it again to see why",
            validation_json(result),
        )
    _store(variant, result)  # fresh hints (e.g. a newly listed word) show on the approved variant
    was_agent_modified = variant.agent_modified_at is not None
    now = utcnow()
    approved = session.execute(
        update(ContentVariant)
        .where(
            ContentVariant.id == variant.id,
            ContentVariant.version == expected_version,
            ContentVariant.status == "valid",
        )
        .values(status="approved", approved_by=actor.user_id, approved_at=now, agent_modified_at=None)
    )
    if _updated(approved) != 1:
        session.refresh(variant)
        raise _version_conflict(variant.version)
    publishing.redispatch_for_variant(session, variant)  # targets waiting for this approval prefill now
    audit.record(
        session,
        actor,
        "variant.approved",
        target_type="content_variant",
        target_id=variant.id,
        ip=ip,
        platform=platform,
        version=expected_version,
        agent_modified=was_agent_modified,
    )
    return variant


def unapprove_variant(
    session: Session, actor: Actor, content_id: uuid.UUID, platform: str, *, ip: str | None = None
) -> ContentVariant:
    if not actor.is_human:
        raise human_only()
    variant = get_variant(session, actor, content_id, platform)
    if variant.status != "approved":
        return variant
    session.execute(
        update(ContentVariant)
        .where(ContentVariant.id == variant.id, ContentVariant.status == "approved")
        .values(status="valid", approved_by=None, approved_at=None)
    )
    # Withdrawn approval: prefilled targets go back to waiting, as after an edit.
    publishing.reset_for_variant(session, variant.id)
    audit.record(
        session,
        actor,
        "variant.unapproved",
        target_type="content_variant",
        target_id=variant.id,
        ip=ip,
        platform=platform,
    )
    return variant


def delete_variant(
    session: Session,
    actor: Actor,
    content_id: uuid.UUID,
    platform: str,
    *,
    expected_version: int,
    ip: str | None = None,
) -> None:
    """Drop a platform from the content."""
    variant = get_variant(session, actor, content_id, platform)
    if publishing.has_targets(session, variant.id):
        # Publish history points at it; a platform that was ever sent stays.
        raise ApiError(409, "VARIANT_IN_USE", "This variant is part of a publish job and cannot be removed")
    _bump(session, variant, expected_version)  # refuses a delete over an edit the caller has not seen
    session.execute(delete(VariantMedia).where(VariantMedia.variant_id == variant.id))
    session.delete(variant)
    audit.record(
        session,
        actor,
        "variant.deleted",
        target_type="content_variant",
        target_id=variant.id,
        ip=ip,
        content_id=str(content_id),
        platform=platform,
    )
