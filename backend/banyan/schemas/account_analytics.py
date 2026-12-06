"""Account snapshots, growth analytics, and manual collection schemas (docs/04 §5–§6, docs/09 §2)."""

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import Field

from .common import Model

MetricSource = Literal["api", "mcp", "import", "manual"]
AccountAlertCode = Literal["follower_decline_7d", "inactive_publish", "missing_snapshots"]
AlertSeverity = Literal["warning", "critical"]
MAX_BIGINT = (1 << 63) - 1


class AccountSnapshotIn(Model):
    """Leave unavailable numbers out (or null): missing metrics stay null, never 0."""

    captured_on: date | None = Field(
        default=None, description="Date of the snapshot in BANYAN_TIMEZONE; defaults to today"
    )
    followers: int | None = Field(default=None, ge=0, le=MAX_BIGINT)
    following: int | None = Field(default=None, ge=0, le=MAX_BIGINT)
    posts_count: int | None = Field(default=None, ge=0, le=MAX_BIGINT)
    likes_total: int | None = Field(default=None, ge=0, le=MAX_BIGINT)
    reads_total: int | None = Field(default=None, ge=0, le=MAX_BIGINT)
    collects_total: int | None = Field(default=None, ge=0, le=MAX_BIGINT)
    raw: dict[str, Any] = Field(default_factory=dict)


class AccountSnapshotOut(Model):
    id: uuid.UUID
    account_id: uuid.UUID
    captured_on: date
    followers: int | None
    following: int | None
    posts_count: int | None
    likes_total: int | None
    reads_total: int | None
    collects_total: int | None
    source: MetricSource
    raw: dict[str, Any]
    import_id: uuid.UUID | None = None
    created_by: uuid.UUID | None
    created_at: datetime


class AccountGrowthPoint(Model):
    captured_on: date
    source: MetricSource
    followers: int | None
    following: int | None
    posts_count: int | None
    likes_total: int | None
    reads_total: int | None
    collects_total: int | None


class AccountCadenceWeek(Model):
    week_start: datetime
    week_start_date: date = Field(description="The Monday, in BANYAN_TIMEZONE")
    posts: int


class AccountAlertOut(Model):
    account_id: uuid.UUID
    platform_code: str
    display_name: str
    code: AccountAlertCode
    severity: AlertSeverity
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class AccountCardOut(Model):
    account_id: uuid.UUID
    platform_code: str
    display_name: str
    handle: str | None
    status: str
    cadence: str = Field(description="Free-text target publishing cadence from the account profile")
    current_followers: int | None
    followers_30d_ago: int | None
    net_gain_30d: int | None
    growth_rate_30d: float | None
    posts_last_30d: int
    median_er_last_30d: float | None = Field(
        description="Median ER of last-30d posts, excluding posts missing views"
    )
    latest_snapshot_on: date | None
    latest_source: MetricSource | None
    incomplete: bool = Field(description="True when snapshot data is missing or partially populated")


class AccountAnalyticsItem(Model):
    card: AccountCardOut
    series: list[AccountGrowthPoint]
    weekly_cadence: list[AccountCadenceWeek]
    alerts: list[AccountAlertOut]


class AccountsAnalyticsOut(Model):
    generated_at: datetime
    timezone: str
    since: date
    until: date
    accounts: list[AccountAnalyticsItem]
    alerts: list[AccountAlertOut]


class SingleAccountAnalyticsOut(Model):
    generated_at: datetime
    timezone: str
    since: date
    until: date
    card: AccountCardOut
    series: list[AccountGrowthPoint]
    weekly_cadence: list[AccountCadenceWeek]
    alerts: list[AccountAlertOut]


class AccountCollectIn(Model):
    force: bool = Field(
        default=False,
        description="Bypass the 1-hour minimum interval / failure backoff guard for an immediate run",
    )


class AccountCollectOut(Model):
    account_id: uuid.UUID
    collected: bool
    snapshot: AccountSnapshotOut | None = None
    channel_id: uuid.UUID | None = None
    channel_kind: Literal["api", "mcp"] | None = None
    error: str | None = None
    consecutive_failures: int = 0
    collected_at: datetime
