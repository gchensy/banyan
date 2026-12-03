"""Contents and their platform variants (docs/09 §2). Variant writes need ``If-Match: <version>``."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Body, Header, Query, Request, Response, status
from sqlalchemy.orm import object_session

from ..deps import Reader, ReadSession, Writer, WriteSession, client_ip
from ..errors import ApiError
from ..models import Content, ContentVariant
from ..platforms.rules import Validation
from ..schemas.common import Page
from ..schemas.contents import (
    CheckOut,
    ContentCreateIn,
    ContentListItem,
    ContentOut,
    ContentStatus,
    ContentType,
    ContentUpdateIn,
    IssueOut,
    ValidationOut,
    VariantIn,
    VariantMediaOut,
    VariantOut,
    VariantSummary,
)
from ..services import contents, publishing
from ..services.contents import MediaRef, VariantInput

router = APIRouter(prefix="/contents", tags=["contents"])

IfMatch = Annotated[str | None, Header(description='The variant version you read, e.g. 3 or "3"')]


def expected_version(header: str | None) -> int:
    if header is None:
        raise ApiError(428, "PRECONDITION_REQUIRED", "Send If-Match with the version you read")
    value = header.strip().removeprefix("W/").strip('"')
    if not value.isdigit():
        raise ApiError(422, "INVALID_IF_MATCH", "If-Match must be a variant version number")
    return int(value)


def variant_out(variant: ContentVariant, targets: dict[str, int] | None = None) -> VariantOut:
    return VariantOut(
        id=variant.id,
        platform_code=variant.platform_code,
        title=variant.title,
        body=variant.body,
        rendered_body=contents.rendered_body(variant),
        tags=list(variant.tags),
        extra=dict(variant.extra),
        media=[
            VariantMediaOut(
                material_id=m.material_id,
                role=m.role,  # type: ignore[arg-type]
                position=m.position,
                kind=m.material.kind,
                title=m.material.title,
                width=m.material.width,
                height=m.material.height,
            )
            for m in variant.media
        ],
        status=variant.status,  # type: ignore[arg-type]
        version=variant.version,
        validation=ValidationOut.model_validate(variant.validation) if variant.validation else None,
        validation_ok=variant.validation_ok,
        word_count=dict(variant.word_count),
        agent_modified_at=variant.agent_modified_at,
        approved_by=variant.approved_by,
        approved_at=variant.approved_at,
        targets=targets if targets is not None else _states(variant),
        created_at=variant.created_at,
        updated_at=variant.updated_at,
    )


def _states(variant: ContentVariant) -> dict[str, int]:
    session = object_session(variant)
    return publishing.target_states(session, [variant.id])[variant.id] if session is not None else {}


def content_out(content: Content) -> ContentOut:
    session = object_session(content)
    counts = (
        publishing.target_states(session, [v.id for v in content.variants]) if session is not None else {}
    )
    return ContentOut.model_validate(
        {
            **{k: getattr(content, k) for k in ContentOut.model_fields if k != "variants"},
            "variants": [
                variant_out(v, counts.get(v.id, {}))
                for v in sorted(content.variants, key=lambda v: v.platform_code)
            ],
        }
    )


def _list_item(content: Content) -> ContentListItem:
    summaries = [
        VariantSummary(
            platform_code=v.platform_code,
            status=v.status,  # type: ignore[arg-type]
            version=v.version,
            validation_ok=v.validation_ok,
            agent_modified=v.agent_modified_at is not None,
        )
        for v in content.variants
    ]
    fields = {k: getattr(content, k) for k in ContentListItem.model_fields if k != "variants"}
    return ContentListItem.model_validate({**fields, "variants": summaries})


def _validation_out(result: Validation) -> ValidationOut:
    data = contents.validation_json(result)
    return ValidationOut(
        ok=data["ok"],
        issues=[IssueOut.model_validate(i) for i in data["issues"]],
        checked_at=data["checked_at"],
    )


def _input(body: VariantIn) -> VariantInput:
    return VariantInput(
        title=body.title,
        body=body.body,
        tags=body.tags,
        extra=body.extra,
        media=[MediaRef(m.material_id, m.role) for m in body.media],
    )


def _with_etag(response: Response, variant: ContentVariant) -> None:
    response.headers["ETag"] = f'"{variant.version}"'


# --- contents ------------------------------------------------------------------------------------


@router.get("", response_model=Page[ContentListItem])
def list_contents(
    actor: Reader,
    session: ReadSession,
    status_: ContentStatus | None = Query(default=None, alias="status"),
    content_type: ContentType | None = None,
    platform: str | None = None,
    q: str | None = Query(default=None, max_length=200),
    from_idea: bool = Query(default=False, description="Only contents written from an idea"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> Page[ContentListItem]:
    flt = contents.ContentFilter(
        status=status_,
        content_type=content_type,
        platform=platform,
        q=q,
        from_idea=from_idea,
        limit=limit,
        offset=offset,
    )
    rows, total = contents.list_contents(session, actor, flt)
    return Page[ContentListItem](items=[_list_item(r) for r in rows], total=total)


@router.post("", response_model=ContentOut, status_code=status.HTTP_201_CREATED)
def create_content(
    body: ContentCreateIn, actor: Writer, request: Request, session: WriteSession
) -> ContentOut:
    content = contents.create_content(
        session,
        actor,
        content_type=body.content_type,
        title=body.title,
        summary=body.summary,
        body_md=body.body_md,
        topics=body.topics,
        platforms=body.platforms,
        source_ref=body.source_ref,
        ip=client_ip(request),
    )
    session.commit()
    return content_out(content)


@router.get("/{content_id}", response_model=ContentOut)
def get_content(content_id: uuid.UUID, actor: Reader, session: ReadSession) -> ContentOut:
    return content_out(contents.get_content(session, actor, content_id))


@router.patch("/{content_id}", response_model=ContentOut)
def update_content(
    content_id: uuid.UUID, body: ContentUpdateIn, actor: Writer, request: Request, session: WriteSession
) -> ContentOut:
    content = contents.update_content(
        session, actor, content_id, body.model_dump(exclude_unset=True), ip=client_ip(request)
    )
    session.commit()
    return content_out(content)


@router.delete("/{content_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_content(content_id: uuid.UUID, actor: Writer, request: Request, session: WriteSession) -> None:
    contents.delete_content(session, actor, content_id, ip=client_ip(request))
    session.commit()


# --- variants ------------------------------------------------------------------------------------


@router.get("/{content_id}/variants/{platform}", response_model=VariantOut)
def get_variant(
    content_id: uuid.UUID, platform: str, actor: Reader, session: ReadSession, response: Response
) -> VariantOut:
    variant = contents.get_variant(session, actor, content_id, platform)
    _with_etag(response, variant)
    return variant_out(variant)


@router.put("/{content_id}/variants/{platform}", response_model=VariantOut)
def write_variant(
    content_id: uuid.UUID,
    platform: str,
    body: VariantIn,
    actor: Writer,
    request: Request,
    response: Response,
    session: WriteSession,
    if_match: IfMatch = None,
) -> VariantOut:
    """Write the whole variant and validate it. A platform the content does not have yet is added
    by writing it with ``If-Match: 0``."""
    variant = contents.write_variant(
        session,
        actor,
        content_id,
        platform,
        _input(body),
        expected_version=expected_version(if_match),
        ip=client_ip(request),
    )
    session.commit()
    _with_etag(response, variant)
    return variant_out(variant)


@router.delete("/{content_id}/variants/{platform}", status_code=status.HTTP_204_NO_CONTENT)
def delete_variant(
    content_id: uuid.UUID,
    platform: str,
    actor: Writer,
    request: Request,
    session: WriteSession,
    if_match: IfMatch = None,
) -> None:
    contents.delete_variant(
        session,
        actor,
        content_id,
        platform,
        expected_version=expected_version(if_match),
        ip=client_ip(request),
    )
    session.commit()


@router.post("/{content_id}/variants/{platform}/validate", response_model=CheckOut)
def validate_variant(
    content_id: uuid.UUID,
    platform: str,
    actor: Reader,
    session: ReadSession,
    body: Annotated[VariantIn | None, Body()] = None,
) -> CheckOut:
    """Validate without saving: the stored variant, or the unsaved draft in the body (the editor's
    live check). Same rules and same result as a write, plus the count and the rendered body."""
    draft = _input(body) if body is not None else None
    checked = contents.check_variant(session, actor, content_id, platform, draft)
    out = _validation_out(checked.validation)
    return CheckOut(
        **out.model_dump(),
        word_count=dict(checked.validation.word_count),
        rendered_body=checked.rendered_body,
    )


@router.post("/{content_id}/variants/{platform}/approve", response_model=VariantOut)
def approve_variant(
    content_id: uuid.UUID,
    platform: str,
    actor: Writer,
    request: Request,
    response: Response,
    session: WriteSession,
    if_match: IfMatch = None,
) -> VariantOut:
    """People only (403 HUMAN_ONLY for tokens), and only the version they reviewed (If-Match)."""
    variant = contents.approve_variant(
        session,
        actor,
        content_id,
        platform,
        expected_version=expected_version(if_match),
        ip=client_ip(request),
    )
    session.commit()
    _with_etag(response, variant)
    return variant_out(variant)


@router.post("/{content_id}/variants/{platform}/unapprove", response_model=VariantOut)
def unapprove_variant(
    content_id: uuid.UUID,
    platform: str,
    actor: Writer,
    request: Request,
    response: Response,
    session: WriteSession,
) -> VariantOut:
    variant = contents.unapprove_variant(session, actor, content_id, platform, ip=client_ip(request))
    session.commit()
    _with_etag(response, variant)
    return variant_out(variant)
