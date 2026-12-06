"""3-step CSV metric import and rollback routes (docs/04 §5, docs/09 §2)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, Request, UploadFile, status

from ..deps import Reader, ReadSession, SettingsDep, Writer, WriteSession, client_ip
from ..schemas.common import Page
from ..schemas.imports import (
    CsvUploadOut,
    ImportCommitIn,
    ImportCommitOut,
    ImportKind,
    ImportPreviewIn,
    ImportPreviewOut,
    ImportRollbackOut,
    ImportStatus,
    MetricImportOut,
)
from ..services import imports as import_service

router = APIRouter(prefix="/imports", tags=["imports"])


@router.get("", response_model=Page[MetricImportOut])
def list_imports(
    actor: Reader,
    session: ReadSession,
    kind: ImportKind | None = None,
    status_: ImportStatus | None = Query(default=None, alias="status"),
    account_id: uuid.UUID | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> Page[MetricImportOut]:
    rows, total = import_service.list_imports(
        session,
        actor,
        kind=kind,
        status=status_,
        account_id=account_id,
        limit=limit,
        offset=offset,
    )
    return Page[MetricImportOut](items=[MetricImportOut.model_validate(r) for r in rows], total=total)


@router.get("/{import_id}", response_model=MetricImportOut)
def get_import(import_id: uuid.UUID, actor: Reader, session: ReadSession) -> MetricImportOut:
    return MetricImportOut.model_validate(import_service.get_import(session, actor, import_id))


@router.post("/csv", response_model=CsvUploadOut, status_code=status.HTTP_201_CREATED)
def upload_csv(
    actor: Writer,
    request: Request,
    session: WriteSession,
    settings: SettingsDep,
    file: Annotated[UploadFile, File()],
    kind: Annotated[ImportKind | None, Form()] = None,
    account_id: Annotated[uuid.UUID | None, Form()] = None,
    platform_code: Annotated[str | None, Form(max_length=32)] = None,
) -> CsvUploadOut:
    """Step 1: Upload CSV (≤ 10 MiB), detect encoding & delimiter, guess column mapping, stage file."""
    result = import_service.upload_csv(
        session,
        actor,
        file.file,
        data_dir=settings.data_dir,
        file_name=file.filename,
        kind=kind,
        account_id=account_id,
        platform_code=platform_code or None,
        ip=client_ip(request),
    )
    session.commit()
    return CsvUploadOut.model_validate(result)


@router.post("/{import_id}/preview", response_model=ImportPreviewOut)
def preview_import(
    import_id: uuid.UUID,
    body: ImportPreviewIn,
    actor: Writer,
    session: WriteSession,
    settings: SettingsDep,
) -> ImportPreviewOut:
    """Step 2: Validate all CSV rows against the mapping and flag create / overwrite / error rows."""
    fields_set = body.model_fields_set
    result = import_service.preview_import(
        session,
        actor,
        import_id,
        kind=body.kind,
        mapping=body.mapping,
        account_id=body.account_id,
        has_account_id="account_id" in fields_set,
        platform_code=body.platform_code,
        has_platform_code="platform_code" in fields_set,
        data_dir=settings.data_dir,
        timezone=settings.timezone,
    )
    session.commit()
    return ImportPreviewOut.model_validate(result)


@router.post("/{import_id}/commit", response_model=ImportCommitOut)
def commit_import(
    import_id: uuid.UUID,
    actor: Writer,
    request: Request,
    session: WriteSession,
    settings: SettingsDep,
    body: ImportCommitIn | None = None,
) -> ImportCommitOut:
    """Step 3: Persist validated CSV rows (``source='import'``), remove staged file, write audit log."""
    skip_errors = body.skip_errors if body is not None else True
    batch, rows_skipped, staged_path = import_service.commit_import(
        session,
        actor,
        import_id,
        skip_errors=skip_errors,
        data_dir=settings.data_dir,
        timezone=settings.timezone,
        ip=client_ip(request),
    )
    session.commit()
    staged_path.unlink(missing_ok=True)
    return ImportCommitOut(
        **MetricImportOut.model_validate(batch).model_dump(),
        rows_skipped=rows_skipped,
    )


@router.post("/{import_id}/rollback", response_model=ImportRollbackOut)
def rollback_import(
    import_id: uuid.UUID,
    actor: Writer,
    request: Request,
    session: WriteSession,
    settings: SettingsDep,
) -> ImportRollbackOut:
    """Delete ONLY rows newly created by this import batch; overwritten pre-existing rows stay intact."""
    batch, rows_deleted = import_service.rollback_import(
        session,
        actor,
        import_id,
        data_dir=settings.data_dir,
        ip=client_ip(request),
    )
    session.commit()
    return ImportRollbackOut(
        **MetricImportOut.model_validate(batch).model_dump(),
        rows_deleted=rows_deleted,
    )
