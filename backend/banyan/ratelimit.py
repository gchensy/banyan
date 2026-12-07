"""Per-token rate limiter for MCP and agent calls (docs/08 §8).

Enforces three independent limits per API token:
- ``total``: at most ``BANYAN_MCP_RATE_LIMIT_PER_MIN`` (default 60) calls per sliding 60s window
- ``write``: at most ``BANYAN_MCP_WRITE_LIMIT_PER_MIN`` (default 20) ``write`` / ``publish`` calls
  per sliding 60s window
- ``confirm_daily``: at most ``BANYAN_MCP_CONFIRM_DAILY_LIMIT`` (default 50) ``confirm_publish`` /
  ``publish.confirm`` calls per UTC day, backed by a read-only database query so process restarts
  cannot reset the daily publish confirmation cap.
"""

import math
import threading
import time
import uuid
from collections import defaultdict, deque
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .actors import Actor
from .clock import utcnow
from .config import Settings
from .db.base import Database
from .errors import ApiError
from .models import AgentRun, AuditLog

DEFAULT_RATE_LIMIT_PER_MIN = 60
DEFAULT_WRITE_LIMIT_PER_MIN = 20
DEFAULT_CONFIRM_DAILY_LIMIT = 50
DEFAULT_WINDOW_SECONDS = 60.0

CONFIRM_TOOL_NAME = "confirm_publish"
CONFIRM_AUDIT_ACTION = "publish.confirm"
WRITE_SCOPES = frozenset({"write", "publish"})


def _aware(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


def utc_day_bounds(now: datetime | None = None) -> tuple[datetime, datetime]:
    """Return ``[start_of_utc_day, start_of_next_utc_day)`` for ``now``."""
    current = _aware(now) if now is not None else utcnow()
    day_start = datetime(current.year, current.month, current.day, 0, 0, 0, tzinfo=UTC)
    return day_start, day_start + timedelta(days=1)


def count_daily_confirms(
    session: Session,
    token_id: uuid.UUID,
    *,
    now: datetime | None = None,
) -> int:
    """Count successful ``confirm_publish`` / ``publish.confirm`` actions by ``token_id`` today (UTC).

    Uses ``max(agent_runs, audit_logs)`` so:
    - An MCP ``confirm_publish`` that writes both ``agent_runs`` and ``audit_logs`` counts once.
    - Direct REST ``POST /publish-targets/{id}/confirm`` calls (which write ``audit_logs`` with
      ``actor_type='agent'`` and ``actor_id=token_id``) cannot bypass the daily cap.
    - Process restarts never reset the daily publish confirmation count.
    """
    day_start, day_end = utc_day_bounds(now)
    run_count = int(
        session.scalar(
            select(func.count())
            .select_from(AgentRun)
            .where(
                AgentRun.token_id == token_id,
                AgentRun.tool == CONFIRM_TOOL_NAME,
                AgentRun.status == "ok",
                AgentRun.created_at >= day_start,
                AgentRun.created_at < day_end,
            )
        )
        or 0
    )
    audit_count = int(
        session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(
                AuditLog.actor_type == "agent",
                AuditLog.actor_id == token_id,
                AuditLog.action == CONFIRM_AUDIT_ACTION,
                AuditLog.created_at >= day_start,
                AuditLog.created_at < day_end,
            )
        )
        or 0
    )
    return max(run_count, audit_count)


