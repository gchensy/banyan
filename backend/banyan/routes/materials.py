"""The material library (docs/09 §2, §4)."""

import re
import uuid
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile, status
from fastapi.responses import FileResponse

from ..deps import DatabaseDep, Reader, ReadSession, SettingsDep, Writer, WriteSession, client_ip
from ..models import FILE_KINDS, Material
from ..schemas.common import Page
from ..schemas.library import (
    CropMetaOut,
    License,
    MaterialCropIn,
    MaterialCropOut,
    MaterialKind,
    MaterialOut,
    MaterialUpdateIn,
    MaterialUploadOut,
    TextMaterialIn,
)
from ..schemas.platforms import CropPresetOut
from ..services import materials

router = APIRouter(prefix="/materials", tags=["materials"])


def out(material: Material) -> MaterialOut:
    has_file = material.kind in FILE_KINDS and bool(material.file_path)
    crop_meta = CropMetaOut.model_validate(material.crop_meta) if material.crop_meta is not None else None
    return MaterialOut(
        id=material.id,
        kind=material.kind,  # type: ignore[arg-type]
        title=material.title,
        body=material.body,
        mime=material.mime,
        size_bytes=material.size_bytes,
        width=material.width,
        height=material.height,
        duration_s=material.duration_s,
        sha256=material.sha256,
        tags=list(material.tags),
        license=material.license,  # type: ignore[arg-type]
        license_expires_on=material.license_expires_on,
        source_url=material.source_url,
        source_material_id=material.source_material_id,
        crop_meta=crop_meta,
        has_file=has_file,
        has_thumbnail=has_file and material.kind == "image",
        created_at=material.created_at,
    )


