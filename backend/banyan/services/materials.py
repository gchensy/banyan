"""The material library: uploaded files and reusable text (docs/07)."""

import uuid
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, BinaryIO, Literal

from sqlalchemy import Float, cast, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit, media
from ..actors import Actor
from ..clock import utcnow
from ..db.base import Database
from ..db.search import full_text_search, json_array_contains
from ..errors import ApiError, not_found
from ..ids import new_id
from ..models import FILE_KINDS, LICENSES, Content, ContentVariant, Material, VariantMedia
from ..platforms.registry import (
    CropPreset,
    Ratio,
    get_crop_preset,
    get_platform,
)
from ..platforms.registry import (
    list_crop_presets as registry_crop_presets,
)
from ..platforms.rules import RATIO_TOLERANCE, clean_tags
from .scope import get_owned, owned

TEXT_KINDS = ("template", "hook", "tagset", "note")
MAX_TAGS = 50


@dataclass(frozen=True)
class Upload:
    material: Material
    deduplicated: bool


@dataclass(frozen=True)
class MaterialFilter:
    kind: str | None = None
    tag: str | None = None
    q: str | None = None
    ratio: str | None = None
    min_width: int | None = None
    min_height: int | None = None
    max_duration_s: int | None = None
    license: str | None = None
    source_material_id: uuid.UUID | None = None
    limit: int = 20
    offset: int = 0


@dataclass(frozen=True)
class CropBoxSpec:
    x: float
    y: float
    width: float
    height: float
    unit: str = "px"


@dataclass(frozen=True)
class CropSpec:
    preset: str | None = None
    platform: str | None = None
    ratio: str | None = None
    box: CropBoxSpec | None = None
    focal_x: float | None = None
    focal_y: float | None = None
    output_format: str | None = None
    title: str | None = None
    tags: list[str] | None = None


@dataclass(frozen=True)
class _CropSource:
    id: uuid.UUID
    title: str
    file_path: str
    tags: tuple[str, ...]


def list_crop_presets(platform_code: str | None = None) -> tuple[CropPreset, ...]:
    if platform_code is not None and get_platform(platform_code) is None:
        raise ApiError(422, "UNKNOWN_PLATFORM", f"Unknown platform {platform_code!r}")
    return registry_crop_presets(platform_code)


def parse_ratio(text: str) -> Ratio:
    try:
        width, height = (int(part) for part in text.split(":"))
        if width <= 0 or height <= 0:
            raise ValueError
    except ValueError as error:
        raise ApiError(422, "INVALID_RATIO", "Ratio must look like 3:4") from error
    return Ratio(width, height)


def _check_license(license: str, expires_on: date | None) -> None:
    if license not in LICENSES:
        raise ApiError(422, "INVALID_LICENSE", f"License must be one of {', '.join(LICENSES)}")
    if expires_on is not None and license != "licensed":
        raise ApiError(422, "INVALID_LICENSE", "Only licensed material has an expiry date")


def _existing(session: Session, owner_id: uuid.UUID, sha256: str) -> Material | None:
    return session.scalar(
        select(Material).where(
            Material.owner_id == owner_id, Material.sha256 == sha256, Material.deleted_at.is_(None)
        )
    )


