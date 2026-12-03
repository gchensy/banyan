"""Job types, their handlers and periodic ticks (docs/02 §6).

A handler is ``async``: it may await channels, and reaches the synchronous services through
``asyncio.to_thread``. Ticks are plain functions the worker runs about once a minute and once at
start-up (that is how periodic jobs are enqueued, and how missed periods are caught up).
"""

import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import Session

from .db import queue
from .db.base import Database
from .db.queue import ClaimedJob

Handler = Callable[[Database, ClaimedJob], Awaitable[None]]
DeadHook = Callable[[Database, ClaimedJob], None]
Tick = Callable[[Database], None]


class JobFailed(Exception):
    """Raised by a handler when retrying cannot help; the job ends ``failed`` straight away."""


@dataclass(frozen=True)
class JobType:
    name: str
    handler: Handler
    max_attempts: int = 3
    base_delay: timedelta = timedelta(seconds=30)
    # Called when a job of this type ends ``dead`` (attempts used up, or stale with no retry left).
    on_dead: DeadHook | None = None


log = logging.getLogger("banyan.jobs")
REGISTRY: dict[str, JobType] = {}
TICKS: list[Tick] = []
# Called after a commit that queued jobs, from whatever thread committed. The in-process worker
# registers one so it can sleep long when idle and still start new work at once (docs/02 §6).
WAKERS: set[Callable[[], None]] = set()


def _after_commit(session: Session) -> None:
    if session.info.pop(queue.ENQUEUED, False):
        for wake in list(WAKERS):
            # Best effort: the data is committed whatever happens here, and an idle worker wakes by
            # itself within max_idle. A failure must not surface from session.commit().
            try:
                wake()
            except Exception:  # noqa: BLE001
                log.debug("could not wake the worker", exc_info=True)


def _after_rollback(session: Session) -> None:
    session.info.pop(queue.ENQUEUED, None)


event.listen(Session, "after_commit", _after_commit)
event.listen(Session, "after_soft_rollback", lambda session, _previous: _after_rollback(session))


def job_type(
    name: str,
    *,
    max_attempts: int = 3,
    base_delay: timedelta = timedelta(seconds=30),
    on_dead: DeadHook | None = None,
) -> Callable[[Handler], Handler]:
    def register(fn: Handler) -> Handler:
        if name in REGISTRY:
            raise ValueError(f"job type {name!r} is already registered")
        REGISTRY[name] = JobType(name, fn, max_attempts, base_delay, on_dead)
        return fn

    return register


def tick(fn: Tick) -> Tick:
    TICKS.append(fn)
    return fn


def enqueue(
    session: Session,
    name: str,
    payload: dict[str, Any] | None = None,
    *,
    idempotency_key: str | None = None,
    run_after: datetime | None = None,
) -> uuid.UUID:
    spec = REGISTRY.get(name)
    if spec is None:
        raise LookupError(f"unknown job type {name!r}")
    return queue.enqueue(
        session,
        name,
        payload,
        idempotency_key=idempotency_key,
        run_after=run_after,
        max_attempts=spec.max_attempts,
    )
