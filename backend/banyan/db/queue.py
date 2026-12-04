"""The ``jobs`` table as a queue: enqueue, claim, finish, retry, recover (docs/02 §6).

All functions are synchronous and short; the async worker calls them through ``asyncio.to_thread``.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session

from ..clock import utcnow
from ..ids import new_id
from ..models import Job
from .base import Database
from .ops import upsert

MAX_BACKOFF = timedelta(hours=6)
# Session.info key: this transaction queued work (see jobs._after_commit).
ENQUEUED = "banyan.jobs_enqueued"


@dataclass(frozen=True)
class ClaimedJob:
    id: uuid.UUID
    type: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int


def enqueue(
    session: Session,
    type: str,
    payload: dict[str, Any] | None = None,
    *,
    idempotency_key: str | None = None,
    run_after: datetime | None = None,
    max_attempts: int = 3,
) -> uuid.UUID:
    """Add a job in the caller's transaction. With a key, an existing job with that key wins.

    The session is marked, so that its commit wakes an idle worker in this process (jobs.py).
    """
    session.info[ENQUEUED] = True
    if idempotency_key is None:
        job = Job(
            type=type, payload=payload or {}, run_after=run_after or utcnow(), max_attempts=max_attempts
        )
        session.add(job)
        session.flush()
        return job.id
    row = {
        "id": new_id(),
        "type": type,
        "payload": payload or {},
        "state": "queued",
        "run_after": run_after or utcnow(),
        "attempts": 0,
        "max_attempts": max_attempts,
        "idempotency_key": idempotency_key,
        "created_at": utcnow(),
    }
    upsert(session, Job, row, conflict_cols=["idempotency_key"])
    found = session.scalar(select(Job.id).where(Job.idempotency_key == idempotency_key))
    assert found is not None
    return found


def claim(db: Database, worker_id: str, now: datetime | None = None) -> ClaimedJob | None:
    """Take the oldest due job, or None. Safe to call from many threads and processes at once."""
    now = now or utcnow()
    # Read-only pre-check: an idle worker (or one with only future-scheduled jobs) avoids taking
    # SQLite's BEGIN IMMEDIATE write lock when nothing is due yet (docs/13 §1.1).
    with db.read_engine.connect() as connection:
        has_due = connection.execute(
            select(Job.id).where(Job.state == "queued", Job.run_after <= now).limit(1)
        ).scalar_one_or_none()
    if has_due is None:
        return None
    table = Job.__table__
    with db.engine.connect() as connection:
        with connection.begin():
            job_id = db.module.claim_job(connection, table, worker_id, now)
            if job_id is None:
                return None
            row = connection.execute(
                select(Job.id, Job.type, Job.payload, Job.attempts, Job.max_attempts).where(Job.id == job_id)
            ).one()
    return ClaimedJob(row.id, row.type, row.payload, row.attempts, row.max_attempts)


# Every outcome is recorded only while the job is still ``running`` under the same worker. A job
# recovered as stale (requeued, re-claimed, or declared dead) no longer belongs to the worker that
# started it, and that worker must not overwrite what happened since.
LOST = "lost"


def _owned(job_id: uuid.UUID, worker_id: str) -> Any:
    return (Job.id == job_id) & (Job.state == "running") & (Job.worker_id == worker_id)


def complete(db: Database, job_id: uuid.UUID, worker_id: str) -> bool:
    """Mark the job done. False when this worker no longer owns it."""
    with db.session() as session:
        result = session.execute(
            update(Job)
            .where(_owned(job_id, worker_id))
            .values(state="done", finished_at=utcnow(), last_error=None)
        )
        session.commit()
        return bool(getattr(result, "rowcount", 0))


def backoff(attempts: int, base: timedelta) -> timedelta:
    return min(base * (1 << max(attempts - 1, 0)), MAX_BACKOFF)


def fail(
    db: Database,
    job_id: uuid.UUID,
    worker_id: str,
    error: str,
    *,
    retry: bool = True,
    base_delay: timedelta = timedelta(seconds=30),
) -> str:
    """Record a failed attempt. Returns the new state: ``queued`` (will retry), ``failed``, ``dead``,
    or ``lost`` when this worker no longer owns the job (nothing is changed then)."""
    now = utcnow()
    with db.session() as session:
        job = session.scalars(select(Job).where(_owned(job_id, worker_id))).one_or_none()
        if job is None:
            return LOST
        job.last_error = error[:2000]
        if not retry:
            job.state, job.finished_at = "failed", now
        elif job.attempts >= job.max_attempts:
            job.state, job.finished_at = "dead", now
        else:
            job.state = "queued"
            job.run_after = now + backoff(job.attempts, base_delay)
            job.worker_id = None
        session.commit()
        return job.state


def heartbeat(db: Database, job_id: uuid.UUID, worker_id: str) -> bool:
    """Refresh the job's heartbeat. False when this worker no longer owns it."""
    with db.session() as session:
        result = session.execute(update(Job).where(_owned(job_id, worker_id)).values(heartbeat_at=utcnow()))
        session.commit()
        return bool(getattr(result, "rowcount", 0))


def recover_stale(db: Database, older_than: timedelta, now: datetime | None = None) -> list[ClaimedJob]:
    """Jobs left ``running`` by a stopped process: retry them if allowed, else mark them ``dead``.

    Returns the jobs that went ``dead`` so the caller can react (a stale ``publish.submit`` means
    the post may or may not have gone out — its target becomes ``unknown``, never retried).
    """
    now = now or utcnow()
    cutoff = now - older_than
    stale_filter = (
        Job.state == "running",
        or_(Job.heartbeat_at < cutoff, and_(Job.heartbeat_at.is_(None), Job.started_at < cutoff)),
    )
    with db.read_session() as session:
        # Most minutes nothing is stale; only take the write lock when recovery is actually needed.
        if session.scalar(select(Job.id).where(*stale_filter).limit(1)) is None:
            return []
    dead: list[ClaimedJob] = []
    with db.session() as session:
        stale = session.scalars(select(Job).where(*stale_filter)).all()
        for job in stale:
            job.last_error = "worker stopped while the job was running"
            if job.attempts >= job.max_attempts:
                job.state, job.finished_at = "dead", now
                dead.append(ClaimedJob(job.id, job.type, job.payload, job.attempts, job.max_attempts))
            else:
                job.state, job.run_after, job.worker_id = "queued", now, None
        session.commit()
    return dead


def next_due(db: Database) -> datetime | None:
    """When the earliest queued job becomes due; None when nothing is queued. Lets an idle worker
    sleep until then instead of asking every second."""
    # The read engine: on SQLite it begins DEFERRED and query-only, so this never takes the write lock.
    with db.read_engine.connect() as connection:
        value = connection.execute(select(func.min(Job.run_after)).where(Job.state == "queued")).scalar()
    return value
