"""Schemas for ``GET /api/v1/ideas/topic-context`` and MCP ``get_topic_context``
(docs/06 §5, docs/08 §3.2, docs/09 §2)."""

import uuid
from datetime import date, datetime

from .analytics import MetricsOut, Window
from .common import Model
from .ideas import BookmarkStatus, IdeaStatus
from .library import AccountStatus


class TopicContextAccountOut(Model):
    """Safe active account profile for agent topic ideation (never exposes credentials)."""

    id: uuid.UUID
    platform_code: str
    display_name: str
    handle: str | None
    status: AccountStatus
    positioning: str
    cadence: str
    notes: str | None


class TopicContextPostOut(Model):
    target_id: uuid.UUID
    content_id: uuid.UUID
    content_title: str
    platform_code: str
    account_id: uuid.UUID
    account_name: str
    topics: list[str]
    post_url: str | None
    published_at: datetime
    metrics: MetricsOut


class TopicContextIdeaOut(Model):
    id: uuid.UUID
    title: str
    status: IdeaStatus
    topics: list[str]
    score: int | None
    scheduled_for: date | None
    note: str
    updated_at: datetime


class TopicContextIdeasPoolOut(Model):
    total: int
    open_count: int
    counts_by_status: dict[str, int]
    open_ideas: list[TopicContextIdeaOut]


class TopicContextBookmarkOut(Model):
    id: uuid.UUID
    title: str
    url: str
    author: str
    platform_code: str
    status: BookmarkStatus
    topics: list[str]
    excerpt: str
    hook: str
    structure: str
    takeaway: str
    metrics: dict[str, int]
    created_at: datetime


class TopicContextTopicOut(Model):
    topic: str
    content_count: int
    post_count: int
    median_er: float
    best_platform: str | None
    last_published_at: datetime
    days_since_last_covered: int


class TopicContextOut(Model):
    generated_at: datetime
    window: Window
    lookback_days: int
    baseline_median_er: float | None
    accounts: list[TopicContextAccountOut]
    top_posts: list[TopicContextPostOut]
    bottom_posts: list[TopicContextPostOut]
    ideas_pool: TopicContextIdeasPoolOut
    recent_bookmarks: list[TopicContextBookmarkOut]
    high_performing_topics: list[TopicContextTopicOut]
