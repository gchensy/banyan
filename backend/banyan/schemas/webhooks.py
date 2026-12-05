import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from .common import Model

WebhookEvent = Literal[
    "publish.ready",
    "publish.success",
    "publish.failed",
    "publish.unknown",
    "account.expired",
    "metrics.collected",
    "report.generated",
]


class WebhookOut(Model):
    """Admin-facing webhook representation. Signing secrets are never returned here."""

    id: uuid.UUID
    name: str
    url: str
    events: list[WebhookEvent]
    enabled: bool
    has_secret: bool = True
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class WebhookCreateIn(Model):
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=1, max_length=1000)
    events: list[WebhookEvent] = Field(min_length=1)
    secret: str | None = Field(
        default=None,
        min_length=16,
        max_length=256,
        description="Optional signing secret; generated automatically when omitted",
    )
    enabled: bool = True


class WebhookCreatedOut(Model):
    webhook: WebhookOut
    secret: str = Field(description="Shown once at creation or rotation; stored encrypted at rest")


class WebhookUpdateIn(Model):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    url: str | None = Field(default=None, min_length=1, max_length=1000)
    events: list[WebhookEvent] | None = Field(default=None, min_length=1)
    enabled: bool | None = None


class WebhookRotateSecretIn(Model):
    secret: str | None = Field(
        default=None,
        min_length=16,
        max_length=256,
        description="Optional new signing secret; generated automatically when omitted",
    )


class WebhookDeliveryOut(Model):
    id: uuid.UUID
    webhook_id: uuid.UUID
    delivery_id: uuid.UUID
    event: str
    payload: dict[str, Any]
    attempt: int
    success: bool
    status_code: int | None
    error: str | None
    duration_ms: int | None
    created_at: datetime
