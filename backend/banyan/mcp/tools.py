"""All 42 Banyan MCP tools (docs/08 §3.2): Pydantic v2 input schemas and service/flow dispatchers.

Every tool delegates to the exact same synchronous ``services/`` (via ``asyncio.to_thread``) and
async ``flows/`` as the REST API so behavior, permissions, and audit trails can never diverge.
No database session is ever held open across channel or network I/O.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import io
import stat
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from .. import audit
from ..actors import Actor
from ..config import Settings
from ..db.base import Database
from ..errors import ApiError, human_only
from ..flows import publishing as publishing_flows
from ..ids import new_id
from ..keys import Keys
from ..platforms.registry import PLATFORMS, get_platform
from ..routes import channels as channels_route
from ..routes import contents as contents_route
from ..routes import materials as materials_route
from ..routes import publishing as publishing_route
from ..routes import reports as reports_route
from ..schemas.account_analytics import (
    MAX_BIGINT,
    AccountsAnalyticsOut,
    AccountSnapshotOut,
    SingleAccountAnalyticsOut,
)
from ..schemas.analytics import PerformanceOut, SnapshotOut, Window
from ..schemas.common import Model, Page
from ..schemas.contents import (
    CheckOut,
    ContentListItem,
    ContentStatus,
    ContentType,
    MediaRefIn,
)
from ..schemas.history_analytics import (
    HistoryAnalyticsOut,
    HistoryDimension,
    TimeGranularity,
    TopMetric,
    TopOrder,
    TopPostsOut,
)
from ..schemas.ideas import (
    BookmarkMetrics,
    BookmarkOut,
    BookmarkStatus,
    IdeaOut,
    IdeaStatus,
    TopicSuggestOut,
)
from ..schemas.library import (
    AccountOut,
    AccountStatus,
    License,
    MaterialKind,
    MaterialOut,
    MaterialUploadOut,
    TextKind,
)
from ..schemas.platforms import PlatformOut
from ..schemas.publishing import BatchConfirmOut, JobStatus, JobSummary, TargetSpecIn
from ..schemas.reports import ReportListItemOut, ReportOut
from ..schemas.topic_context import TopicContextOut
from ..services import (
    account_analytics,
    accounts,
    analytics,
    channels,
    contents,
    history_analytics,
    ideas,
    materials,
    metrics,
    publishing,
    reports,
    topic_context,
    topic_suggestions,
)
from ..services.contents import MediaRef, VariantInput
from ..services.publishing import TargetSpec
from .protocol import TransportKind

ToolScope = Literal["read", "write", "publish"]
MIB = 1024 * 1024


@dataclass(frozen=True)
class ToolContext:
    db: Database
    settings: Settings
    keys: Keys
    actor: Actor
    transport: TransportKind
    mcp_session_id: str | None = None


ToolHandler = Callable[[ToolContext, Any], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    scope: ToolScope
    mutates: bool
    description: str
    input_model: type[BaseModel]
    handler: ToolHandler
    destructive: bool = False
    idempotent: bool | None = None
    open_world: bool = False

    def to_mcp_dict(self) -> dict[str, Any]:
        schema = self.input_model.model_json_schema()
        schema.pop("title", None)
        read_only = not self.mutates
        idempotent = read_only if self.idempotent is None else self.idempotent
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": schema,
            "annotations": {
                "readOnlyHint": read_only,
                "destructiveHint": False if read_only else self.destructive,
                "idempotentHint": idempotent,
                "openWorldHint": self.open_world,
            },
        }


def _dump(model: BaseModel) -> dict[str, Any]:
    data: dict[str, Any] = model.model_dump(mode="json")
    return data


# ================================================================================================
# Input Schemas (42 tools)
# ================================================================================================


# --- 1. Platform (1) ----------------------------------------------------------------------------


class GetPlatformCapabilitiesIn(Model):
    platform: str | None = Field(
        default=None,
        description="Optional platform code filter (xiaohongshu, x, bilibili, zhihu); omit for all.",
    )


# --- 2. Accounts (6) ----------------------------------------------------------------------------


class ListAccountsIn(Model):
    platform: str | None = Field(default=None, description="Filter by platform code.")
    status: AccountStatus | None = Field(default=None, description="Filter by account status.")
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class GetAccountIn(Model):
    account_id: uuid.UUID


class CreateAccountIn(Model):
    platform_code: str = Field(min_length=1, max_length=32)
    display_name: str = Field(default="", max_length=120)
    handle: str | None = Field(default=None, max_length=120)
    avatar_url: str | None = Field(default=None, max_length=500)
    profile_url: str | None = Field(default=None, max_length=500)
    positioning: str = Field(default="", max_length=10_000)
    cadence: str = Field(default="", max_length=200)
    notes: str | None = Field(default=None, max_length=10_000)


class UpdateAccountIn(Model):
    account_id: uuid.UUID
    display_name: str | None = Field(default=None, max_length=120)
    handle: str | None = Field(default=None, max_length=120)
    avatar_url: str | None = Field(default=None, max_length=500)
    profile_url: str | None = Field(default=None, max_length=500)
    positioning: str | None = Field(default=None, max_length=10_000)
    cadence: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=10_000)
    status: Literal["active", "disabled"] | None = None
    is_default: bool | None = None


class GetAccountAnalyticsIn(Model):
    account_id: uuid.UUID | None = Field(
        default=None, description="Specific account UUID; omit to compare all owned accounts."
    )
    account_ids: list[uuid.UUID] | None = Field(
        default=None, description="Optional list of account UUIDs for multi-account comparison."
    )
    platform: str | None = Field(default=None, description="Optional platform code filter.")
    days: int = Field(default=90, ge=7, le=365)
    since: date | None = None
    until: date | None = None


class RecordAccountSnapshotIn(Model):
    account_id: uuid.UUID
    captured_on: date | None = Field(
        default=None, description="Snapshot date in BANYAN_TIMEZONE; defaults to today."
    )
    followers: int | None = Field(default=None, ge=0, le=MAX_BIGINT)
    following: int | None = Field(default=None, ge=0, le=MAX_BIGINT)
    posts_count: int | None = Field(default=None, ge=0, le=MAX_BIGINT)
    likes_total: int | None = Field(default=None, ge=0, le=MAX_BIGINT)
    reads_total: int | None = Field(default=None, ge=0, le=MAX_BIGINT)
    collects_total: int | None = Field(default=None, ge=0, le=MAX_BIGINT)
    raw: dict[str, Any] = Field(default_factory=dict)


# --- 3. Contents (6) ----------------------------------------------------------------------------


class ListContentsIn(Model):
    status: ContentStatus | None = None
    content_type: ContentType | None = None
    platform: str | None = None
    q: str | None = Field(default=None, max_length=200)
    from_idea: bool = False
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class GetContentIn(Model):
    content_id: uuid.UUID


class CreateContentIn(Model):
    content_type: ContentType
    title: str = Field(default="", max_length=200)
    summary: str = Field(default="", max_length=500)
    body_md: str = Field(default="", max_length=200_000)
    topics: list[str] = Field(default_factory=list, max_length=20)
    platforms: list[str] = Field(default_factory=list, max_length=10)
    source_ref: str | None = Field(default=None, max_length=500)
    idea_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "Optional idea UUID to turn into content (inherits title/note/topics and moves idea to writing)."
        ),
    )


class UpdateContentIn(Model):
    content_id: uuid.UUID
    title: str | None = Field(default=None, max_length=200)
    summary: str | None = Field(default=None, max_length=500)
    body_md: str | None = Field(default=None, max_length=200_000)
    topics: list[str] | None = Field(default=None, max_length=20)
    content_type: ContentType | None = None
    status: ContentStatus | None = None
    source_ref: str | None = Field(default=None, max_length=500)


class WriteVariantIn(Model):
    content_id: uuid.UUID
    platform: str = Field(min_length=1, max_length=32)
    expected_version: int = Field(
        ge=0,
        description="Optimistic lock version read from get_content (0 when adding a new platform variant).",
    )
    title: str = Field(default="", max_length=500)
    body: str = Field(default="", max_length=100_000)
    tags: list[str] = Field(default_factory=list, max_length=50)
    extra: dict[str, Any] = Field(default_factory=dict)
    media: list[MediaRefIn] = Field(default_factory=list, max_length=50)


class ValidateVariantIn(Model):
    content_id: uuid.UUID
    platform: str = Field(min_length=1, max_length=32)
    title: str | None = Field(default=None, max_length=500)
    body: str | None = Field(default=None, max_length=100_000)
    tags: list[str] | None = Field(default=None, max_length=50)
    extra: dict[str, Any] | None = None
    media: list[MediaRefIn] | None = Field(default=None, max_length=50)


# --- 4. Publishing (7) --------------------------------------------------------------------------


class PreparePublishIn(Model):
    content_id: uuid.UUID
    targets: list[TargetSpecIn] = Field(min_length=1, max_length=20)
    scheduled_at: datetime | None = None
    idempotency_key: str | None = Field(
        default=None,
        max_length=200,
        description="Optional idempotency key; auto-generated if omitted.",
    )


class ConfirmPublishIn(Model):
    target_id: uuid.UUID | None = Field(default=None, description="Single ready publish target UUID.")
    job_id: uuid.UUID | None = Field(default=None, description="Publish job UUID for batch confirm.")
    target_ids: list[uuid.UUID] | None = Field(
        default=None,
        min_length=1,
        max_length=50,
        description="Target UUIDs within job_id for batch confirm (low/medium risk only).",
    )
    confirmed: bool = Field(
        default=False,
        description="Must be true once the human explicitly agreed to submit (docs/08 §4).",
    )

    @model_validator(mode="after")
    def _one_mode(self) -> ConfirmPublishIn:
        has_single = self.target_id is not None
        has_batch = self.job_id is not None or self.target_ids is not None
        if has_single and has_batch:
            raise ValueError("Provide either target_id OR (job_id + target_ids), not both")
        if not has_single and not (self.job_id is not None and self.target_ids):
            raise ValueError("Provide target_id, or both job_id and target_ids")
        return self


class CancelPublishIn(Model):
    target_id: uuid.UUID | None = Field(default=None, description="Cancel one publish target.")
    job_id: uuid.UUID | None = Field(default=None, description="Cancel all cancellable targets in a job.")

    @model_validator(mode="after")
    def _exactly_one(self) -> CancelPublishIn:
        if (self.target_id is None) == (self.job_id is None):
            raise ValueError("Provide exactly one of target_id or job_id")
        return self


class RetryPublishIn(Model):
    target_id: uuid.UUID


class ReschedulePublishIn(Model):
    target_id: uuid.UUID | None = Field(default=None, description="Reschedule a single pending target.")
    job_id: uuid.UUID | None = Field(default=None, description="Reschedule all pending targets of a job.")
    scheduled_at: datetime | None = Field(
        default=None, description="New UTC/ISO-8601 schedule time, or null to unschedule."
    )
    auto_submit: bool | None = Field(
        default=None, description="Human-session only; tokens always receive HUMAN_ONLY."
    )

    @model_validator(mode="after")
    def _exactly_one(self) -> ReschedulePublishIn:
        if (self.target_id is None) == (self.job_id is None):
            raise ValueError("Provide exactly one of target_id or job_id")
        return self


class ListPublishJobsIn(Model):
    status: JobStatus | None = None
    content_id: uuid.UUID | None = None
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class GetPublishJobIn(Model):
    job_id: uuid.UUID | None = Field(default=None, description="Publish job UUID.")
    target_id: uuid.UUID | None = Field(default=None, description="Single publish target UUID.")

    @model_validator(mode="after")
    def _exactly_one(self) -> GetPublishJobIn:
        if (self.job_id is None) == (self.target_id is None):
            raise ValueError("Provide exactly one of job_id or target_id")
        return self


# --- 5. Analytics / Data / Reports (9) ----------------------------------------------------------


class GetContentPerformanceIn(Model):
    content_id: uuid.UUID
    window: Window = "d7"


class GetHistoryAnalyticsIn(Model):
    dimension: HistoryDimension = "all"
    window: Window = "d7"
    granularity: TimeGranularity = "week"
    platform: str | None = None
    account_id: uuid.UUID | None = None
    since: date | None = None
    until: date | None = None
    days: int | None = Field(default=None, ge=1, le=3650)


class GetTopContentsIn(Model):
    metric: TopMetric = "er"
    window_kind: Window = "d7"
    order: TopOrder = "top"
    platform: str | None = None
    since: date | None = None
    until: date | None = None
    limit: int = Field(default=10, ge=1, le=50)


class RecordPostMetricsIn(Model):
    target_id: uuid.UUID
    views: int | None = Field(default=None, ge=0)
    likes: int | None = Field(default=None, ge=0)
    comments: int | None = Field(default=None, ge=0)
    shares: int | None = Field(default=None, ge=0)
    saves: int | None = Field(default=None, ge=0)
    captured_at: datetime | None = None
    raw: dict[str, Any] = Field(default_factory=dict)


class GetTopicContextIn(Model):
    window: Window = "d7"
    days: int = Field(default=90, ge=1, le=365)
    ideas_limit: int = Field(default=30, ge=1, le=100)
    bookmarks_limit: int = Field(default=20, ge=1, le=50)
    topics_limit: int = Field(default=10, ge=1, le=30)


class SuggestTopicsIn(Model):
    limit: int = Field(default=5, ge=1, le=20)
    lookback_days: int = Field(default=60, ge=1, le=365)
    window: Window = "d7"
    dry_run: bool = False


class ListReportsIn(Model):
    since: date | None = None
    until: date | None = None
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class GetReportIn(Model):
    report_id: uuid.UUID


class GenerateReportIn(Model):
    period_start: date | None = Field(
        default=None, description="Monday date (YYYY-MM-DD) in BANYAN_TIMEZONE; defaults to last week."
    )


# --- 6. Materials (6) ---------------------------------------------------------------------------


class ListMaterialsIn(Model):
    kind: MaterialKind | None = None
    tag: str | None = None
    q: str | None = Field(default=None, max_length=200)
    ratio: str | None = None
    min_width: int | None = Field(default=None, ge=1)
    min_height: int | None = Field(default=None, ge=1)
    max_duration_s: int | None = Field(default=None, ge=0)
    license: License | None = None
    source_material_id: uuid.UUID | None = None
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class GetMaterialIn(Model):
    material_id: uuid.UUID


class ListTextMaterialsIn(Model):
    tag: str | None = None
    q: str | None = Field(default=None, max_length=200)
    limit: int = Field(default=50, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class UploadMaterialIn(Model):
    kind: TextKind | None = Field(
        default=None,
        description="Text material kind (template, hook, tagset, note) when providing body.",
    )
    body: str | None = Field(default=None, max_length=100_000, description="Text content for text materials.")
    content_base64: str | None = Field(
        default=None, description="Base64-encoded file bytes (supported over both HTTP and stdio)."
    )
    file_path: str | None = Field(
        default=None,
        max_length=1000,
        description="Local file path (STRICTLY allowed on local stdio transport only; refused over HTTP).",
    )
    filename: str = Field(default="", max_length=255)
    title: str = Field(default="", max_length=200)
    tags: list[str] = Field(default_factory=list, max_length=50)
    license: License = "unknown"
    license_expires_on: date | None = None
    source_url: str | None = Field(default=None, max_length=500)


class UpdateMaterialIn(Model):
    material_id: uuid.UUID
    title: str | None = Field(default=None, max_length=200)
    body: str | None = Field(default=None, max_length=100_000)
    tags: list[str] | None = Field(default=None, max_length=50)
    license: License | None = None
    license_expires_on: date | None = None
    source_url: str | None = Field(default=None, max_length=500)


# --- 7. Ideas & Bookmarks (6) -------------------------------------------------------------------


class ListIdeasIn(Model):
    status: IdeaStatus | None = None
    topic: str | None = None
    q: str | None = Field(default=None, max_length=200)
    limit: int = Field(default=100, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class AddIdeaIn(Model):
    title: str = Field(min_length=1, max_length=200)
    note: str = Field(default="", max_length=20_000)
    topics: list[str] = Field(default_factory=list, max_length=20)
    score: int | None = Field(default=None, ge=0, le=100)
    source_url: str | None = Field(default=None, max_length=1000)
    scheduled_for: date | None = None
    status: IdeaStatus = "inbox"


class UpdateIdeaIn(Model):
    idea_id: uuid.UUID
    title: str | None = Field(default=None, min_length=1, max_length=200)
    note: str | None = Field(default=None, max_length=20_000)
    topics: list[str] | None = Field(default=None, max_length=20)
    score: int | None = Field(default=None, ge=0, le=100)
    source_url: str | None = Field(default=None, max_length=1000)
    scheduled_for: date | None = None
    status: IdeaStatus | None = None


class ListBookmarksIn(Model):
    status: BookmarkStatus | None = None
    platform: str | None = None
    topic: str | None = None
    q: str | None = Field(default=None, max_length=200)
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class AddBookmarkIn(Model):
    url: str = Field(min_length=1, max_length=1000)
    platform_code: str = Field(default="other", max_length=32)
    author: str = Field(default="", max_length=200)
    title: str = Field(default="", max_length=300)
    excerpt: str = Field(default="", description="Short excerpt (<= 2000 chars), never the full article.")
    metrics: BookmarkMetrics = Field(default_factory=BookmarkMetrics)
    hook: str = Field(default="", max_length=5000)
    structure: str = Field(default="", max_length=5000)
    takeaway: str = Field(default="", max_length=5000)
    topics: list[str] = Field(default_factory=list, max_length=20)


class UpdateBookmarkIn(Model):
    bookmark_id: uuid.UUID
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


# --- 8. System (1) ------------------------------------------------------------------------------


class CheckChannelHealthIn(Model):
    channel_id: uuid.UUID | None = Field(
        default=None,
        description="Optional channel UUID; omit to return the last recorded health of all visible channels.",
    )


# ================================================================================================
# Tool Handlers (sync DB calls via asyncio.to_thread; channel I/O via flows/)
# ================================================================================================


async def _handle_get_platform_capabilities(
    _ctx: ToolContext, args: GetPlatformCapabilitiesIn
) -> dict[str, Any]:
    if args.platform is not None:
        cap = get_platform(args.platform)
        if cap is None:
            raise ApiError(
                422, "UNKNOWN_PLATFORM", f"Unknown platform '{args.platform}'", {"platform": args.platform}
            )
        return {"platforms": [_dump(PlatformOut.of(cap))]}
    return {"platforms": [_dump(PlatformOut.of(p)) for p in PLATFORMS.values()]}


async def _handle_list_accounts(ctx: ToolContext, args: ListAccountsIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with ctx.db.read_session() as session:
            rows, total = accounts.list_accounts(
                session,
                ctx.actor,
                accounts.AccountFilter(
                    platform=args.platform, status=args.status, limit=args.limit, offset=args.offset
                ),
            )
            return _dump(Page[AccountOut](items=[AccountOut.model_validate(r) for r in rows], total=total))

    return await asyncio.to_thread(_run)


async def _handle_get_account(ctx: ToolContext, args: GetAccountIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with ctx.db.read_session() as session:
            return _dump(AccountOut.model_validate(accounts.get_account(session, ctx.actor, args.account_id)))

    return await asyncio.to_thread(_run)


async def _handle_create_account(ctx: ToolContext, args: CreateAccountIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with ctx.db.session() as session:
            fields = args.model_dump(exclude={"platform_code", "display_name"})
            acc = accounts.create_account(
                session,
                ctx.actor,
                platform=args.platform_code,
                display_name=args.display_name,
                **fields,
            )
            session.commit()
            return _dump(AccountOut.model_validate(acc))

    return await asyncio.to_thread(_run)


async def _handle_update_account(ctx: ToolContext, args: UpdateAccountIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        changes = args.model_dump(exclude_unset=True, exclude={"account_id"})
        with ctx.db.session() as session:
            acc = accounts.update_account(session, ctx.actor, args.account_id, changes)
            session.commit()
            return _dump(AccountOut.model_validate(acc))

    return await asyncio.to_thread(_run)


async def _handle_get_account_analytics(ctx: ToolContext, args: GetAccountAnalyticsIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with ctx.db.read_session() as session:
            if args.account_id is not None:
                data = account_analytics.single_account_analytics(
                    session,
                    ctx.actor,
                    args.account_id,
                    timezone=ctx.settings.timezone,
                    days=args.days,
                    since=args.since,
                    until=args.until,
                )
                return _dump(SingleAccountAnalyticsOut.model_validate(data))
            data = account_analytics.accounts_analytics(
                session,
                ctx.actor,
                timezone=ctx.settings.timezone,
                account_ids=args.account_ids,
                platform=args.platform,
                days=args.days,
                since=args.since,
                until=args.until,
            )
            return _dump(AccountsAnalyticsOut.model_validate(data))

    return await asyncio.to_thread(_run)


async def _handle_record_account_snapshot(ctx: ToolContext, args: RecordAccountSnapshotIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        values = args.model_dump(
            include={
                "followers",
                "following",
                "posts_count",
                "likes_total",
                "reads_total",
                "collects_total",
            }
        )
        with ctx.db.session() as session:
            snap = account_analytics.record_manual_snapshot(
                session,
                ctx.actor,
                args.account_id,
                values,
                captured_on=args.captured_on,
                raw=args.raw,
                timezone=ctx.settings.timezone,
            )
            session.commit()
            return _dump(AccountSnapshotOut.model_validate(snap))

    return await asyncio.to_thread(_run)


async def _handle_list_contents(ctx: ToolContext, args: ListContentsIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        flt = contents.ContentFilter(
            status=args.status,
            content_type=args.content_type,
            platform=args.platform,
            q=args.q,
            from_idea=args.from_idea,
            limit=args.limit,
            offset=args.offset,
        )
        with ctx.db.read_session() as session:
            rows, total = contents.list_contents(session, ctx.actor, flt)
            return _dump(
                Page[ContentListItem](items=[contents_route._list_item(r) for r in rows], total=total)
            )

    return await asyncio.to_thread(_run)


async def _handle_get_content(ctx: ToolContext, args: GetContentIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with ctx.db.read_session() as session:
            content = contents.get_content(session, ctx.actor, args.content_id)
            return _dump(contents_route.content_out(content))

    return await asyncio.to_thread(_run)


async def _handle_create_content(ctx: ToolContext, args: CreateContentIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        fields_set = args.model_fields_set
        with ctx.db.session() as session:
            if args.idea_id is not None:
                idea = ideas.get_idea(session, ctx.actor, args.idea_id)
                title = args.title if ("title" in fields_set and args.title.strip()) else idea.title
                body_md = args.body_md if ("body_md" in fields_set and args.body_md) else idea.note
                topics = args.topics if ("topics" in fields_set and args.topics) else list(idea.topics)
                content = contents.create_content(
                    session,
                    ctx.actor,
                    content_type=args.content_type,
                    title=title,
                    summary=args.summary,
                    body_md=body_md,
                    topics=topics,
                    platforms=args.platforms,
                    source_ref=args.source_ref,
                    idea_id=idea.id,
                )
                if idea.status != "writing":
                    idea.status = "writing"
                audit.record(
                    session,
                    ctx.actor,
                    "idea.to_content",
                    target_type="idea",
                    target_id=idea.id,
                    content_id=str(content.id),
                )
            else:
                content = contents.create_content(
                    session,
                    ctx.actor,
                    content_type=args.content_type,
                    title=args.title,
                    summary=args.summary,
                    body_md=args.body_md,
                    topics=args.topics,
                    platforms=args.platforms,
                    source_ref=args.source_ref,
                )
            session.commit()
            return _dump(contents_route.content_out(content))

    return await asyncio.to_thread(_run)


async def _handle_update_content(ctx: ToolContext, args: UpdateContentIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        changes = args.model_dump(exclude_unset=True, exclude={"content_id"})
        with ctx.db.session() as session:
            content = contents.update_content(session, ctx.actor, args.content_id, changes)
            session.commit()
            return _dump(contents_route.content_out(content))

    return await asyncio.to_thread(_run)


async def _handle_write_variant(ctx: ToolContext, args: WriteVariantIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        data = VariantInput(
            title=args.title,
            body=args.body,
            tags=args.tags,
            extra=args.extra,
            media=[MediaRef(m.material_id, m.role) for m in args.media],
        )
        with ctx.db.session() as session:
            variant = contents.write_variant(
                session,
                ctx.actor,
                args.content_id,
                args.platform,
                data,
                expected_version=args.expected_version,
            )
            session.commit()
            return _dump(contents_route.variant_out(variant))

    return await asyncio.to_thread(_run)


async def _handle_validate_variant(ctx: ToolContext, args: ValidateVariantIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        draft_keys = {"title", "body", "tags", "extra", "media"}
        draft: VariantInput | None = None
        if args.model_fields_set & draft_keys:
            draft = VariantInput(
                title=args.title or "",
                body=args.body or "",
                tags=args.tags or [],
                extra=args.extra or {},
                media=[MediaRef(m.material_id, m.role) for m in (args.media or [])],
            )
        with ctx.db.read_session() as session:
            checked = contents.check_variant(session, ctx.actor, args.content_id, args.platform, draft)
            val_out = contents_route._validation_out(checked.validation)
            return _dump(
                CheckOut(
                    **val_out.model_dump(),
                    word_count=dict(checked.validation.word_count),
                    rendered_body=checked.rendered_body,
                )
            )

    return await asyncio.to_thread(_run)


async def _handle_prepare_publish(ctx: ToolContext, args: PreparePublishIn) -> dict[str, Any]:
    def _create() -> tuple[uuid.UUID, bool, list[tuple[uuid.UUID, int]]]:
        key = args.idempotency_key or str(new_id())
        specs = [
            TargetSpec(t.platform, t.account_id, t.channel_id, t.auto_submit, t.scheduled_at)
            for t in args.targets
        ]
        with ctx.db.session() as session:
            created = publishing.create_job(
                session,
                ctx.actor,
                content_id=args.content_id,
                targets=specs,
                scheduled_at=args.scheduled_at,
                idempotency_key=key,
            )
            session.commit()
            target_pairs = [(t.id, t.attempts) for t in created.job.targets]
            return created.job.id, created.created, target_pairs

    job_id, is_new, target_pairs = await asyncio.to_thread(_create)
    # Trigger immediate prefill outside any DB session for newly created immediate targets;
    # future-scheduled targets stay pending until PREFILL_LEAD before scheduled_at.
    if is_new:
        for tid, attempts in target_pairs:
            await publishing_flows.dispatch_target_now(ctx.db, tid, attempts)

    def _load() -> dict[str, Any]:
        with ctx.db.read_session() as session:
            return _dump(publishing_route.job_out(publishing.get_job(session, ctx.actor, job_id)))

    return await asyncio.to_thread(_load)


async def _handle_confirm_publish(ctx: ToolContext, args: ConfirmPublishIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with ctx.db.session() as session:
            if args.target_id is not None:
                result = publishing.confirm_target(
                    session, ctx.actor, args.target_id, confirmed=args.confirmed
                )
                session.commit()
                if result.stale:
                    raise publishing_route._stale()
                return _dump(publishing_route.target_out(result.target))
            assert args.job_id is not None and args.target_ids is not None
            results = publishing.confirm_job(
                session, ctx.actor, args.job_id, args.target_ids, confirmed=args.confirmed
            )
            session.commit()
            job = publishing.get_job(session, ctx.actor, args.job_id)
            return _dump(
                BatchConfirmOut(
                    job=publishing_route.job_out(job),
                    stale_target_ids=[r.target.id for r in results if r.stale],
                )
            )

    return await asyncio.to_thread(_run)


async def _handle_cancel_publish(ctx: ToolContext, args: CancelPublishIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with ctx.db.session() as session:
            if args.target_id is not None:
                target = publishing.cancel_target(session, ctx.actor, args.target_id)
                session.commit()
                return _dump(publishing_route.target_out(target))
            assert args.job_id is not None
            job = publishing.cancel_job(session, ctx.actor, args.job_id)
            session.commit()
            return _dump(publishing_route.job_out(job))

    return await asyncio.to_thread(_run)


async def _handle_retry_publish(ctx: ToolContext, args: RetryPublishIn) -> dict[str, Any]:
    def _retry() -> tuple[uuid.UUID, int]:
        with ctx.db.session() as session:
            target = publishing.retry_target(session, ctx.actor, args.target_id)
            session.commit()
            return target.id, target.attempts

    tid, attempts = await asyncio.to_thread(_retry)
    await publishing_flows.dispatch_target_now(ctx.db, tid, attempts)

    def _load() -> dict[str, Any]:
        with ctx.db.read_session() as session:
            return _dump(publishing_route.target_out(publishing.get_target(session, ctx.actor, tid)))

    return await asyncio.to_thread(_load)


async def _handle_reschedule_publish(ctx: ToolContext, args: ReschedulePublishIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        fields = args.model_fields_set
        with ctx.db.session() as session:
            if args.target_id is not None:
                target = publishing.reschedule_target(
                    session,
                    ctx.actor,
                    args.target_id,
                    args.scheduled_at,
                    has_scheduled_at="scheduled_at" in fields,
                    auto_submit=args.auto_submit,
                    has_auto_submit="auto_submit" in fields,
                )
                session.commit()
                return _dump(publishing_route.target_out(target))
            assert args.job_id is not None
            if "auto_submit" in fields:
                if not ctx.actor.is_human:
                    raise human_only()
                raise ApiError(422, "INVALID_REQUEST", "auto_submit can only be toggled on a target_id")
            if "scheduled_at" not in fields:
                raise ApiError(422, "INVALID_REQUEST", "Provide scheduled_at when rescheduling a job")
            job = publishing.reschedule_job(session, ctx.actor, args.job_id, args.scheduled_at)
            session.commit()
            return _dump(publishing_route.job_out(job))

    return await asyncio.to_thread(_run)


async def _handle_list_publish_jobs(ctx: ToolContext, args: ListPublishJobsIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        flt = publishing.JobFilter(
            status=args.status, content_id=args.content_id, limit=args.limit, offset=args.offset
        )
        with ctx.db.read_session() as session:
            rows, total = publishing.list_jobs(session, ctx.actor, flt)
            return _dump(Page[JobSummary](items=[publishing_route._summary(j) for j in rows], total=total))

    return await asyncio.to_thread(_run)


async def _handle_get_publish_job(ctx: ToolContext, args: GetPublishJobIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with ctx.db.read_session() as session:
            if args.job_id is not None:
                return _dump(publishing_route.job_out(publishing.get_job(session, ctx.actor, args.job_id)))
            assert args.target_id is not None
            return _dump(
                publishing_route.target_out(publishing.get_target(session, ctx.actor, args.target_id))
            )

    return await asyncio.to_thread(_run)


async def _handle_get_content_performance(ctx: ToolContext, args: GetContentPerformanceIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with ctx.db.read_session() as session:
            data = analytics.content_performance(session, ctx.actor, args.content_id, args.window)
            return _dump(PerformanceOut.model_validate(data))

    return await asyncio.to_thread(_run)


async def _handle_get_history_analytics(ctx: ToolContext, args: GetHistoryAnalyticsIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with ctx.db.read_session() as session:
            data = history_analytics.history_analytics(
                session,
                ctx.actor,
                timezone=ctx.settings.timezone,
                dimension=args.dimension,
                window=args.window,
                granularity=args.granularity,
                platform=args.platform,
                account_id=args.account_id,
                since=args.since,
                until=args.until,
                days=args.days,
            )
            return _dump(HistoryAnalyticsOut.model_validate(data))

    return await asyncio.to_thread(_run)


async def _handle_get_top_contents(ctx: ToolContext, args: GetTopContentsIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with ctx.db.read_session() as session:
            data = history_analytics.top_posts(
                session,
                ctx.actor,
                timezone=ctx.settings.timezone,
                metric=args.metric,
                window_kind=args.window_kind,
                order=args.order,
                platform=args.platform,
                since=args.since,
                until=args.until,
                limit=args.limit,
            )
            return _dump(TopPostsOut.model_validate(data))

    return await asyncio.to_thread(_run)


async def _handle_record_post_metrics(ctx: ToolContext, args: RecordPostMetricsIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        values = args.model_dump(include={"views", "likes", "comments", "shares", "saves"})
        with ctx.db.session() as session:
            snap = metrics.record(
                session,
                ctx.actor,
                args.target_id,
                values,
                captured_at=args.captured_at,
                raw=args.raw,
            )
            session.commit()
            return _dump(SnapshotOut.model_validate(snap))

    return await asyncio.to_thread(_run)


async def _handle_get_topic_context(ctx: ToolContext, args: GetTopicContextIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with ctx.db.read_session() as session:
            data = topic_context.get_topic_context(
                session,
                ctx.actor,
                window=args.window,
                days=args.days,
                ideas_limit=args.ideas_limit,
                bookmarks_limit=args.bookmarks_limit,
                topics_limit=args.topics_limit,
            )
            return _dump(TopicContextOut.model_validate(data))

    return await asyncio.to_thread(_run)


async def _handle_suggest_topics(ctx: ToolContext, args: SuggestTopicsIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with ctx.db.session() as session:
            data = topic_suggestions.suggest_topics(
                session,
                ctx.actor,
                limit=args.limit,
                lookback_days=args.lookback_days,
                window=args.window,
                dry_run=args.dry_run,
            )
            if not args.dry_run:
                session.commit()
            return _dump(TopicSuggestOut.model_validate(data))

    return await asyncio.to_thread(_run)


async def _handle_list_reports(ctx: ToolContext, args: ListReportsIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with ctx.db.read_session() as session:
            rows, total = reports.list_reports(
                session,
                ctx.actor,
                since=args.since,
                until=args.until,
                limit=args.limit,
                offset=args.offset,
            )
            return _dump(
                Page[ReportListItemOut](items=[reports_route._list_item(r) for r in rows], total=total)
            )

    return await asyncio.to_thread(_run)


async def _handle_get_report(ctx: ToolContext, args: GetReportIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with ctx.db.read_session() as session:
            return _dump(ReportOut.model_validate(reports.get_report(session, ctx.actor, args.report_id)))

    return await asyncio.to_thread(_run)


async def _handle_generate_report(ctx: ToolContext, args: GenerateReportIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with ctx.db.session() as session:
            report = reports.generate_report(
                session,
                ctx.actor,
                period_start=args.period_start,
                timezone=ctx.settings.timezone,
                trigger="manual",
            )
            session.commit()
            return _dump(ReportOut.model_validate(report))

    return await asyncio.to_thread(_run)


async def _handle_list_materials(ctx: ToolContext, args: ListMaterialsIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        flt = materials.MaterialFilter(
            kind=args.kind,
            tag=args.tag,
            q=args.q,
            ratio=args.ratio,
            min_width=args.min_width,
            min_height=args.min_height,
            max_duration_s=args.max_duration_s,
            license=args.license,
            source_material_id=args.source_material_id,
            limit=args.limit,
            offset=args.offset,
        )
        with ctx.db.read_session() as session:
            rows, total = materials.list_materials(session, ctx.actor, flt)
            return _dump(Page[MaterialOut](items=[materials_route.out(r) for r in rows], total=total))

    return await asyncio.to_thread(_run)


async def _handle_get_material(ctx: ToolContext, args: GetMaterialIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with ctx.db.read_session() as session:
            mat = materials.get_material(session, ctx.actor, args.material_id)
            usages = materials.list_material_usages(session, ctx.actor, mat.id)
            payload = _dump(materials_route.out(mat))
            payload["usages"] = [
                {
                    "content_id": str(u.content_id),
                    "content_title": u.content_title,
                    "platform_code": u.platform_code,
                    "role": u.role,
                    "position": u.position,
                }
                for u in usages
            ]
            return payload

    return await asyncio.to_thread(_run)


async def _handle_list_tagsets(ctx: ToolContext, args: ListTextMaterialsIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with ctx.db.read_session() as session:
            rows, total = materials.list_tagsets(
                session, ctx.actor, tag=args.tag, q=args.q, limit=args.limit, offset=args.offset
            )
            items = [
                {**_dump(materials_route.out(r)), "tag_items": materials.parse_tagset_items(r)} for r in rows
            ]
            return {"items": items, "total": total}

    return await asyncio.to_thread(_run)


async def _handle_list_hooks(ctx: ToolContext, args: ListTextMaterialsIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with ctx.db.read_session() as session:
            rows, total = materials.list_hooks(
                session, ctx.actor, tag=args.tag, q=args.q, limit=args.limit, offset=args.offset
            )
            return _dump(Page[MaterialOut](items=[materials_route.out(r) for r in rows], total=total))

    return await asyncio.to_thread(_run)


def _validate_local_file_path(raw_path: str, *, max_bytes: int) -> Path:
    """Validate a local file path for stdio-only uploads (blocks traversal, non-regular files, oversize)."""
    cleaned = raw_path.strip()
    if not cleaned or "\x00" in cleaned:
        raise ApiError(422, "INVALID_FILE_PATH", "file_path must be a valid local file path")
    candidate = Path(cleaned)
    if any(part == ".." for part in candidate.parts):
        raise ApiError(422, "INVALID_FILE_PATH", "Path traversal ('..') is not allowed in file_path")
    try:
        resolved = candidate.expanduser().resolve()
        st = resolved.stat()
    except OSError as error:
        raise ApiError(404, "NOT_FOUND", "Local file not found") from error
    if not stat.S_ISREG(st.st_mode):
        raise ApiError(422, "INVALID_FILE_PATH", "file_path must point to a regular file")
    if st.st_size == 0:
        raise ApiError(422, "EMPTY_FILE", "The file is empty")
    if st.st_size > max_bytes:
        raise ApiError(
            413,
            "FILE_TOO_LARGE",
            "The file is larger than the upload limit",
            {"max_bytes": max_bytes},
        )
    return resolved


async def _handle_upload_material(ctx: ToolContext, args: UploadMaterialIn) -> dict[str, Any]:
    # Hard security gate: NEVER allow server-local file_path access over Streamable HTTP (no fs oracle!).
    if args.file_path is not None and ctx.transport != "stdio":
        raise ApiError(
            403,
            "FORBIDDEN",
            "Local file_path uploads are only permitted over local stdio transport; "
            "use content_base64 or text material over HTTP",
        )

    has_text = args.body is not None
    has_b64 = args.content_base64 is not None
    has_path = args.file_path is not None
    modes = int(has_text) + int(has_b64) + int(has_path)
    if modes != 1:
        raise ApiError(
            422,
            "INVALID_REQUEST",
            "Provide exactly one of: (kind + body) for text material, content_base64, "
            "or file_path (stdio only)",
        )

    max_bytes = ctx.settings.max_upload_mb * MIB

    def _run() -> dict[str, Any]:
        if has_text:
            assert args.body is not None
            if args.kind is None:
                raise ApiError(
                    422,
                    "INVALID_KIND",
                    "Text materials require kind (template, hook, tagset, or note)",
                )
            with ctx.db.session() as session:
                mat = materials.create_text(
                    session,
                    ctx.actor,
                    kind=args.kind,
                    title=args.title,
                    body=args.body,
                    tags=args.tags,
                    source_url=args.source_url,
                )
                session.commit()
                return _dump(MaterialUploadOut(material=materials_route.out(mat), deduplicated=False))

        if has_b64:
            assert args.content_base64 is not None
            encoded = "".join(args.content_base64.split())
            if not encoded:
                raise ApiError(422, "EMPTY_FILE", "content_base64 is empty")
            if len(encoded) > (max_bytes * 4 // 3) + 1024:
                raise ApiError(
                    413,
                    "FILE_TOO_LARGE",
                    "The file is larger than the upload limit",
                    {"max_bytes": max_bytes},
                )
            try:
                raw_bytes = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError) as error:
                raise ApiError(422, "INVALID_BASE64", "content_base64 is not valid base64") from error
            if len(raw_bytes) > max_bytes:
                raise ApiError(
                    413,
                    "FILE_TOO_LARGE",
                    "The file is larger than the upload limit",
                    {"max_bytes": max_bytes},
                )
            with ctx.db.session() as session:
                result = materials.upload(
                    session,
                    ctx.actor,
                    io.BytesIO(raw_bytes),
                    data_dir=ctx.settings.data_dir,
                    max_bytes=max_bytes,
                    filename=args.filename,
                    title=args.title,
                    tags=args.tags,
                    license=args.license,
                    license_expires_on=args.license_expires_on,
                    source_url=args.source_url,
                )
                return _dump(
                    MaterialUploadOut(
                        material=materials_route.out(result.material), deduplicated=result.deduplicated
                    )
                )

        assert args.file_path is not None
        resolved = _validate_local_file_path(args.file_path, max_bytes=max_bytes)
        with resolved.open("rb") as stream, ctx.db.session() as session:
            result = materials.upload(
                session,
                ctx.actor,
                stream,
                data_dir=ctx.settings.data_dir,
                max_bytes=max_bytes,
                filename=args.filename or resolved.name,
                title=args.title,
                tags=args.tags,
                license=args.license,
                license_expires_on=args.license_expires_on,
                source_url=args.source_url,
            )
            return _dump(
                MaterialUploadOut(
                    material=materials_route.out(result.material), deduplicated=result.deduplicated
                )
            )

    return await asyncio.to_thread(_run)


async def _handle_update_material(ctx: ToolContext, args: UpdateMaterialIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        changes = args.model_dump(exclude_unset=True, exclude={"material_id"})
        with ctx.db.session() as session:
            mat = materials.update_material(session, ctx.actor, args.material_id, changes)
            session.commit()
            return _dump(materials_route.out(mat))

    return await asyncio.to_thread(_run)


async def _handle_list_ideas(ctx: ToolContext, args: ListIdeasIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        flt = ideas.IdeaFilter(
            status=args.status, topic=args.topic, q=args.q, limit=args.limit, offset=args.offset
        )
        with ctx.db.read_session() as session:
            rows, total = ideas.list_ideas(session, ctx.actor, flt)
            return _dump(Page[IdeaOut](items=[IdeaOut.model_validate(r) for r in rows], total=total))

    return await asyncio.to_thread(_run)


async def _handle_add_idea(ctx: ToolContext, args: AddIdeaIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with ctx.db.session() as session:
            idea = ideas.create_idea(session, ctx.actor, **args.model_dump())
            session.commit()
            return _dump(IdeaOut.model_validate(idea))

    return await asyncio.to_thread(_run)


async def _handle_update_idea(ctx: ToolContext, args: UpdateIdeaIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        changes = args.model_dump(exclude_unset=True, exclude={"idea_id"})
        with ctx.db.session() as session:
            idea = ideas.update_idea(session, ctx.actor, args.idea_id, changes)
            session.commit()
            return _dump(IdeaOut.model_validate(idea))

    return await asyncio.to_thread(_run)


async def _handle_list_bookmarks(ctx: ToolContext, args: ListBookmarksIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        flt = ideas.BookmarkFilter(
            status=args.status,
            platform=args.platform,
            topic=args.topic,
            q=args.q,
            limit=args.limit,
            offset=args.offset,
        )
        with ctx.db.read_session() as session:
            rows, total = ideas.list_bookmarks(session, ctx.actor, flt)
            return _dump(Page[BookmarkOut](items=[BookmarkOut.model_validate(r) for r in rows], total=total))

    return await asyncio.to_thread(_run)


async def _handle_add_bookmark(ctx: ToolContext, args: AddBookmarkIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        with ctx.db.session() as session:
            bm = ideas.create_bookmark(session, ctx.actor, **args.model_dump())
            session.commit()
            return _dump(BookmarkOut.model_validate(bm))

    return await asyncio.to_thread(_run)


async def _handle_update_bookmark(ctx: ToolContext, args: UpdateBookmarkIn) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        changes = args.model_dump(exclude_unset=True, exclude={"bookmark_id"})
        with ctx.db.session() as session:
            bm = ideas.update_bookmark(session, ctx.actor, args.bookmark_id, changes)
            session.commit()
            return _dump(BookmarkOut.model_validate(bm))

    return await asyncio.to_thread(_run)


async def _handle_check_channel_health(ctx: ToolContext, args: CheckChannelHealthIn) -> dict[str, Any]:
    """Read-only snapshot of last recorded channel health — never triggers live probes or decrypts secrets."""

    def _run() -> dict[str, Any]:
        with ctx.db.read_session() as session:
            if args.channel_id is not None:
                ch = channels.get_channel(session, ctx.actor, args.channel_id)
                out = channels_route.channel_out(ch, ctx.actor, cipher=None)
                return {"channels": [_dump(out)], "total": 1}
            rows = channels.list_channels(session, ctx.actor)
            return {
                "channels": [_dump(channels_route.channel_out(c, ctx.actor, cipher=None)) for c in rows],
                "total": len(rows),
            }

    return await asyncio.to_thread(_run)


# ================================================================================================
# Tool Registry (exact 42 tools from docs/08 §3.2)
# ================================================================================================

TOOL_SPECS: tuple[ToolSpec, ...] = (
    # Platform (1)
    ToolSpec(
        name="get_platform_capabilities",
        scope="read",
        mutates=False,
        description=(
            "[scope: read | read-only] Return the platform capability registry "
            "(character limits, counters, media rules, tag syntax, risk levels). "
            "Always read this before calling write_variant."
        ),
        input_model=GetPlatformCapabilitiesIn,
        handler=_handle_get_platform_capabilities,
    ),
    # Accounts (6)
    ToolSpec(
        name="list_accounts",
        scope="read",
        mutates=False,
        description=(
            "[scope: read | read-only] List owned social media accounts, statuses, and profiles "
            "(never returns secret credentials)."
        ),
        input_model=ListAccountsIn,
        handler=_handle_list_accounts,
    ),
    ToolSpec(
        name="get_account",
        scope="read",
        mutates=False,
        description=(
            "[scope: read | read-only] Read one owned account's profile, status, and safe credential summary."
        ),
        input_model=GetAccountIn,
        handler=_handle_get_account,
    ),
    ToolSpec(
        name="create_account",
        scope="write",
        mutates=True,
        description="[scope: write | mutates state] Create a manual platform account profile.",
        input_model=CreateAccountIn,
        handler=_handle_create_account,
    ),
    ToolSpec(
        name="update_account",
        scope="write",
        mutates=True,
        description=(
            "[scope: write | mutates state] Update an account's profile "
            "(positioning, cadence, notes, handle, display_name, status, is_default)."
        ),
        input_model=UpdateAccountIn,
        handler=_handle_update_account,
        idempotent=True,
    ),
    ToolSpec(
        name="get_account_analytics",
        scope="read",
        mutates=False,
        description=(
            "[scope: read | read-only] Return account growth curves, 30-day net gain, weekly cadence, "
            "and rule-based anomaly alerts (single account when account_id is set, else all accounts)."
        ),
        input_model=GetAccountAnalyticsIn,
        handler=_handle_get_account_analytics,
    ),
    ToolSpec(
        name="record_account_snapshot",
        scope="write",
        mutates=True,
        description=(
            "[scope: write | mutates state] Manually backfill one daily account snapshot "
            "(stored with source='manual'; omit missing numbers rather than sending 0)."
        ),
        input_model=RecordAccountSnapshotIn,
        handler=_handle_record_account_snapshot,
        idempotent=True,
    ),
    # Contents (6)
    ToolSpec(
        name="list_contents",
        scope="read",
        mutates=False,
        description=(
            "[scope: read | read-only] List master content drafts and variant summaries with filters."
        ),
        input_model=ListContentsIn,
        handler=_handle_list_contents,
    ),
    ToolSpec(
        name="get_content",
        scope="read",
        mutates=False,
        description=(
            "[scope: read | read-only] Read a master draft and all its platform variants "
            "(including each variant's optimistic-lock version and validation state)."
        ),
        input_model=GetContentIn,
        handler=_handle_get_content,
    ),
    ToolSpec(
        name="create_content",
        scope="write",
        mutates=True,
        description=(
            "[scope: write | mutates state] Create a new master content draft (from scratch or from idea_id) "
            "with empty variants for the requested platforms."
        ),
        input_model=CreateContentIn,
        handler=_handle_create_content,
    ),
    ToolSpec(
        name="update_content",
        scope="write",
        mutates=True,
        description=(
            "[scope: write | mutates state] Update master draft fields "
            "(title, summary, body_md, topics, content_type, status, source_ref)."
        ),
        input_model=UpdateContentIn,
        handler=_handle_update_content,
        idempotent=True,
    ),
    ToolSpec(
        name="write_variant",
        scope="write",
        mutates=True,
        description=(
            "[scope: write | mutates state] Write a platform variant and auto-validate it. "
            "Requires expected_version from get_content (returns VERSION_CONFLICT on mismatch) "
            "and stamps agent_modified_at so a human must review and approve it in the UI."
        ),
        input_model=WriteVariantIn,
        handler=_handle_write_variant,
    ),
    ToolSpec(
        name="validate_variant",
        scope="read",
        mutates=False,
        description=(
            "[scope: read | read-only] Run platform validation rules on a stored variant or unsaved draft "
            "without mutating state; returns issues, platform word_count, and rendered_body."
        ),
        input_model=ValidateVariantIn,
        handler=_handle_validate_variant,
    ),
    # Publishing (7)
    ToolSpec(
        name="prepare_publish",
        scope="write",
        mutates=True,
        description=(
            "[scope: write | mutates state] Create a publish job for approved variants and trigger prefill. "
            "Never submits: targets stop at ready (api/mcp) or awaiting_manual/filling (manual/extension)."
        ),
        input_model=PreparePublishIn,
        handler=_handle_prepare_publish,
        open_world=True,
    ),
    ToolSpec(
        name="confirm_publish",
        scope="publish",
        mutates=True,
        description=(
            "[scope: publish | mutates state] Submit a ready publish target (or low/medium batch). "
            "Requires token publish scope, human-enabled allow_agent_submit=true, confirmed=true, and "
            "low/medium platform risk. High-risk platforms are ALWAYS refused with HIGH_RISK_REQUIRES_UI."
        ),
        input_model=ConfirmPublishIn,
        handler=_handle_confirm_publish,
        destructive=True,
        open_world=True,
    ),
    ToolSpec(
        name="cancel_publish",
        scope="write",
        mutates=True,
        description="[scope: write | mutates state] Cancel a pre-submission publish target or publish job.",
        input_model=CancelPublishIn,
        handler=_handle_cancel_publish,
        destructive=True,
        open_world=True,
    ),
    ToolSpec(
        name="retry_publish",
        scope="write",
        mutates=True,
        description=(
            "[scope: write | mutates state] Retry a failed publish target (max 3 retries); "
            "re-prefills only and still requires fresh confirmation."
        ),
        input_model=RetryPublishIn,
        handler=_handle_retry_publish,
        open_world=True,
    ),
    ToolSpec(
        name="reschedule_publish",
        scope="write",
        mutates=True,
        description=(
            "[scope: write | mutates state] Reschedule pending publish target(s) before prefill starts; "
            "token rescheduling clears any auto_submit flag (setting auto_submit is HUMAN_ONLY)."
        ),
        input_model=ReschedulePublishIn,
        handler=_handle_reschedule_publish,
        idempotent=True,
    ),
    ToolSpec(
        name="list_publish_jobs",
        scope="read",
        mutates=False,
        description="[scope: read | read-only] List publish jobs and per-state target counts.",
        input_model=ListPublishJobsIn,
        handler=_handle_list_publish_jobs,
    ),
    ToolSpec(
        name="get_publish_job",
        scope="read",
        mutates=False,
        description=(
            "[scope: read | read-only] Inspect a publish job (with all targets) or a single publish target."
        ),
        input_model=GetPublishJobIn,
        handler=_handle_get_publish_job,
    ),
    # Analytics / Data / Reports (9)
    ToolSpec(
        name="get_content_performance",
        scope="read",
        mutates=False,
        description=(
            "[scope: read | read-only] Cross-platform performance ratios (ER, like/comment/save rate) "
            "for one content across its published targets."
        ),
        input_model=GetContentPerformanceIn,
        handler=_handle_get_content_performance,
    ),
    ToolSpec(
        name="get_history_analytics",
        scope="read",
        mutates=False,
        description=(
            "[scope: read | read-only] 5-dimension historical analytics "
            "(content, platform, topic/tag/series, format including x_thread, time trend/heatmap/anomalies)."
        ),
        input_model=GetHistoryAnalyticsIn,
        handler=_handle_get_history_analytics,
    ),
    ToolSpec(
        name="get_top_contents",
        scope="read",
        mutates=False,
        description=(
            "[scope: read | read-only] Top or bottom N published posts ranked by a chosen ratio or metric."
        ),
        input_model=GetTopContentsIn,
        handler=_handle_get_top_contents,
    ),
    ToolSpec(
        name="record_post_metrics",
        scope="write",
        mutates=True,
        description=(
            "[scope: write | mutates state] Manually backfill post metrics for a published target "
            "(stored with source='manual'; omit unavailable numbers instead of sending 0)."
        ),
        input_model=RecordPostMetricsIn,
        handler=_handle_record_post_metrics,
    ),
    ToolSpec(
        name="get_topic_context",
        scope="read",
        mutates=False,
        description=(
            "[scope: read | read-only] Bounded ideation context bundle: active account profiles "
            "(no credentials), Top/Bottom 5 posts, open ideas pool, recent bookmarks, and high-ER topics."
        ),
        input_model=GetTopicContextIn,
        handler=_handle_get_topic_context,
    ),
    ToolSpec(
        name="suggest_topics",
        scope="write",
        mutates=True,
        description=(
            "[scope: write | mutates state] Run server-side rule-based topic suggestions and write "
            "non-duplicate proposals to ideas inbox (or preview with dry_run=true)."
        ),
        input_model=SuggestTopicsIn,
        handler=_handle_suggest_topics,
    ),
    ToolSpec(
        name="list_reports",
        scope="read",
        mutates=False,
        description="[scope: read | read-only] List generated weekly analytics reports.",
        input_model=ListReportsIn,
        handler=_handle_list_reports,
    ),
    ToolSpec(
        name="get_report",
        scope="read",
        mutates=False,
        description=(
            "[scope: read | read-only] Read one weekly report including Markdown body_md and structured data."
        ),
        input_model=GetReportIn,
        handler=_handle_get_report,
    ),
    ToolSpec(
        name="generate_report",
        scope="write",
        mutates=True,
        description="[scope: write | mutates state] Generate or refresh a Mon-Sun weekly analytics report.",
        input_model=GenerateReportIn,
        handler=_handle_generate_report,
        idempotent=True,
    ),
    # Materials (6)
    ToolSpec(
        name="list_materials",
        scope="read",
        mutates=False,
        description="[scope: read | read-only] Search and filter uploaded media and reusable text materials.",
        input_model=ListMaterialsIn,
        handler=_handle_list_materials,
    ),
    ToolSpec(
        name="get_material",
        scope="read",
        mutates=False,
        description="[scope: read | read-only] Read one material's metadata and content usage history.",
        input_model=GetMaterialIn,
        handler=_handle_get_material,
    ),
    ToolSpec(
        name="list_tagsets",
        scope="read",
        mutates=False,
        description="[scope: read | read-only] List reusable tagset text materials and parsed tag_items.",
        input_model=ListTextMaterialsIn,
        handler=_handle_list_tagsets,
    ),
    ToolSpec(
        name="list_hooks",
        scope="read",
        mutates=False,
        description="[scope: read | read-only] List reusable opening hook text materials.",
        input_model=ListTextMaterialsIn,
        handler=_handle_list_hooks,
    ),
    ToolSpec(
        name="upload_material",
        scope="write",
        mutates=True,
        description=(
            "[scope: write | mutates state] Create a text material (kind + body), upload a file via "
            "content_base64 (HTTP & stdio), or upload from local file_path (local stdio transport ONLY)."
        ),
        input_model=UploadMaterialIn,
        handler=_handle_upload_material,
    ),
    ToolSpec(
        name="update_material",
        scope="write",
        mutates=True,
        description=(
            "[scope: write | mutates state] Update material title, body (text only), tags, or license."
        ),
        input_model=UpdateMaterialIn,
        handler=_handle_update_material,
        idempotent=True,
    ),
    # Ideas & Bookmarks (6)
    ToolSpec(
        name="list_ideas",
        scope="read",
        mutates=False,
        description=(
            "[scope: read | read-only] List ideas in the topic pool (filter by status, topic, query)."
        ),
        input_model=ListIdeasIn,
        handler=_handle_list_ideas,
    ),
    ToolSpec(
        name="add_idea",
        scope="write",
        mutates=True,
        description="[scope: write | mutates state] Add a candidate idea to the pool (defaults to inbox).",
        input_model=AddIdeaIn,
        handler=_handle_add_idea,
    ),
    ToolSpec(
        name="update_idea",
        scope="write",
        mutates=True,
        description=(
            "[scope: write | mutates state] Update an existing idea's title, note, topics, score, or status."
        ),
        input_model=UpdateIdeaIn,
        handler=_handle_update_idea,
        idempotent=True,
    ),
    ToolSpec(
        name="list_bookmarks",
        scope="read",
        mutates=False,
        description="[scope: read | read-only] List competitor bookmarks with filters.",
        input_model=ListBookmarksIn,
        handler=_handle_list_bookmarks,
    ),
    ToolSpec(
        name="add_bookmark",
        scope="write",
        mutates=True,
        description=(
            "[scope: write | mutates state] Save a competitor bookmark with short excerpt (<= 2000 chars) "
            "and optional teardown fields."
        ),
        input_model=AddBookmarkIn,
        handler=_handle_add_bookmark,
    ),
    ToolSpec(
        name="update_bookmark",
        scope="write",
        mutates=True,
        description=(
            "[scope: write | mutates state] Update a competitor bookmark; filling hook/structure/takeaway "
            "automatically advances inbox -> analyzed."
        ),
        input_model=UpdateBookmarkIn,
        handler=_handle_update_bookmark,
        idempotent=True,
    ),
    # System (1)
    ToolSpec(
        name="check_channel_health",
        scope="read",
        mutates=False,
        description=(
            "[scope: read | read-only] Read the last recorded health status of visible channels without "
            "triggering a live network probe (live probes are admin-only REST POST /channels/{id}/check)."
        ),
        input_model=CheckChannelHealthIn,
        handler=_handle_check_channel_health,
    ),
)

TOOLS_BY_NAME: dict[str, ToolSpec] = {spec.name: spec for spec in TOOL_SPECS}
assert len(TOOLS_BY_NAME) == 42, f"Expected 42 MCP tools, got {len(TOOLS_BY_NAME)}"
