"""3-step CSV metric import and rollback schemas (docs/04 §5, docs/09 §2)."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from .common import Model

ImportKind = Literal["account_snapshots", "post_metrics"]
ImportStatus = Literal["pending", "previewed", "committed", "failed", "rolled_back"]
ImportRowStatus = Literal["create", "overwrite", "error"]


class MetricImportOut(Model):
    id: uuid.UUID
    kind: ImportKind
    file_name: str
    platform_code: str | None
    account_id: uuid.UUID | None
    mapping: dict[str, str]
    rows_total: int
    rows_created: int
    rows_updated: int
    status: ImportStatus
    error: str | None
    created_at: datetime
    committed_at: datetime | None
    rolled_back_at: datetime | None


class CsvUploadOut(Model):
    import_id: uuid.UUID
    file_name: str
    status: ImportStatus
    encoding: str
    delimiter: str
    headers: list[str]
    guessed_kind: ImportKind
    guessed_mapping: dict[str, str]
    rows_total: int
    sample_rows: list[dict[str, str]]


class ImportPreviewIn(Model):
    kind: ImportKind
    mapping: dict[str, str] = Field(description="CSV header name -> target Banyan field name")
    account_id: uuid.UUID | None = None
    platform_code: str | None = Field(default=None, max_length=32)


class ImportPreviewRowOut(Model):
    row_number: int
    status: ImportRowStatus
    values: dict[str, Any]
    error: str | None = None
    existing_id: uuid.UUID | None = None
    target_label: str | None = None


class ImportPreviewOut(Model):
    import_id: uuid.UUID
    kind: ImportKind
    status: ImportStatus
    encoding: str
    delimiter: str
    mapping: dict[str, str]
    rows_total: int
    valid_count: int
    create_count: int
    overwrite_count: int
    error_count: int
    preview_rows: list[ImportPreviewRowOut]


class ImportCommitIn(Model):
    skip_errors: bool = Field(
        default=True,
        description="Skip invalid rows and commit valid rows; set false to abort when any row has an error",
    )


class ImportCommitOut(MetricImportOut):
    rows_skipped: int = 0


class ImportRollbackOut(MetricImportOut):
    rows_deleted: int
