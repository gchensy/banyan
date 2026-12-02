"""SQLAlchemy ORM models. Portable types only (docs/03 §2); tables are added with their features."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .clock import utcnow
from .db.base import Base
from .ids import new_id

JOB_STATES = ("queued", "running", "done", "failed", "dead")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class Job(Base):
    """A unit of background work (docs/02 §6).

    ``failed``: the handler said retrying is pointless. ``dead``: attempts ran out, or the job was
    left running by a stopped process and may not be retried (``max_attempts = 1``, e.g. a submit).
    """

    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    type: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    state: Mapped[str] = mapped_column(String(16), default="queued")
    run_after: Mapped[datetime] = mapped_column(default=utcnow)
    attempts: Mapped[int] = mapped_column(default=0)
    max_attempts: Mapped[int] = mapped_column(default=3)
    last_error: Mapped[str | None] = mapped_column(Text)
    heartbeat_at: Mapped[datetime | None]
    # Carries the attempt counter or time bucket, so a retry never collides with a finished job.
    idempotency_key: Mapped[str | None] = mapped_column(String(255), unique=True)
    worker_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]

    __table_args__ = (
        CheckConstraint(_in("state", JOB_STATES), name="state"),
        Index("ix_jobs_state_run_after", "state", "run_after"),
    )
