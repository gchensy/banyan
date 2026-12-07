"""Publishing jobs: prefill, submit, reconcile, scheduled time, withdraw (docs/02 §6, docs/05 §4–§6).

Each handler reads what it needs in one short transaction (``services/publishing.py`` through
``asyncio.to_thread``), awaits the channel adapter with ZERO database session open, and records the
result in another short transaction. A target's ``attempts`` is in every job's payload: a job for
an older attempt finds nothing to do.
"""

import asyncio
import contextlib
import uuid

from sqlalchemy import select, update

from .. import jobs
from ..actors import Actor
from ..channels import (
    McpClientError,
    McpSafetyError,
    McpToolNotMappedError,
    McpTransportDisabledError,
    McpUrlError,
    Publisher,
    ReconcileResult,
    SubmitOutcomeUnknown,
    TargetSnapshot,
    XValidationError,
    get_publisher,
)
from ..clock import utcnow
from ..crypto import Cipher
from ..db import queue
from ..db.base import Database
from ..db.queue import ClaimedJob
from ..errors import not_found
from ..ids import new_id
from ..models import Job, PublishTarget
from ..services import extension, publishing
from . import channels as channel_flows
from .runtime import cipher_optional, data_dir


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
        channel_secrets=ticket.channel_secrets,
        credentials=ticket.credentials,
        media_paths=ticket.media_paths,
        data_dir=ticket.data_dir,
        started_at=ticket.started_at,
        external_id=ticket.external_id,
    )


def _resolve_publisher(ticket: publishing.Ticket) -> tuple[Publisher | None, bool]:
    """Return ``(publisher, owned)``. Checks static registry first (manual, extension, test fakes),
    then instantiates per-channel ``XApiChannel`` or ``McpClientChannel`` from decrypted ticket state."""
    registered = get_publisher(ticket.channel_kind)
    if registered is not None:
        return registered, False
    if ticket.channel_kind == "api":
        adapter = channel_flows.build_x_api_channel(
            credentials=ticket.credentials or ticket.channel_secrets,
            channel_config=ticket.channel_config,
        )
        return adapter, True
    if ticket.channel_kind == "mcp":
        mcp_adapter = channel_flows.build_mcp_client_channel(
            channel_id=str(ticket.channel_id),
            config_public=ticket.channel_config,
            config_secrets=ticket.channel_secrets,
        )
        return mcp_adapter, True
    return None, False


async def _close_if_owned(publisher: Publisher, owned: bool) -> None:
    if owned:
        aclose = getattr(publisher, "aclose", None)
        if callable(aclose):
            await aclose()


def _dispatch_dead(db: Database, job: ClaimedJob) -> None:
    target_id, attempts = _ids(job)
    publishing.note_dispatch_error(db, target_id, attempts, "gave up after several tries", final=True)


@jobs.job_type("publish.dispatch", max_attempts=3, on_dead=_dispatch_dead)
async def dispatch(db: Database, job: ClaimedJob) -> None:
    """Check, freeze the payload, and have the channel prefill. Prefilling sends nothing, so a
    transient fill error is retried; deterministic policy/validation errors fail immediately."""
    target_id, attempts = _ids(job)
    ticket = await asyncio.to_thread(
        publishing.start_dispatch, db, target_id, attempts, data_dir(), cipher=cipher_optional()
    )
    if ticket is None:
        return
    try:
        publisher, owned = _resolve_publisher(ticket)
    except ValueError as error:
        await asyncio.to_thread(
            publishing.fail_dispatch,
            db,
            target_id,
            attempts,
            publishing.Problem("INVALID_CHANNEL_CONFIG", str(error)),
        )
        return
    if publisher is None:
        problem = publishing.Problem(
            "CHANNEL_UNAVAILABLE",
            f"The {ticket.channel_kind} channel is not available in this version",
            {"kind": ticket.channel_kind},
        )
        await asyncio.to_thread(publishing.fail_dispatch, db, target_id, attempts, problem)
        return
    try:
        try:
            result = await asyncio.wait_for(publisher.fill(_snapshot(ticket)), publisher.timeout_s)
        except (
            McpSafetyError,
            McpToolNotMappedError,
            McpTransportDisabledError,
            McpUrlError,
        ) as error:
            await asyncio.to_thread(
                publishing.fail_dispatch,
                db,
                target_id,
                attempts,
                publishing.Problem(error.code, error.message),
            )
            return
        except (XValidationError, ValueError) as error:
            await asyncio.to_thread(
                publishing.fail_dispatch,
                db,
                target_id,
                attempts,
                publishing.Problem("VALIDATION_FAILED", str(error)),
            )
            return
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
    finally:
        await _close_if_owned(publisher, owned)


def _claim_dispatch_job(
    db: Database, target_id: uuid.UUID, attempts: int, worker_id: str
) -> ClaimedJob | None:
    """Atomically claim a queued, due ``publish.dispatch`` job for one target (portable SQL)."""
    key = f"publish.dispatch:{target_id}:{attempts}"
    now = utcnow()
    with db.read_session() as read:
        candidate = read.scalar(
            select(Job.id).where(Job.idempotency_key == key, Job.state == "queued", Job.run_after <= now)
        )
        if candidate is None:
            return None
    with db.session() as session:
        result = session.execute(
            update(Job)
            .where(Job.id == candidate, Job.state == "queued", Job.run_after <= now)
            .values(
                state="running",
                worker_id=worker_id,
                started_at=now,
                heartbeat_at=now,
                attempts=Job.attempts + 1,
            )
        )
        if not getattr(result, "rowcount", 0):
            session.rollback()
            return None
        row = session.execute(
            select(Job.id, Job.type, Job.payload, Job.attempts, Job.max_attempts).where(Job.id == candidate)
        ).one()
        session.commit()
        return ClaimedJob(row.id, row.type, row.payload, row.attempts, row.max_attempts)


