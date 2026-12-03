"""Contents, variants, validation results and word lists (docs/09 §2)."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from .common import Model

ContentType = Literal["dynamic", "article", "video"]
ContentStatus = Literal["draft", "published", "archived"]
VariantStatus = Literal["empty", "draft", "valid", "approved"]
MediaRole = Literal["cover", "inline", "video"]
Wordlist = Literal["sensitive", "commercial"]


class IssueOut(Model):
    level: Literal["block", "warn", "info"]
    rule: str = Field(description="Stable code, e.g. body_length; the UI writes its own message from it")
    message: str = Field(description="English fallback")
    path: str = Field(description="title, body, thread[0], media[2], tags[1], cover…")
    params: dict[str, Any]


class ValidationOut(Model):
    ok: bool
    issues: list[IssueOut]
    checked_at: datetime | None = None


class CheckOut(ValidationOut):
    """What ``validate`` returns: the issues, plus the platform's own count and the body as posted,
    so the editor shows the server's numbers rather than an estimate."""

    word_count: dict[str, int]
    rendered_body: str


class VariantMediaOut(Model):
    material_id: uuid.UUID
    role: MediaRole
    position: int
    kind: str
    title: str
    width: int | None
    height: int | None


class VariantOut(Model):
    id: uuid.UUID
    platform_code: str
    title: str
    body: str
    rendered_body: str = Field(description="The body as it will be posted, in-body tags appended")
    tags: list[str]
    extra: dict[str, Any]
    media: list[VariantMediaOut]
    status: VariantStatus
    version: int
    validation: ValidationOut | None
    validation_ok: bool
    word_count: dict[str, int]
    agent_modified_at: datetime | None
    approved_by: uuid.UUID | None
    approved_at: datetime | None
    targets: dict[str, int] = Field(
        default_factory=dict,
        description="This variant's publish targets by state, e.g. {success: 2, failed: 1}",
    )
    created_at: datetime
    updated_at: datetime


class VariantSummary(Model):
    platform_code: str
    status: VariantStatus
    version: int
    validation_ok: bool
    agent_modified: bool


class ContentFields(Model):
    id: uuid.UUID
    title: str
    summary: str
    content_type: ContentType
    topics: list[str]
    status: ContentStatus
    source_ref: str | None
    idea_id: uuid.UUID | None = Field(description="The idea it was written from")
    created_at: datetime
    updated_at: datetime
    published_at: datetime | None


class ContentOut(ContentFields):
    body_md: str
    variants: list[VariantOut]


class ContentListItem(ContentFields):
    variants: list[VariantSummary]


class ContentCreateIn(Model):
    content_type: ContentType
    title: str = Field(default="", max_length=200)
    summary: str = Field(default="", max_length=500)
    body_md: str = Field(default="", max_length=200_000)
    topics: list[str] = Field(default_factory=list, max_length=20)
    platforms: list[str] = Field(
        default_factory=list, max_length=10, description="Creates an empty variant each"
    )
    source_ref: str | None = Field(default=None, max_length=500)


class ContentUpdateIn(Model):
    title: str | None = Field(default=None, max_length=200)
    summary: str | None = Field(default=None, max_length=500)
    body_md: str | None = Field(default=None, max_length=200_000)
    topics: list[str] | None = Field(default=None, max_length=20)
    content_type: ContentType | None = Field(
        default=None, description="Re-validates every variant and clears their approvals"
    )
    status: ContentStatus | None = Field(
        default=None,
        description="'archived' archives; 'draft' or 'published' restores (the system picks which)",
    )
    source_ref: str | None = Field(default=None, max_length=500)


class MediaRefIn(Model):
    material_id: uuid.UUID
    role: MediaRole = "inline"


class VariantIn(Model):
    """The whole variant: PUT replaces it."""

    title: str = Field(default="", max_length=500)
    body: str = Field(default="", max_length=100_000)
    tags: list[str] = Field(default_factory=list, max_length=50)
    extra: dict[str, Any] = Field(
        default_factory=dict, description='Platform fields, e.g. X: {"thread": ["second post", "third"]}'
    )
    media: list[MediaRefIn] = Field(default_factory=list, max_length=50)


class WordlistOut(Model):
    name: Wordlist
    terms: list[str]


class WordlistIn(Model):
    terms: list[str] = Field(max_length=2000)
