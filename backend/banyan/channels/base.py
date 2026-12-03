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
SubmitState = Literal["success", "submitting", "failed"]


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


@dataclass(frozen=True)
class FillResult:
    """``awaiting_manual``: a person publishes on the platform (manual channel, extension).
    ``ready``: filled and waiting for a confirmation. ``filling``: asynchronous, poll later."""

    state: FillState
    handle: str | None = None
    filled_url: str | None = None


@dataclass(frozen=True)
class SubmitResult:
    """``failed`` only when the channel is sure nothing went out; otherwise raise
    ``SubmitOutcomeUnknown``."""

    state: SubmitState
    post_url: str | None = None
    external_id: str | None = None
    published_at: datetime | None = None
    error: str | None = None


@dataclass(frozen=True)
class ChannelHealth:
    status: Literal["ok", "degraded", "down", "unknown"]
    error: str | None = None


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

    async def cancel(self, handle: str) -> None: ...


PUBLISHERS: dict[str, Publisher] = {}


def register(publisher: Publisher) -> Publisher:
    PUBLISHERS[publisher.kind] = publisher
    return publisher


def get_publisher(kind: str) -> Publisher | None:
    return PUBLISHERS.get(kind)
