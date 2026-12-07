"""5-dimension history analytics and top-posts schemas (docs/06 §4–§5, docs/09 §2)."""

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import Field

from .account_analytics import MetricSource
from .analytics import (
    MetricsOut,
    PostMetrics,
    PostRef,
    TopicSeriesItem,
    TopicSeriesPoint,
    TrendDirection,
    Window,
    WindowKind,
)
from .common import Model
from .contents import ContentType

HistoryDimension = Literal["all", "content", "platform", "topic", "format", "type", "time"]
TimeGranularity = Literal["week", "month"]
FormatCode = Literal["dynamic", "article", "video", "x_thread"]
AnomalyKind = Literal["high", "low"]
TopMetric = Literal[
    "er",
    "like_rate",
    "comment_rate",
    "save_rate",
    "views",
    "likes",
    "comments",
    "shares",
    "saves",
]
TopOrder = Literal["top", "bottom"]


# --- Dimension 1: by content (cross-platform comparison) -----------------------------------------


class ContentPlatformCell(PostRef):
    metrics: MetricsOut | None


class ContentComparisonItem(Model):
    content_id: uuid.UUID
    title: str
    content_type: ContentType
    topics: list[str]
    published_at: datetime
    platforms: list[ContentPlatformCell]
    winner_target_id: uuid.UUID | None = Field(
        description="Target with the highest non-null ER among this content's targets (requires >= 2)"
    )
    winner_platform: str | None
    incomplete: bool = Field(description="True when any target lacks a full snapshot or valid ER")


# --- Dimension 2: by platform (totals, mean, median, boxplot) ------------------------------------


class BoxplotStats(Model):
    count: int
    min: float
    q1: float
    median: float
    q3: float
    max: float


class PlatformSummaryItem(Model):
    platform_code: str
    posts: int
    posts_with_metrics: int
    posts_with_er: int
    total_views: int | None
    total_likes: int | None
    total_comments: int | None
    total_shares: int | None
    total_saves: int | None
    total_engagement: int | None
    median_er: float | None = Field(description="Primary engagement rate view (robust to viral outliers)")
    mean_er: float | None = Field(description="Reference arithmetic mean ER")
    median_like_rate: float | None
    median_comment_rate: float | None
    median_save_rate: float | None
    boxplot: BoxplotStats | None = Field(description="ER quartiles excluding posts missing views")
    incomplete: bool


# --- Dimension 3: by topic, tag & series (>= 3 contents) -----------------------------------------


class TopicStatsItem(Model):
    topic: str
    content_count: int
    post_count: int
    posts_with_er: int
    median_er: float | None
    mean_er: float | None
    best_platform: str | None
    best_platform_median_er: float | None
    last_published_at: datetime
    incomplete: bool


class TagStatsItem(Model):
    tag: str
    count: int
    posts_with_er: int
    median_er: float | None
    mean_er: float | None
    platforms: list[str]


class TopicDimensionOut(Model):
    topics: list[TopicStatsItem]
    tags: list[TagStatsItem]
    series: list[TopicSeriesItem] = Field(description="ER progression for topics with >= 3 contents")


__all__ = [
    "AnomalyKind",
    "BoxplotStats",
    "ContentComparisonItem",
    "ContentPlatformCell",
    "ErAnomalyItem",
    "FormatCode",
    "FormatDimensionOut",
    "FormatSummaryItem",
    "HistoryAnalyticsOut",
    "HistoryDimension",
    "PlatformFormatCell",
    "PlatformSummaryItem",
    "TagStatsItem",
    "TimeDimensionOut",
    "TimeGranularity",
    "TimeTrendBucket",
    "TopMetric",
    "TopOrder",
    "TopPostItem",
    "TopPostsOut",
    "TopicDimensionOut",
    "TopicSeriesItem",
    "TopicSeriesPoint",
    "TopicStatsItem",
    "TrendDirection",
    "WeekdayHourCell",
    "WeekdayHourHeatmapOut",
]


# --- Dimension 4: by format (content_type + X thread) --------------------------------------------


class FormatSummaryItem(Model):
    format_code: FormatCode
    posts: int
    posts_with_er: int
    median_er: float | None
    mean_er: float | None
    incomplete: bool


class PlatformFormatCell(Model):
    platform_code: str
    format_code: FormatCode
    posts: int
    posts_with_er: int
    median_er: float | None
    mean_er: float | None
    incomplete: bool


class FormatDimensionOut(Model):
    formats: list[FormatSummaryItem]
    heatmap: list[PlatformFormatCell]


# --- Dimension 5: by time, weekday x hour heatmap, and 3x / 0.3x anomalies -----------------------


class TimeTrendBucket(Model):
    period_start: date
    period_end: date
    posts: int
    posts_with_er: int
    total_engagement: int | None
    median_er: float | None
    posts_delta: int | None
    posts_change_pct: float | None
    engagement_delta: int | None
    engagement_change_pct: float | None
    median_er_delta: float | None
    median_er_change_pct: float | None
    incomplete: bool


class WeekdayHourCell(Model):
    weekday: int = Field(ge=0, le=6, description="0=Monday .. 6=Sunday in BANYAN_TIMEZONE")
    hour: int = Field(ge=0, le=23, description="0..23 in BANYAN_TIMEZONE")
    posts: int
    posts_with_er: int
    median_er: float | None


class WeekdayHourHeatmapOut(Model):
    timezone: str
    total_posts: int
    sample_size: int = Field(description="Published posts with valid ER contributing to slot rankings")
    min_sample_size: int = 20
    sufficient_sample: bool = Field(
        description="False when sample_size < 20: raw distribution shown, best_slots stays empty"
    )
    cells: list[WeekdayHourCell]
    best_slots: list[WeekdayHourCell]


class ErAnomalyItem(PostRef):
    kind: AnomalyKind
    er: float
    baseline_median_er: float
    baseline_sample_size: int
    ratio: float
    window_kind: WindowKind
    source: MetricSource


class TimeDimensionOut(Model):
    granularity: TimeGranularity
    trend: list[TimeTrendBucket]
    heatmap: WeekdayHourHeatmapOut
    anomalies: list[ErAnomalyItem]


# --- Envelope & Top Posts ------------------------------------------------------------------------


class HistoryAnalyticsOut(Model):
    generated_at: datetime
    timezone: str
    dimension: HistoryDimension
    window: Window
    since: date | None
    until: date | None
    platform: str | None
    account_id: uuid.UUID | None
    total_posts: int
    posts_with_er: int
    by_content: list[ContentComparisonItem] | None = None
    by_platform: list[PlatformSummaryItem] | None = None
    by_topic: TopicDimensionOut | None = None
    by_format: FormatDimensionOut | None = None
    by_time: TimeDimensionOut | None = None


class TopPostItem(PostMetrics):
    metric_value: float


class TopPostsOut(Model):
    generated_at: datetime
    metric: TopMetric
    window_kind: Window
    order: TopOrder
    platform: str | None
    since: date | None
    until: date | None
    items: list[TopPostItem]
