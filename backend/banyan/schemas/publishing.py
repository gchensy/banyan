"""Publish jobs and targets (docs/09 §2–§3)."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from .common import Model

JobStatus = Literal["scheduled", "active", "done", "failed", "cancelled"]
TargetState = Literal[
    "pending",
    "validating",
    "filling",
    "ready",
    "awaiting_manual",
    "submitting",
    "unknown",
    "success",
    "failed",
    "cancelled",
]


class TargetSpecIn(Model):
    platform: str
    account_id: uuid.UUID | None = Field(default=None, description="Default: the platform's default account")
    channel_id: uuid.UUID | None = Field(
        default=None, description="Default: the account's channel, else manual"
    )
    scheduled_at: datetime | None = Field(
        default=None, description="Override the job's scheduled_at for this target (docs/05 §6)"
    )
    auto_submit: bool = Field(
        default=False,
        description="Submit at the scheduled time: people only, low-risk platforms, mcp/api channels",
    )


class PublishJobIn(Model):
    content_id: uuid.UUID
    targets: list[TargetSpecIn] = Field(min_length=1, max_length=20)
    scheduled_at: datetime | None = None


class AccountRef(Model):
    id: uuid.UUID
    platform_code: str
    display_name: str
    handle: str | None


class ChannelRef(Model):
    id: uuid.UUID
    kind: str
    name: str
    # An offline extension leaves its targets in ``filling``; the publish centre says why.
    health_status: str = "unknown"


class LogEntry(Model):
    at: datetime
    event: str
    detail: Any = None


class TargetOut(Model):
    id: uuid.UUID
    job_id: uuid.UUID
    platform_code: str
    risk_level: Literal["low", "medium", "high"]
    variant_id: uuid.UUID
    variant_version: int
    account: AccountRef
    channel: ChannelRef | None
    state: TargetState
    payload: dict[str, Any] | None = Field(
        description="Frozen at prefill: what goes out (the manual channel's publish package)"
    )
    payload_sha256: str | None
    handle: str | None
    filled_url: str | None
    post_url: str | None
    external_id: str | None
    scheduled_at: datetime | None
    auto_submit: bool
    confirmed_by: uuid.UUID | None
    confirmed_at: datetime | None
    confirmed_via: str | None
    published_at: datetime | None
    error: str | None = Field(description="English fallback; show error_code in the person's language")
    error_code: str | None
    error_params: dict[str, Any] | None
    attempts: int
    logs: list[LogEntry]
    created_at: datetime
    updated_at: datetime


class JobOut(Model):
    id: uuid.UUID
    content_id: uuid.UUID
    content_title: str
    status: JobStatus
    scheduled_at: datetime | None
    created_at: datetime
    completed_at: datetime | None
    targets: list[TargetOut]


class JobSummary(Model):
    id: uuid.UUID
    content_id: uuid.UUID
    content_title: str
    status: JobStatus
    scheduled_at: datetime | None
    created_at: datetime
    completed_at: datetime | None
    states: dict[str, int] = Field(description="How many targets are in each state")


class ConfirmIn(Model):
    confirmed: bool = Field(default=False, description="Tokens must send true (docs/08 §4)")


class BatchConfirmIn(Model):
    target_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)
    confirmed: bool = False


class BatchConfirmOut(Model):
    job: JobOut
    stale_target_ids: list[uuid.UUID] = Field(
        description="Changed since they were prefilled: back to pending, nothing submitted"
    )


class ManualDoneIn(Model):
    post_url: str = Field(max_length=1000)
    published_at: datetime | None = Field(default=None, description="Default: now")


class ResolveIn(Model):
    outcome: Literal["success", "failed"]
    post_url: str | None = Field(default=None, max_length=1000)
    published_at: datetime | None = None


class ScheduleIn(Model):
    scheduled_at: datetime | None


class TargetScheduleIn(Model):
    scheduled_at: datetime | None = None
    auto_submit: bool | None = Field(
        default=None,
        description="Toggle auto-submit on a pending scheduled target (people only, low-risk, mcp/api)",
    )
