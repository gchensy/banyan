"""The channel adapter protocol (docs/02 §5).

Adapters are ``async`` and never touch the database: the flows hand them a plain snapshot of the
target, and write back what they return. That keeps "never hold a transaction across a network
call" true by construction.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol

FillState = Literal["ready", "filling", "awaiting_manual"]
SubmitState = Literal["success", "submitting", "failed", "unknown"]
ReconcileState = Literal["published", "not_found", "still_unknown"]
HealthStatus = Literal["ok", "degraded", "down", "unknown"]
AccountHealthStatus = Literal["active", "expiring", "expired", "unknown"]
MetricSource = Literal["api", "mcp", "import", "manual"]


def optional_int(value: Any) -> int | None:
    """Parse a non-negative integer metric; missing, boolean, or unparseable values stay ``None``.

    Per docs/04 §5 and docs/06 §8, unavailable metrics must remain ``None`` and never default to 0.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isascii() and stripped.isdigit():
            return int(stripped)
    return None


@dataclass(frozen=True)
class TargetSnapshot:
    """What an adapter needs to know about a target; ``payload`` is the frozen post (docs/03 §4.D)."""

    target_id: uuid.UUID
    platform: str
    content_type: str
    payload: dict[str, Any]
    account_handle: str | None = None
    remote_account_id: str | None = None
    channel_config: dict[str, Any] = field(default_factory=dict)
    channel_secrets: dict[str, Any] = field(default_factory=dict, repr=False)
    credentials: dict[str, Any] = field(default_factory=dict, repr=False)
    media_paths: dict[str, str] = field(default_factory=dict)
    data_dir: str | None = None
    started_at: datetime | None = None
    external_id: str | None = None


@dataclass(frozen=True)
class FillResult:
    """``awaiting_manual``: a person publishes on the platform (manual channel, extension).
    ``ready``: filled and waiting for a confirmation. ``filling``: asynchronous, poll later."""

    state: FillState
    handle: str | None = None
    filled_url: str | None = None
    summary: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SubmitResult:
    """``failed`` only when the channel is sure nothing went out; ``unknown`` (or raising
    ``SubmitOutcomeUnknown``) when the outcome cannot be confirmed and must never auto-retry."""

    state: SubmitState
    post_url: str | None = None
    external_id: str | None = None
    published_at: datetime | None = None
    error: str | None = None
    error_code: str | None = None
    partial_urls: tuple[str, ...] = ()
    details: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def remote_id(self) -> str | None:
        """Alias for ``external_id`` used by API and MCP adapters."""
        return self.external_id


@dataclass(frozen=True)
class ReconcileResult:
    """Outcome of checking whether an ``unknown`` target actually landed on the platform.

    Per docs/03 §5.4: only ``published`` confirms delivery; ``not_found`` and ``still_unknown``
    never auto-fail or auto-retry — a person must verify and resolve.
    """

    state: ReconcileState
    post_url: str | None = None
    external_id: str | None = None
    published_at: datetime | None = None
    error: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def remote_id(self) -> str | None:
        return self.external_id


@dataclass(frozen=True)
class DiscoveredTool:
    """A tool exposed by an external MCP server's ``tools/list`` response."""

    name: str
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DiscoveredAccount:
    """A remote platform account discovered via an API or MCP channel (docs/04 §2)."""

    platform: str
    remote_account_id: str
    handle: str | None = None
    display_name: str | None = None
    avatar_url: str | None = None
    profile_url: str | None = None
    status: AccountHealthStatus = "active"
    capabilities: tuple[str, ...] = ()
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ChannelHealth:
    status: HealthStatus
    error: str | None = None
    account_status: AccountHealthStatus | None = None
    rate_limited: bool = False
    retry_after_s: float | None = None
    account: DiscoveredAccount | None = None
    raw: dict[str, Any] = field(default_factory=dict)


HealthResult = ChannelHealth


@dataclass(frozen=True)
class AccountSnapshotData:
    """One account-level metric reading (docs/04 §5). Missing metrics stay ``None``, never 0."""

    followers: int | None = None
    following: int | None = None
    posts_count: int | None = None
    likes_total: int | None = None
    reads_total: int | None = None
    collects_total: int | None = None
    captured_at: datetime | None = None
    source: MetricSource = "api"
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PostMetricData:
    """One post-level metric reading (docs/06 §2, §8). Missing metrics stay ``None``, never 0."""

    views: int | None = None
    likes: int | None = None
    comments: int | None = None
    shares: int | None = None
    saves: int | None = None
    captured_at: datetime | None = None
    source: MetricSource = "api"
    raw: dict[str, Any] = field(default_factory=dict)


AccountMetrics = AccountSnapshotData
PostMetrics = PostMetricData


@dataclass(frozen=True)
class AccountCollectRequest:
    """Plain snapshot identifying an account to collect metrics for (no ORM dependency)."""

    platform: str
    remote_account_id: str | None = None
    account_handle: str | None = None
    channel_config: dict[str, Any] = field(default_factory=dict)
    channel_secrets: dict[str, Any] = field(default_factory=dict, repr=False)
    credentials: dict[str, Any] = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class PostCollectRequest:
    """Plain snapshot identifying a published post to collect metrics for (no ORM dependency)."""

    platform: str
    remote_id: str
    post_url: str | None = None
    remote_account_id: str | None = None
    account_handle: str | None = None
    channel_config: dict[str, Any] = field(default_factory=dict)
    channel_secrets: dict[str, Any] = field(default_factory=dict, repr=False)
    credentials: dict[str, Any] = field(default_factory=dict, repr=False)


class SubmitOutcomeUnknown(Exception):
    """A submit timed out or broke off: the platform may or may not have published (target → unknown,
    never retried automatically)."""


class Publisher(Protocol):
    kind: str
    # How long fill() and submit() may take before the flow gives up (submit: outcome unknown).
    timeout_s: float

    async def health(self) -> ChannelHealth: ...

    async def fill(self, target: TargetSnapshot) -> FillResult: ...

    async def submit(self, target: TargetSnapshot, handle: str | None) -> SubmitResult: ...

    async def reconcile(
        self, target: TargetSnapshot, *, started_at: datetime | None = None
    ) -> ReconcileResult: ...

    async def cancel(self, handle: str) -> None: ...


class Collector(Protocol):
    kind: str
    timeout_s: float

    async def collect_account(
        self, request: AccountCollectRequest | None = None
    ) -> AccountSnapshotData | None: ...

    async def collect_post(self, request: PostCollectRequest | str) -> PostMetricData | None: ...


PUBLISHERS: dict[str, Publisher] = {}


def register(publisher: Publisher) -> Publisher:
    PUBLISHERS[publisher.kind] = publisher
    return publisher


def get_publisher(kind: str) -> Publisher | None:
    return PUBLISHERS.get(kind)