def upload(
    session: Session,
    actor: Actor,
    stream: BinaryIO,
    *,
    data_dir: Path,
    max_bytes: int,
    filename: str = "",
    title: str = "",
    tags: list[str] | None = None,
    license: str = "unknown",
    license_expires_on: date | None = None,
    source_url: str | None = None,
    ip: str | None = None,
) -> Upload:
    """Store an uploaded file. Commits: the file on disk and the row must appear together, and a
    failed commit removes the file again. Re-uploading the same bytes returns the existing material."""
    _check_license(license, license_expires_on)
    tags = clean_tags(tags or [])
    if len(tags) > MAX_TAGS:
        raise ApiError(422, "TOO_MANY_TAGS", f"At most {MAX_TAGS} tags")
    received = media.receive(stream, data_dir, max_bytes)
    try:
        sniffed = media.sniff(received.path, filename)
        existing = _existing(session, actor.user_id, received.sha256)
        if existing is not None:
            received.path.unlink(missing_ok=True)
            return Upload(existing, deduplicated=True)
        # End the lookup's transaction: on SQLite it holds the write lock, and probing a video or
        # thumbnailing a large image can take seconds. The row is written in a fresh one below.
        session.rollback()
        probe = media.probe_image(received.path) if sniffed.kind == "image" else media.probe_av(received.path)
    except BaseException:
        received.path.unlink(missing_ok=True)
        raise

    material = Material(
        id=new_id(),  # set now, not at flush: the file is stored under it first
        owner_id=actor.user_id,
        kind=sniffed.kind,
        title=(title.strip() or Path(filename).stem or sniffed.kind)[:200],
        mime=sniffed.mime,
        size_bytes=received.size,
        width=probe.width,
        height=probe.height,
        duration_s=probe.duration_s,
        sha256=received.sha256,
        tags=tags,
        license=license,
        license_expires_on=license_expires_on,
        source_url=(source_url or "").strip() or None,
    )
    try:
        material.file_path = str(media.place(received, data_dir, material.id, sniffed))
        if sniffed.kind == "image":
            media.make_thumbnail(data_dir, Path(material.file_path))
        session.add(material)
        session.flush()
        audit.record(
            session,
            actor,
            "material.created",
            target_type="material",
            target_id=material.id,
            ip=ip,
            kind=material.kind,
        )
        session.commit()
    except IntegrityError:
        # The same bytes were uploaded concurrently: keep theirs.
        session.rollback()
        media.remove_dir(data_dir, material.id)
        winner = _existing(session, actor.user_id, received.sha256)
        if winner is None:
            raise
        return Upload(winner, deduplicated=True)
    except BaseException:
        session.rollback()
        received.path.unlink(missing_ok=True)
        media.remove_dir(data_dir, material.id)
        raise
    return Upload(material, deduplicated=False)


def create_text(
    session: Session,
    actor: Actor,
    *,
    kind: str,
    title: str,
    body: str,
    tags: list[str] | None = None,
    source_url: str | None = None,
    ip: str | None = None,
) -> Material:
    if kind not in TEXT_KINDS:
        raise ApiError(422, "INVALID_KIND", f"Text materials are one of {', '.join(TEXT_KINDS)}")
    if not body.strip():
        raise ApiError(422, "EMPTY_BODY", "A text material needs some text")
    if kind == "tagset":
        # One tag per line, stored without '#' like every other tag.
        body = "\n".join(clean_tags(body.splitlines()))
    material = Material(
        owner_id=actor.user_id,
        kind=kind,
        title=title.strip()[:200] or kind,
        body=body,
        tags=clean_tags(tags or []),
        license="original",
        source_url=(source_url or "").strip() or None,
    )
    session.add(material)
    session.flush()
    audit.record(
        session, actor, "material.created", target_type="material", target_id=material.id, ip=ip, kind=kind
    )
    return material


@dataclass(frozen=True)
class MaterialUsage:
    content_id: uuid.UUID
    content_title: str
    platform_code: str
    role: str
    position: int


def get_material(session: Session, actor: Actor, material_id: uuid.UUID) -> Material:
    material = get_owned(session, Material, material_id, Material.owner_id, actor, what="Material")
    if material.deleted_at is not None:
        raise not_found("Material")
    return material


def list_material_usages(session: Session, actor: Actor, material_id: uuid.UUID) -> list[MaterialUsage]:
    """Return non-deleted contents referencing ``material_id`` visible to ``actor``."""
    query = owned(
        select(
            ContentVariant.content_id,
            Content.title,
            ContentVariant.platform_code,
            VariantMedia.role,
            VariantMedia.position,
        )
        .join(ContentVariant, ContentVariant.id == VariantMedia.variant_id)
        .join(Content, Content.id == ContentVariant.content_id)
        .where(
            VariantMedia.material_id == material_id,
            Content.deleted_at.is_(None),
        )
        .order_by(Content.updated_at.desc(), VariantMedia.position),
        Content.owner_id,
        actor,
    )
    rows = session.execute(query).all()
    return [
        MaterialUsage(
            content_id=content_id,
            content_title=content_title,
            platform_code=platform_code,
            role=role,
            position=position,
        )
        for content_id, content_title, platform_code, role, position in rows
    ]


