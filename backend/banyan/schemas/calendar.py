"""Calendar range query (docs/05 §6, docs/09 §2)."""

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import Field

from .common import Model
from .contents import ContentType
from .ideas import IdeaStatus
from .publishing import AccountRef, ChannelRef, JobStatus, TargetState


class CalendarTargetOut(Model):
    """One scheduled or published target positioned on the calendar."""

    id: uuid.UUID
    job_id: uuid.UUID
    job_status: JobStatus
    content_id: uuid.UUID
    content_title: str
    content_type: ContentType
    variant_id: uuid.UUID
    platform_code: str
    risk_level: Literal["low", "medium", "high"]
    account: AccountRef
    channel: ChannelRef | None
    state: TargetState
    at: datetime = Field(description="Canonical UTC time: published_at for success, else scheduled_at")
    scheduled_at: datetime | None
    published_at: datetime | None
    auto_submit: bool
    reschedulable: bool = Field(description="True when pending and draggable to another time")
    waiting_for_review: bool = Field(
        description="True when pending because the variant changed and awaits re-approval"
    )
    post_url: str | None
    filled_url: str | None
    error_code: str | None


class CalendarIdeaOut(Model):
    """A scheduled idea falling on a day within the requested calendar range."""

    id: uuid.UUID
    title: str
    status: IdeaStatus
    topics: list[str]
    score: int | None
    scheduled_for: date


class CalendarOut(Model):
    timezone: str = Field(description="BANYAN_TIMEZONE: day boundaries for ideas and calendar display")
    start: datetime
    end: datetime
    targets: list[CalendarTargetOut]
    ideas: list[CalendarIdeaOut]