@router.get("", response_model=Page[MaterialOut])
def list_materials(
    actor: Reader,
    session: ReadSession,
    kind: MaterialKind | None = None,
    tag: str | None = None,
    q: str | None = Query(default=None, max_length=200),
    ratio: str | None = Query(default=None, description="e.g. 3:4; matches within 10%"),
    min_width: int | None = Query(default=None, ge=1),
    min_height: int | None = Query(default=None, ge=1),
    max_duration_s: int | None = Query(default=None, ge=0),
    license: License | None = None,
    source_material_id: uuid.UUID | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> Page[MaterialOut]:
    flt = materials.MaterialFilter(
        kind=kind,
        tag=tag,
        q=q,
        ratio=ratio,
        min_width=min_width,
        min_height=min_height,
        max_duration_s=max_duration_s,
        license=license,
        source_material_id=source_material_id,
        limit=limit,
        offset=offset,
    )
    rows, total = materials.list_materials(session, actor, flt)
    return Page[MaterialOut](items=[out(r) for r in rows], total=total)


@router.post("", response_model=MaterialUploadOut, status_code=status.HTTP_201_CREATED)
def upload_material(
    actor: Writer,
    request: Request,
    response: Response,
    session: WriteSession,
    settings: SettingsDep,
    file: Annotated[UploadFile, File()],
    title: Annotated[str, Form(max_length=200)] = "",
    tags: Annotated[str, Form(description="Comma-separated (, or ，)")] = "",
    license: Annotated[License, Form()] = "unknown",
    license_expires_on: Annotated[date | None, Form()] = None,
    source_url: Annotated[str, Form(max_length=500)] = "",
) -> MaterialUploadOut:
    """Upload a file (multipart). The type is identified from the file's bytes; the same file
    uploaded twice returns the existing material with ``deduplicated: true`` and status 200."""
    result = materials.upload(
        session,
        actor,
        file.file,
        data_dir=settings.data_dir,
        max_bytes=settings.max_upload_mb * 1024 * 1024,
        filename=file.filename or "",
        title=title,
        tags=re.split(r"[,，]", tags),
        license=license,
        license_expires_on=license_expires_on,
        source_url=source_url or None,
        ip=client_ip(request),
    )
    if result.deduplicated:
        response.status_code = status.HTTP_200_OK
    return MaterialUploadOut(material=out(result.material), deduplicated=result.deduplicated)


@router.post("/text", response_model=MaterialOut, status_code=status.HTTP_201_CREATED)
def create_text_material(
    body: TextMaterialIn, actor: Writer, request: Request, session: WriteSession
) -> MaterialOut:
    """A hook, tag set, template or note."""
    material = materials.create_text(
        session,
        actor,
        kind=body.kind,
        title=body.title,
        body=body.body,
        tags=body.tags,
        source_url=body.source_url,
        ip=client_ip(request),
    )
    session.commit()
    return out(material)


@router.get("/crop-presets", response_model=list[CropPresetOut])
def list_crop_presets(actor: Reader, platform: str | None = None) -> list[CropPresetOut]:
    """Platform aspect-ratio presets aligned with the platform capability registry."""
    return [CropPresetOut.of(preset) for preset in materials.list_crop_presets(platform)]


@router.get("/{material_id}", response_model=MaterialOut)
def get_material(material_id: uuid.UUID, actor: Reader, session: ReadSession) -> MaterialOut:
    return out(materials.get_material(session, actor, material_id))


@router.post("/{material_id}/crop", response_model=MaterialCropOut, status_code=status.HTTP_201_CREATED)
def crop_material(
    material_id: uuid.UUID,
    body: MaterialCropIn,
    actor: Writer,
    request: Request,
    response: Response,
    db: DatabaseDep,
    settings: SettingsDep,
) -> MaterialCropOut:
    """Create a derived cropped image material from a static raster image (JPEG, PNG, WebP).

    Reads metadata in a read-only session, runs Pillow cropping outside any DB transaction, and
    commits the derived row in a short write transaction (docs/07 §3.1).
    """
    spec = materials.CropSpec(
        preset=body.preset,
        platform=body.platform,
        ratio=body.ratio,
        box=(
            materials.CropBoxSpec(
                x=body.box.x,
                y=body.box.y,
                width=body.box.width,
                height=body.box.height,
                unit=body.box.unit,
            )
            if body.box is not None
            else None
        ),
        focal_x=body.focal_x,
        focal_y=body.focal_y,
        output_format=body.output_format,
        title=body.title,
        tags=body.tags,
    )
    result = materials.crop(
        db,
        actor,
        material_id,
        spec,
        data_dir=settings.data_dir,
        max_bytes=settings.max_upload_mb * 1024 * 1024,
        ip=client_ip(request),
    )
    if result.deduplicated:
        response.status_code = status.HTTP_200_OK
    return MaterialCropOut(material=out(result.material), deduplicated=result.deduplicated)


@router.patch("/{material_id}", response_model=MaterialOut)
def update_material(
    material_id: uuid.UUID, body: MaterialUpdateIn, actor: Writer, request: Request, session: WriteSession
) -> MaterialOut:
    material = materials.update_material(
        session, actor, material_id, body.model_dump(exclude_unset=True), ip=client_ip(request)
    )
    session.commit()
    return out(material)


@router.delete("/{material_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_material(material_id: uuid.UUID, actor: Writer, request: Request, session: WriteSession) -> None:
    materials.delete_material(session, actor, material_id, ip=client_ip(request))
    session.commit()


@router.get("/{material_id}/file", response_class=FileResponse)
def download_material(
    material_id: uuid.UUID,
    actor: Reader,
    session: ReadSession,
    settings: SettingsDep,
    variant: Literal["thumb"] | None = None,
) -> FileResponse:
    """The file itself, behind authentication; ``?variant=thumb`` gives the 512px WebP thumbnail."""
    material = materials.get_material(session, actor, material_id)
    path: Path = materials.file_path(settings.data_dir, material, variant)
    media_type = "image/webp" if variant == "thumb" else (material.mime or "application/octet-stream")
    return FileResponse(
        path,
        media_type=media_type,
        headers={
            # Never let a browser reinterpret a stored file (e.g. text as HTML).
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cache-Control": "private, max-age=3600",
        },
    )