async def dispatch_target_now(db: Database, target_id: uuid.UUID, attempts: int) -> bool:
    """Run immediate prefill for a newly queued due target without holding a DB session during I/O.

    Safe to call even when an in-process worker is running: only one caller wins the atomic claim.
    Never calls ``submit()`` — targets stop at ``ready`` / ``awaiting_manual`` / ``filling``.
    """
    worker_id = f"mcp-prefill-{new_id()}"
    claimed = await asyncio.to_thread(_claim_dispatch_job, db, target_id, attempts, worker_id)
    if claimed is None:
        return False
    try:
        await dispatch(db, claimed)
    except Exception as error:  # noqa: BLE001
        state = await asyncio.to_thread(queue.fail, db, claimed.id, worker_id, _describe(error))
        if state == "dead":
            await asyncio.to_thread(_dispatch_dead, db, claimed)
        return True
    await asyncio.to_thread(queue.complete, db, claimed.id, worker_id)
    return True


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
    ticket = await asyncio.to_thread(
        publishing.start_submit, db, target_id, attempts, data_dir=data_dir(), cipher=cipher_optional()
    )
    if ticket is None:
        return
    try:
        publisher, owned = _resolve_publisher(ticket)
    except ValueError as error:
        await asyncio.to_thread(
            publishing.finish_submit,
            db,
            target_id,
            attempts,
            state="failed",
            error=str(error),
            error_code="INVALID_CHANNEL_CONFIG",
        )
        return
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
    finally:
        await _close_if_owned(publisher, owned)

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
        error_code=result.error_code,
        error_params=result.details or None,
    )


async def _run_reconcile_adapter(ticket: publishing.Ticket) -> ReconcileResult:
    try:
        publisher, owned = _resolve_publisher(ticket)
    except ValueError as error:
        return ReconcileResult(state="still_unknown", error=str(error))
    if publisher is None:
        return ReconcileResult(
            state="still_unknown",
            error=f"The {ticket.channel_kind} channel is not available in this version",
        )
    try:
        reconcile_fn = getattr(publisher, "reconcile", None)
        if not callable(reconcile_fn):
            return ReconcileResult(
                state="still_unknown",
                error=f"The {ticket.channel_kind} channel does not support reconciliation",
            )
        try:
            res: ReconcileResult = await asyncio.wait_for(
                reconcile_fn(_snapshot(ticket), started_at=ticket.started_at),
                publisher.timeout_s,
            )
            return res
        except (McpClientError, Exception) as error:  # noqa: BLE001
            return ReconcileResult(state="still_unknown", error=_describe(error))
    finally:
        await _close_if_owned(publisher, owned)


@jobs.job_type("publish.reconcile", max_attempts=1)
async def reconcile(db: Database, job: ClaimedJob) -> None:
    """Bounded background reconciliation for an ``unknown`` target (docs/03 §5.4, docs/05 §5.4).

    Never auto-retries ``submit()`` and never auto-fails: only a verified ``published`` match
    transitions the target to ``success``; otherwise stays ``unknown`` for human ``resolve``.
    """
    target_id, attempts = _ids(job)
    round_num = int(job.payload.get("round", 1))
    ticket = await asyncio.to_thread(
        publishing.start_reconcile, db, target_id, attempts, data_dir=data_dir(), cipher=cipher_optional()
    )
    if ticket is None:
        return
    result = await _run_reconcile_adapter(ticket)
    await asyncio.to_thread(
        publishing.finish_reconcile,
        db,
        target_id,
        attempts,
        reconcile_state=result.state,
        post_url=result.post_url,
        external_id=result.external_id,
        published_at=result.published_at,
        error=result.error,
        round_num=round_num,
        schedule_next=True,
    )


async def reconcile_now(
    db: Database,
    actor: Actor,
    cipher: Cipher,
    target_id: uuid.UUID,
    *,
    ip: str | None = None,
) -> PublishTarget:
    """Trigger immediate reconciliation on an ``unknown`` target with ZERO DB session held during I/O."""
    ticket = await asyncio.to_thread(
        publishing.prepare_reconcile_now,
        db,
        actor,
        target_id,
        data_dir=data_dir(),
        cipher=cipher,
    )
    result = await _run_reconcile_adapter(ticket)
    updated = await asyncio.to_thread(
        publishing.finish_reconcile,
        db,
        ticket.target_id,
        ticket.attempts,
        reconcile_state=result.state,
        post_url=result.post_url,
        external_id=result.external_id,
        published_at=result.published_at,
        error=result.error,
        round_num=None,
        schedule_next=False,
        audit_actor=actor,
        audit_ip=ip,
    )
    if updated is None:
        raise not_found("Publish target")
    return updated


@jobs.job_type("schedule.fire", max_attempts=1)
async def fire(db: Database, job: ClaimedJob) -> None:
    target_id, attempts = _ids(job)
    await asyncio.to_thread(publishing.fire_schedule, db, target_id, attempts)


@jobs.job_type("publish.cancel", max_attempts=3)
async def cancel(db: Database, job: ClaimedJob) -> None:
    """Withdraw a prefill from the channel (a draft left in a platform's composer, an extension task)."""
    publisher = get_publisher(str(job.payload["channel_kind"]))
    if publisher is not None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(publisher.cancel(str(job.payload["handle"])), publisher.timeout_s)


@jobs.tick
def sweep_extension(db: Database) -> None:
    """Once a minute: offline extensions go down, tasks nobody claimed in time fail (docs/05 §9)."""
    extension.sweep(db)
