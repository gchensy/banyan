"""Weekly report schemas (docs/03 §4.E, docs/06 §6, docs/09 §2)."""

import uuid
from datetime import date, datetime
from typing import Any

from pydantic import Field

from .common import Model


class ReportGenerateIn(Model):
    period_start: date | None = Field(
        default=None,
        description="Monday date (YYYY-MM-DD) in BANYAN_TIMEZONE; defaults to last completed Mon-Sun week",
    )


class ReportSummaryOut(Model):
    published_count: int = 0
    platforms_count: int = 0
    anomalies_count: int = 0
    metrics_due_count: int = 0
    metrics_missed_count: int = 0
    account_alerts_count: int = 0
    scheduled_ideas_count: int = 0
    scheduled_targets_count: int = 0
    best_content_title: str | None = None
    best_platform: str | None = None
    best_er: float | None = None


class ReportListItemOut(Model):
    id: uuid.UUID
    period_start: date
    period_end: date
    created_at: datetime
    summary: ReportSummaryOut


class ReportOut(Model):
    id: uuid.UUID
    period_start: date
    period_end: date
    body_md: str
    data: dict[str, Any]
    created_at: datetime
