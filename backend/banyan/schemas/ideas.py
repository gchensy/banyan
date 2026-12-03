"""The ideas board and the benchmark library (docs/07 §7–§8, docs/09 §2)."""

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import Field

from .common import Model
from .contents import ContentType

IdeaStatus = Literal["inbox", "researching", "scheduled", "writing", "done", "dropped"]
BookmarkStatus = Literal["inbox", "analyzed", "adapted"]


class IdeaOut(Model):
    id: uuid.UUID
    title: str
    note: str
    status: IdeaStatus
    source_url: str | None
    topics: list[str]
    score: int | None
    scheduled_for: date | None
    created_at: datetime
    updated_at: datetime


class IdeaIn(Model):
    title: str = Field(min_length=1, max_length=200)
    note: str = Field(default="", max_length=20_000)
    topics: list[str] = Field(default_factory=list, max_length=20)
    score: int | None = Field(default=None, ge=0, le=100)
    source_url: str | None = Field(default=None, max_length=1000)
    scheduled_for: date | None = None
    status: IdeaStatus = "inbox"


class IdeaUpdateIn(Model):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    note: str | None = Field(default=None, max_length=20_000)
    topics: list[str] | None = Field(default=None, max_length=20)
    score: int | None = Field(default=None, ge=0, le=100)
    source_url: str | None = Field(default=None, max_length=1000)
    scheduled_for: date | None = None
    status: IdeaStatus | None = None


class ToContentIn(Model):
    content_type: ContentType
    platforms: list[str] = Field(default_factory=list, max_length=10)


class BookmarkMetrics(Model):
    views: int | None = Field(default=None, ge=0)
    likes: int | None = Field(default=None, ge=0)
    comments: int | None = Field(default=None, ge=0)
    shares: int | None = Field(default=None, ge=0)
    saves: int | None = Field(default=None, ge=0)


class BookmarkOut(Model):
    id: uuid.UUID
    platform_code: str
    url: str
    author: str
    title: str
    excerpt: str
    metrics: dict[str, int]
    hook: str
    structure: str
    takeaway: str
    topics: list[str]
    status: BookmarkStatus
    idea_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class BookmarkIn(Model):
    url: str = Field(min_length=1, max_length=1000)
    platform_code: str = Field(default="other", max_length=32, description="A registry platform, or 'other'")
    author: str = Field(default="", max_length=200)
    title: str = Field(default="", max_length=300)
    excerpt: str = Field(default="", description="An excerpt (≤ 2000 characters), not the whole post")
    metrics: BookmarkMetrics = Field(default_factory=BookmarkMetrics)
    hook: str = Field(default="", max_length=5000)
    structure: str = Field(default="", max_length=5000)
    takeaway: str = Field(default="", max_length=5000)
    topics: list[str] = Field(default_factory=list, max_length=20)


class BookmarkUpdateIn(Model):
    platform_code: str | None = Field(default=None, max_length=32)
    author: str | None = Field(default=None, max_length=200)
    title: str | None = Field(default=None, max_length=300)
    excerpt: str | None = None
    metrics: BookmarkMetrics | None = None
    hook: str | None = Field(default=None, max_length=5000)
    structure: str | None = Field(default=None, max_length=5000)
    takeaway: str | None = Field(default=None, max_length=5000)
    topics: list[str] | None = Field(default=None, max_length=20)
    status: BookmarkStatus | None = None