def list_materials(session: Session, actor: Actor, flt: MaterialFilter) -> tuple[list[Material], int]:
    query = owned(select(Material).where(Material.deleted_at.is_(None)), Material.owner_id, actor)
    if flt.kind is not None:
        query = query.where(Material.kind == flt.kind)
    if flt.license is not None:
        query = query.where(Material.license == flt.license)
    if flt.source_material_id is not None:
        query = query.where(Material.source_material_id == flt.source_material_id)
    tag = clean_tags([flt.tag or ""])
    if tag:  # a blank or bare '#' tag filters nothing rather than matching nothing
        query = query.where(json_array_contains(session, Material.tags, tag[0]))
    if flt.q:
        match = full_text_search(
            session,
            Material.id,
            (Material.title, Material.body),
            flt.q,
            fts_table="materials_fts",
        )
        if match is not None:
            query = query.where(match)
    if flt.min_width is not None:
        query = query.where(Material.width >= flt.min_width)
    if flt.min_height is not None:
        query = query.where(Material.height >= flt.min_height)
    if flt.max_duration_s is not None:
        query = query.where(Material.duration_s <= flt.max_duration_s)
    if flt.ratio:
        # Within the same 10% tolerance the validation rules use (docs/05 §3).
        target = parse_ratio(flt.ratio).value
        actual = cast(Material.width, Float) / cast(Material.height, Float)
        query = query.where(
            Material.width.is_not(None),
            Material.height > 0,
            func.abs(actual - target) <= RATIO_TOLERANCE * target,
        )
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.order_by(Material.created_at.desc(), Material.id.desc()).limit(flt.limit).offset(flt.offset)
    ).all()
    return list(rows), total


def parse_tagset_items(material: Material) -> list[str]:
    """Return the cleaned tag words stored in a ``tagset`` material's body (one per line)."""
    if not material.body:
        return []
    return clean_tags(material.body.splitlines())


def list_tagsets(
    session: Session,
    actor: Actor,
    *,
    tag: str | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Material], int]:
    """List the actor's non-deleted ``tagset`` text materials (docs/07 §6, docs/08 §3.2)."""
    return list_materials(
        session,
        actor,
        MaterialFilter(kind="tagset", tag=tag, q=q, limit=limit, offset=offset),
    )


def list_hooks(
    session: Session,
    actor: Actor,
    *,
    tag: str | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Material], int]:
    """List the actor's non-deleted ``hook`` text materials (docs/07 §6, docs/08 §3.2)."""
    return list_materials(
        session,
        actor,
        MaterialFilter(kind="hook", tag=tag, q=q, limit=limit, offset=offset),
    )


def update_material(
    session: Session,
    actor: Actor,
    material_id: uuid.UUID,
    changes: dict[str, object],
    *,
    ip: str | None = None,
) -> Material:
    material = get_material(session, actor, material_id)
    applied: list[str] = []
    if "title" in changes and isinstance(changes["title"], str) and changes["title"].strip():
        material.title = changes["title"].strip()[:200]
        applied.append("title")
    if "tags" in changes and isinstance(changes["tags"], list):
        material.tags = clean_tags(str(t) for t in changes["tags"])
        applied.append("tags")
    if "body" in changes and material.kind in TEXT_KINDS and isinstance(changes["body"], str):
        if not changes["body"].strip():
            raise ApiError(422, "EMPTY_BODY", "A text material needs some text")
        body = changes["body"]
        material.body = "\n".join(clean_tags(body.splitlines())) if material.kind == "tagset" else body
        applied.append("body")
    if "source_url" in changes:
        raw = changes["source_url"]
        material.source_url = (raw.strip() or None) if isinstance(raw, str) else None
        applied.append("source_url")
    if "license" in changes or "license_expires_on" in changes:
        license = str(changes.get("license", material.license))
        if "license_expires_on" in changes:
            raw_expiry = changes["license_expires_on"]
            expiry = raw_expiry if isinstance(raw_expiry, date) else None
        else:
            # Moving away from "licensed" drops the old date instead of failing on it.
            expiry = material.license_expires_on if license == "licensed" else None
        _check_license(license, expiry)
        material.license, material.license_expires_on = license, expiry
        applied.append("license")
    if applied:
        audit.record(
            session,
            actor,
            "material.updated",
            target_type="material",
            target_id=material.id,
            ip=ip,
            fields=applied,
        )
    return material