class TokenRateLimiter:
    """Thread-safe per-token sliding-window limiter with DB-backed daily ``confirm_publish`` cap."""

    def __init__(
        self,
        *,
        rate_limit_per_min: int = DEFAULT_RATE_LIMIT_PER_MIN,
        write_limit_per_min: int = DEFAULT_WRITE_LIMIT_PER_MIN,
        confirm_daily_limit: int = DEFAULT_CONFIRM_DAILY_LIMIT,
        window_s: float = DEFAULT_WINDOW_SECONDS,
        monotonic: Callable[[], float] = time.monotonic,
        now_utc: Callable[[], datetime] = utcnow,
    ) -> None:
        if rate_limit_per_min < 1 or write_limit_per_min < 1 or confirm_daily_limit < 1:
            raise ValueError("Rate limits must be positive integers")
        if window_s <= 0:
            raise ValueError("window_s must be positive")
        self.rate_limit_per_min = rate_limit_per_min
        self.write_limit_per_min = write_limit_per_min
        self.confirm_daily_limit = confirm_daily_limit
        self.window_s = window_s
        self._monotonic = monotonic
        self._now_utc = now_utc
        self._total: dict[uuid.UUID, deque[float]] = defaultdict(deque)
        self._write: dict[uuid.UUID, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        monotonic: Callable[[], float] = time.monotonic,
        now_utc: Callable[[], datetime] = utcnow,
    ) -> "TokenRateLimiter":
        return cls(
            rate_limit_per_min=settings.mcp_rate_limit_per_min,
            write_limit_per_min=settings.mcp_write_limit_per_min,
            confirm_daily_limit=settings.mcp_confirm_daily_limit,
            monotonic=monotonic,
            now_utc=now_utc,
        )

    def _trim(self, buckets: dict[uuid.UUID, deque[float]], token_id: uuid.UUID, now: float) -> deque[float]:
        hits = buckets.get(token_id)
        if hits is None:
            return deque()
        cutoff = now - self.window_s
        while hits and hits[0] <= cutoff:
            hits.popleft()
        if not hits:
            del buckets[token_id]
            return deque()
        return hits

    def _check_minute_buckets_locked(self, token_id: uuid.UUID, *, is_write: bool, now: float) -> None:
        total_hits = self._trim(self._total, token_id, now)
        if len(total_hits) >= self.rate_limit_per_min:
            retry_after = max(1, math.ceil(total_hits[0] + self.window_s - now))
            raise ApiError(
                429,
                "RATE_LIMITED",
                f"Token exceeded {self.rate_limit_per_min} calls per minute; retry after {retry_after}s",
                {
                    "bucket": "total",
                    "limit": self.rate_limit_per_min,
                    "retry_after_s": retry_after,
                },
            )
        if is_write:
            write_hits = self._trim(self._write, token_id, now)
            if len(write_hits) >= self.write_limit_per_min:
                retry_after = max(1, math.ceil(write_hits[0] + self.window_s - now))
                raise ApiError(
                    429,
                    "RATE_LIMITED",
                    (
                        f"Token exceeded {self.write_limit_per_min} write calls per minute; "
                        f"retry after {retry_after}s"
                    ),
                    {
                        "bucket": "write",
                        "limit": self.write_limit_per_min,
                        "retry_after_s": retry_after,
                    },
                )

    def _check_confirm_daily(
        self,
        token_id: uuid.UUID,
        *,
        confirm_count: int = 1,
        db: Database | None,
        session: Session | None,
    ) -> None:
        if confirm_count < 1:
            raise ValueError("confirm_count must be a positive integer")
        if db is None and session is None:
            raise ValueError("confirm_daily rate limit check requires db or session")
        current = _aware(self._now_utc())
        if session is not None:
            used = count_daily_confirms(session, token_id, now=current)
        else:
            assert db is not None
            with db.read_session() as read:
                used = count_daily_confirms(read, token_id, now=current)
        if used + confirm_count > self.confirm_daily_limit:
            _, day_end = utc_day_bounds(current)
            retry_after = max(1, math.ceil((day_end - current).total_seconds()))
            raise ApiError(
                429,
                "RATE_LIMITED",
                (
                    f"Token exceeded {self.confirm_daily_limit} publish confirmations per UTC day; "
                    f"retry after {retry_after}s"
                ),
                {
                    "bucket": "confirm_daily",
                    "limit": self.confirm_daily_limit,
                    "used": used,
                    "requested": confirm_count,
                    "retry_after_s": retry_after,
                },
            )

    def check(
        self,
        token_id: uuid.UUID,
        *,
        scope: str = "read",
        is_confirm: bool = False,
        confirm_count: int = 1,
        db: Database | None = None,
        session: Session | None = None,
    ) -> None:
        """Check and consume rate-limit capacity for ``token_id``, or raise ``429 RATE_LIMITED``.

        No sliding-window slot is consumed if any applicable bucket rejects the request.
        """
        is_write = scope in WRITE_SCOPES or is_confirm
        if not is_confirm:
            with self._lock:
                now = self._monotonic()
                self._check_minute_buckets_locked(token_id, is_write=is_write, now=now)
                self._total[token_id].append(now)
                if is_write:
                    self._write[token_id].append(now)
            return

        # Fast-reject on in-memory minute buckets before hitting the database.
        with self._lock:
            now = self._monotonic()
            self._check_minute_buckets_locked(token_id, is_write=True, now=now)

        # DB-backed daily cap check runs outside self._lock so I/O never stalls other tokens.
        self._check_confirm_daily(token_id, confirm_count=confirm_count, db=db, session=session)

        # Re-check and record atomically after DB validation passes.
        with self._lock:
            now = self._monotonic()
            self._check_minute_buckets_locked(token_id, is_write=True, now=now)
            self._total[token_id].append(now)
            self._write[token_id].append(now)

    def check_actor(
        self,
        actor: Actor,
        *,
        scope: str = "read",
        is_confirm: bool = False,
        confirm_count: int = 1,
        db: Database | None = None,
        session: Session | None = None,
    ) -> None:
        """Apply token rate limits when ``actor`` is an API token (no-op for human sessions)."""
        if actor.token_id is None:
            return
        self.check(
            actor.token_id,
            scope=scope,
            is_confirm=is_confirm,
            confirm_count=confirm_count,
            db=db,
            session=session,
        )

    def reset(self, token_id: uuid.UUID | None = None) -> None:
        """Clear in-memory sliding-window state for one token, or all tokens when omitted."""
        with self._lock:
            if token_id is None:
                self._total.clear()
                self._write.clear()
            else:
                self._total.pop(token_id, None)
                self._write.pop(token_id, None)
