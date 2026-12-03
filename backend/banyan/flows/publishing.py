"""Publishing jobs: prefill, submit, scheduled time, withdraw (docs/02 §6, docs/05 §4).

Each handler reads what it needs in one short transaction (``services/publishing.py`` through
``asyncio.to_thread``), awaits the channel with no transaction open, and records the result in
another. A target's ``attempts`` is in every job's payload: a job for an older attempt finds
nothing to do.
"""

import asyncio
import uuid

from .. import jobs
from ..channels import get_publisher
from ..channels.base import SubmitOutcomeUnknown, TargetSnapshot
from ..db.base import Database
from ..db.queue import ClaimedJob
from ..services import extension, publishing
from .runtime import data_dir


def _ids(job: ClaimedJob) -> tuple[uuid.UUID, int]:
    return uuid.UUID(job.payload["target_id"]), int(job.payload["attempts"])


def _describe(error: BaseException) -> str:
    if isinstance(error, TimeoutError):
        return "The channel did not answer in time"
    return f"{type(error).__name__}: {error}"[:500]


def _snapshot(ticket: publishing.Ticket) -> TargetSnapshot:
    return TargetSnapshot(
        target_id=ticket.target_id,
        platform=ticket.platform,
        content_type=ticket.content_type,
        payload=ticket.payload,
        account_handle=ticket.account_handle,
        remote_account_id=ticket.remote_account_id,
        channel_config=ticket.channel_config,
    )


def _dispatch_dead(db: Database, job: ClaimedJob) -> None:
    target_id, attempts = _ids(job)
    publishing.note_dispatch_error(db, target_id, attempts, "gave up after several tries", final=True)


@jobs.job_type("publish.dispatch", max_attempts=3, on_dead=_dispatch_dead)
async def dispatch(db: Database, job: ClaimedJob) -> None:
    """Check, freeze the payload, and have the channel prefill. Prefilling sends nothing, so a failed
    fill is retried (the job's own retries)."""
    target_id, attempts = _ids(job)
    ticket = await asyncio.to_thread(publishing.start_dispatch, db, target_id, attempts, data_dir())
    if ticket is None:
        return
    publisher = get_publisher(ticket.channel_kind)
    if publisher is None:
        problem = publishing.Problem(
            "CHANNEL_UNAVAILABLE",
            f"The {ticket.channel_kind} channel is not available in this version",
            {"kind": ticket.channel_kind},
        )
        await asyncio.to_thread(publishing.fail_dispatch, db, target_id, attempts, problem)
        return
    try:
        result = await asyncio.wait_for(publisher.fill(_snapshot(ticket)), publisher.timeout_s)
    except Exception as error:
        await asyncio.to_thread(
            publishing.note_dispatch_error, db, target_id, attempts, _describe(error), final=False
        )
        raise
    recorded = await asyncio.to_thread(
        publishing.finish_dispatch,
        db,
        target_id,
        attempts,
        state=result.state,
        handle=result.handle,
        filled_url=result.filled_url,
    )
    if not recorded and result.handle:
        # Cancelled or edited while the channel was filling: take the prefill back out.
        await asyncio.wait_for(publisher.cancel(result.handle), publisher.timeout_s)


def _submit_dead(db: Database, job: ClaimedJob) -> None:
    target_id, attempts = _ids(job)
    publishing.submit_unknown(
        db,
        target_id,
        attempts,
        "The worker stopped while submitting; check the platform",
        cause="worker_stopped",
    )


@jobs.job_type("publish.submit", max_attempts=1, on_dead=_submit_dead)
async def submit(db: Database, job: ClaimedJob) -> None:
    """Never retried: once the channel was asked to post, anything but a clear answer is ``unknown``."""
    target_id, attempts = _ids(job)
    ticket = await asyncio.to_thread(publishing.start_submit, db, target_id, attempts)
    if ticket is None:
        return
    publisher = get_publisher(ticket.channel_kind)
    if publisher is None:
        # Nothing was sent, so this one is a plain failure.
        await asyncio.to_thread(
            publishing.finish_submit,
            db,
            target_id,
            attempts,
            state="failed",
            error=f"The {ticket.channel_kind} channel is not available in this version",
            error_code="CHANNEL_UNAVAILABLE",
            error_params={"kind": ticket.channel_kind},
        )
        return
    try:
        result = await asyncio.wait_for(
            publisher.submit(_snapshot(ticket), ticket.handle), publisher.timeout_s
        )
    except (SubmitOutcomeUnknown, Exception) as error:  # noqa: BLE001 - any break-off may have posted
        cause = "timeout" if isinstance(error, TimeoutError) else "broken_off"
        await asyncio.to_thread(
            publishing.submit_unknown, db, target_id, attempts, _describe(error), cause=cause
        )
        return
    await asyncio.to_thread(
        publishing.finish_submit,
        db,
        target_id,
        attempts,
        state=result.state,
        post_url=result.post_url,
        external_id=result.external_id,
        published_at=result.published_at,
        error=result.error,
    )


@jobs.job_type("schedule.fire", max_attempts=1)
async def fire(db: Database, job: ClaimedJob) -> None:
    target_id, attempts = _ids(job)
    await asyncio.to_thread(publishing.fire_schedule, db, target_id, attempts)


@jobs.job_type("publish.cancel", max_attempts=3)
async def cancel(db: Database, job: ClaimedJob) -> None:
    """Withdraw a prefill from the channel (a draft left in a platform's composer, an extension task)."""
    publisher = get_publisher(str(job.payload["channel_kind"]))
    if publisher is not None:
        await asyncio.wait_for(publisher.cancel(str(job.payload["handle"])), publisher.timeout_s)


@jobs.tick
def sweep_extension(db: Database) -> None:
    """Once a minute: offline extensions go down, tasks nobody claimed in time fail (docs/05 §9)."""
    extension.sweep(db)