def delete_material(session: Session, actor: Actor, material_id: uuid.UUID, *, ip: str | None = None) -> None:
    """Soft delete. The file stays: published posts recorded which file they used (docs/03 §4.E).
    Derived crops lose their source link and stay intact (docs/07 §3.1)."""
    material = get_material(session, actor, material_id)
    session.execute(
        update(Material).where(Material.source_material_id == material.id).values(source_material_id=None)
    )
    material.deleted_at = utcnow()
    audit.record(session, actor, "material.deleted", target_type="material", target_id=material.id, ip=ip)


def crop(
    db: Database,
    actor: Actor,
    material_id: uuid.UUID,
    spec: CropSpec,
    *,
    data_dir: Path,
    max_bytes: int,
    ip: str | None = None,
) -> Upload:
    """Crop a static raster image into a new derived material (docs/07 §3.1).

    Transaction discipline (docs/交接 §6): never hold a SQLite write lock across image decoding or
    file I/O. Reads source metadata in a read-only session, runs Pillow + disk writes outside any
    session, then inserts the derived row + audit log in a short write transaction (cleaning up the
    orphan directory on DB error or deduplication).
    """
    preset: CropPreset | None = None
    if spec.preset is not None:
        preset = get_crop_preset(spec.preset)
        if preset is None:
            raise ApiError(422, "UNKNOWN_PRESET", f"Unknown crop preset {spec.preset!r}")
    if spec.platform is not None and get_platform(spec.platform) is None:
        raise ApiError(422, "UNKNOWN_PLATFORM", f"Unknown platform {spec.platform!r}")
    parsed_ratio: Ratio | None = parse_ratio(spec.ratio) if spec.ratio is not None else None

    if preset is not None and spec.platform is not None and spec.platform != preset.platform_code:
        raise ApiError(
            422,
            "INVALID_CROP_REQUEST",
            f"Platform {spec.platform!r} does not match preset {preset.code!r} ({preset.platform_code})",
        )
    if (
        preset is not None
        and parsed_ratio is not None
        and parsed_ratio.width * preset.ratio.height != parsed_ratio.height * preset.ratio.width
    ):
        raise ApiError(
            422,
            "INVALID_CROP_REQUEST",
            f"Ratio {parsed_ratio} does not match preset {preset.code!r} ({preset.ratio})",
        )
    if spec.box is None and preset is None and parsed_ratio is None:
        raise ApiError(422, "INVALID_CROP_REQUEST", "Provide preset, ratio, or box")
    if spec.box is not None and (spec.focal_x is not None or spec.focal_y is not None):
        raise ApiError(
            422, "INVALID_CROP_REQUEST", "focal_x and focal_y cannot be combined with an explicit box"
        )

    cleaned_tags: list[str] | None = None
    if spec.tags is not None:
        cleaned_tags = clean_tags(spec.tags)
        if len(cleaned_tags) > MAX_TAGS:
            raise ApiError(422, "TOO_MANY_TAGS", f"At most {MAX_TAGS} tags")

    effective_platform = preset.platform_code if preset is not None else spec.platform
    effective_ratio = preset.ratio if preset is not None else parsed_ratio
    mode: Literal["preset", "ratio", "box"] = (
        "box" if spec.box is not None else ("preset" if preset is not None else "ratio")
    )
    focal_x = 0.5 if spec.focal_x is None else spec.focal_x
    focal_y = 0.5 if spec.focal_y is None else spec.focal_y

    # Phase 1: read-only session to verify ownership and snapshot source metadata (no SQLite write lock).
    with db.read_session() as read:
        source = get_material(read, actor, material_id)
        if source.kind != "image" or not source.file_path:
            raise ApiError(422, "NOT_AN_IMAGE", "Only image materials can be cropped")
        source_info = _CropSource(
            id=source.id,
            title=source.title,
            file_path=source.file_path,
            tags=tuple(source.tags),
        )

    # Phase 2: Pillow decoding, cropping, encoding and thumbnailing outside any DB transaction.
    source_path = media.resolve(data_dir, source_info.file_path)
    derived_id = new_id()
    cropped = media.crop_image(
        source_path,
        data_dir,
        derived_id,
        max_bytes=max_bytes,
        ratio=(effective_ratio.width, effective_ratio.height) if effective_ratio is not None else None,
        focal_x=focal_x,
        focal_y=focal_y,
        box=(spec.box.x, spec.box.y, spec.box.width, spec.box.height, spec.box.unit)
        if spec.box is not None
        else None,
        output_format=spec.output_format,
    )

    crop_meta: dict[str, Any] = {
        "mode": mode,
        "preset": preset.code if preset is not None else None,
        "platform": effective_platform,
        "ratio": str(effective_ratio) if effective_ratio is not None else None,
        "box": {
            "x": cropped.box.x,
            "y": cropped.box.y,
            "width": cropped.box.width,
            "height": cropped.box.height,
        },
        "source_width": cropped.source_width,
        "source_height": cropped.source_height,
        "focal": {"x": focal_x, "y": focal_y} if mode != "box" else None,
    }
    custom_title = (spec.title or "").strip()
    if custom_title:
        derived_title = custom_title[:200]
    else:
        label = str(effective_ratio) if effective_ratio is not None else f"{cropped.width}x{cropped.height}"
        suffix = f" ({label})"
        max_base = max(0, 200 - len(suffix))
        base = (source_info.title.strip() or "image")[:max_base].rstrip()
        derived_title = f"{base}{suffix}" if base else label[:200]
    derived_tags = cleaned_tags if cleaned_tags is not None else list(source_info.tags)

    # Phase 3: short write transaction to persist the derived row and audit entry; clean up on error.
    try:
        with db.session() as session:
            current_source = get_material(session, actor, source_info.id)
            existing = _existing(session, actor.user_id, cropped.sha256)
            if existing is not None:
                media.remove_dir(data_dir, cropped.material_id)
                return Upload(existing, deduplicated=True)
            material = Material(
                id=cropped.material_id,
                owner_id=actor.user_id,
                kind="image",
                title=derived_title,
                file_path=str(cropped.relative_path),
                mime=cropped.mime,
                size_bytes=cropped.size_bytes,
                width=cropped.width,
                height=cropped.height,
                sha256=cropped.sha256,
                tags=derived_tags,
                license=current_source.license,
                license_expires_on=current_source.license_expires_on,
                source_url=current_source.source_url,
                source_material_id=current_source.id,
                crop_meta=crop_meta,
            )
            session.add(material)
            try:
                session.flush()
                audit_meta: dict[str, Any] = {
                    "source_material_id": str(current_source.id),
                    "mode": mode,
                }
                if crop_meta["preset"] is not None:
                    audit_meta["preset"] = crop_meta["preset"]
                if crop_meta["platform"] is not None:
                    audit_meta["platform"] = crop_meta["platform"]
                if crop_meta["ratio"] is not None:
                    audit_meta["ratio"] = crop_meta["ratio"]
                audit.record(
                    session,
                    actor,
                    "material.cropped",
                    target_type="material",
                    target_id=material.id,
                    ip=ip,
                    **audit_meta,
                )
                session.commit()
            except IntegrityError:
                session.rollback()
                media.remove_dir(data_dir, cropped.material_id)
                winner = _existing(session, actor.user_id, cropped.sha256)
                if winner is None:
                    raise
                return Upload(winner, deduplicated=True)
            return Upload(material, deduplicated=False)
    except BaseException:
        media.remove_dir(data_dir, cropped.material_id)
        raise


def file_path(data_dir: Path, material: Material, variant: str | None) -> Path:
    if material.kind not in FILE_KINDS or not material.file_path:
        raise ApiError(404, "NOT_FOUND", "This material has no file")
    path = media.resolve(data_dir, material.file_path)
    if variant == "thumb":
        path = path.with_name("thumb.webp")
    if not path.is_file():
        raise ApiError(404, "NOT_FOUND", "File not found")
    return path
