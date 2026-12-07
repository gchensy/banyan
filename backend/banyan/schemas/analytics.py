"""Post metrics and analytics (docs/06, docs/09 §2)."""

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import Field

from .common import Model

WindowKind = Literal["d1", "d7", "d30", "custom"]
Window = Literal["d1", "d7", "d30", "latest"]
TrendDirection = Literal["up", "down", "flat", "insufficient"]


class SnapshotOut(Model):
    id: uuid.UUID
    target_id: uuid.UUID
    window_kind: WindowKind
    captured_at: datetime
    views: int | None
    likes: int | None
    comments: int | None
    shares: int | None
    saves: int | None
    source: Literal["api", "mcp", "import", "manual"]
    raw: dict[str, Any]
    import_id: uuid.UUID | None = None
    created_by: uuid.UUID | None
    created_at: datetime


class SnapshotIn(Model):
    """Leave a number out (or null) when the platform does not show it: missing is not zero."""

    views: int | None = Field(default=None, ge=0)
    likes: int | None = Field(default=None, ge=0)
    comments: int | None = Field(default=None, ge=0)
    shares: int | None = Field(default=None, ge=0)
    saves: int | None = Field(default=None, ge=0)
    captured_at: datetime | None = Field(
        default=None, description="When the numbers were read; default now. Decides the window (d1/d7/d30)"
    )
    raw: dict[str, Any] = Field(default_factory=dict, description="Anything else the platform showed")


class MetricsOut(Model):
    window_kind: WindowKind
    captured_at: datetime
    source: str
    views: int | None
    likes: int | None
    comments: int | None
    shares: int | None
    saves: int | None
    er: float | None = Field(description="(likes + comments + shares + saves) / views; null without views")
    like_rate: float | None
    comment_rate: float | None
    save_rate: float | None
    partial: bool = Field(description="Some interaction counts are missing; ER covers the ones present")


class PostRef(Model):
    target_id: uuid.UUID
    job_id: uuid.UUID
    content_id: uuid.UUID
    content_title: str
    platform_code: str
    account_id: uuid.UUID
    account_name: str
    post_url: str | None
    published_at: datetime


class PostMetrics(PostRef):
    metrics: MetricsOut | None


class PerformanceRow(PostMetrics):
    snapshots: int


class PerformanceOut(Model):
    content_id: uuid.UUID
    title: str
    window: Window
    rows: list[PerformanceRow]
    best: dict[str, uuid.UUID | None] = Field(description="Per rate, the target that did best (needs ≥ 2)")


class BestPlatform(Model):
    platform_code: str
    median_er: float
    medians: dict[str, float]


class CadenceWeek(Model):
    week_start: datetime
    week_start_date: date = Field(description="The Monday, in BANYAN_TIMEZONE")
    posts: int
    contents: int


class TopicSeriesPoint(Model):
    content_id: uuid.UUID
    content_title: str
    published_at: datetime
    post_count: int
    median_er: float | None
    best_platform: str | None
    best_er: float | None


class TopicSeriesItem(Model):
    topic: str
    content_count: int
    median_er: float | None
    trend_direction: TrendDirection
    points: list[TopicSeriesPoint]


class Cards(Model):
    top: list[PostMetrics]
    bottom: list[PostMetrics]
    ranked_posts: int = Field(description="Posts at least 7 days old with a D+7 ER")
    best_platform: BestPlatform | None = Field(description="Null until two platforms have numbers this week")
    series: list[TopicSeriesItem] = Field(
        default_factory=list,
        description="ER progression for topics with >= 3 published contents (docs/06 §5)",
    )
    cadence: list[CadenceWeek]
    metrics_due: int
    metrics_missed: int


class DueMetrics(PostRef):
    window_kind: Literal["d1", "d7", "d30"]
    closes_at: datetime


class TargetTodo(Model):
    target_id: uuid.UUID
    job_id: uuid.UUID
    content_id: uuid.UUID
    content_title: str
    platform_code: str
    account_name: str
    state: str
    scheduled_at: datetime | None = None
    error: str | None
    error_code: str | None
    error_params: dict[str, Any] | None
    updated_at: datetime


class AccountTodo(Model):
    account_id: uuid.UUID
    platform_code: str
    display_name: str
    status: str


class Todo(Model):
    confirm: list[TargetTodo]
    publish_manually: list[TargetTodo]
    check_outcome: list[TargetTodo]
    failed: list[TargetTodo]
    accounts: list[AccountTodo]
    metrics_due: list[DueMetrics]
    metrics_missed: list[DueMetrics]


class OverviewOut(Model):
    generated_at: datetime
    timezone: str = Field(description="BANYAN_TIMEZONE: weeks and days are counted in it")
    week_start: datetime
    week_start_date: date
    cards: Cards
    this_week: list[PostMetrics]
    todo: Todo
