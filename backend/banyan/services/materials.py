"""The material library: uploaded files and reusable text (docs/07)."""

import uuid
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import Float, cast, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit, media
from ..actors import Actor
from ..clock import utcnow
from ..db.search import contains_text, json_array_contains
from ..errors import ApiError, not_found
from ..ids import new_id
from ..models import FILE_KINDS, LICENSES, Material
from ..platforms.registry import Ratio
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
    limit: int = 20
    offset: int = 0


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


def get_material(session: Session, actor: Actor, material_id: uuid.UUID) -> Material:
    material = get_owned(session, Material, material_id, Material.owner_id, actor, what="Material")
    if material.deleted_at is not None:
        raise not_found("Material")
    return material


def list_materials(session: Session, actor: Actor, flt: MaterialFilter) -> tuple[list[Material], int]:
    query = owned(select(Material).where(Material.deleted_at.is_(None)), Material.owner_id, actor)
    if flt.kind is not None:
        query = query.where(Material.kind == flt.kind)
    if flt.license is not None:
        query = query.where(Material.license == flt.license)
    tag = clean_tags([flt.tag or ""])
    if tag:  # a blank or bare '#' tag filters nothing rather than matching nothing
        query = query.where(json_array_contains(session, Material.tags, tag[0]))
    if flt.q:
        query = query.where(or_(contains_text(Material.title, flt.q), contains_text(Material.body, flt.q)))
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
    """Soft delete. The file stays: published posts recorded which file they used (docs/03 §4.E)."""
    material = get_material(session, actor, material_id)
    material.deleted_at = utcnow()
    audit.record(session, actor, "material.deleted", target_type="material", target_id=material.id, ip=ip)


def file_path(data_dir: Path, material: Material, variant: str | None) -> Path:
    if material.kind not in FILE_KINDS or not material.file_path:
        raise ApiError(404, "NOT_FOUND", "This material has no file")
    path = media.resolve(data_dir, material.file_path)
    if variant == "thumb":
        path = path.with_name("thumb.webp")
    if not path.is_file():
        raise ApiError(404, "NOT_FOUND", "File not found")
    return path
