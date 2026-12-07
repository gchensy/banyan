"""Worker job handler and Monday auto-schedule tick for weekly reports (docs/02 §6, docs/06 §6)."""

import asyncio
import uuid
from datetime import date

from .. import jobs
from ..db.base import Database
from ..db.queue import ClaimedJob
from ..services import reports as reports_service
from . import runtime


@jobs.job_type("report.generate", max_attempts=3)
async def generate_report_job(db: Database, job: ClaimedJob) -> None:
    """Generate a weekly report for one owner via ``asyncio.to_thread``."""
    raw_owner_id = job.payload.get("owner_id")
    if not raw_owner_id:
        raise jobs.JobFailed("report.generate job missing owner_id")
    try:
        owner_id = uuid.UUID(str(raw_owner_id))
    except ValueError as error:
        raise jobs.JobFailed(f"invalid owner_id {raw_owner_id!r}") from error

    raw_period = job.payload.get("period_start")
    period_start: date | None = None
    if raw_period is not None:
        try:
            period_start = date.fromisoformat(str(raw_period))
        except ValueError as error:
            raise jobs.JobFailed(f"invalid period_start {raw_period!r}") from error

    await asyncio.to_thread(
        reports_service.generate_report_for_owner,
        db,
        owner_id,
        period_start=period_start,
        timezone=runtime.timezone(),
    )


@jobs.tick
def schedule_weekly_reports(db: Database) -> None:
    """Monday tick: enqueue ``report.generate`` for active users missing last week's report.

    Runs a read-only pre-check in ``read_session()`` first (and skips DB entirely on Tue-Sun)
    so idle SQLite instances take ZERO write locks.
    """
    due = reports_service.weekly_report_due_items(db, timezone=runtime.timezone())
    if not due:
        return
    with db.session() as session:
        for owner_id, period_start, key in due:
            jobs.enqueue(
                session,
                "report.generate",
                {
                    "owner_id": str(owner_id),
                    "period_start": period_start.isoformat(),
                },
                idempotency_key=key,
            )
        session.commit()
