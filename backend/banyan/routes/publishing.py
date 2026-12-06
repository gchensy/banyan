"""Publish jobs and targets (docs/09 §2). The gate itself lives in services/publishing.py."""

import uuid
from collections import Counter
from typing import Annotated

from fastapi import APIRouter, Body, Header, Query, Request, Response, status

from ..crypto import Cipher
from ..deps import DatabaseDep, KeysDep, Publisher, Reader, ReadSession, Writer, WriteSession, client_ip
from ..errors import ApiError
from ..flows import publishing as publishing_flows
from ..models import PublishJob, PublishTarget
from ..platforms.registry import get_platform
from ..schemas.common import Page
from ..schemas.publishing import (
    AccountRef,
    BatchConfirmIn,
    BatchConfirmOut,
    ChannelRef,
    ConfirmIn,
    JobOut,
    JobStatus,
    JobSummary,
    LogEntry,
    ManualDoneIn,
    PublishJobIn,
    ResolveIn,
    ScheduleIn,
    TargetOut,
    TargetScheduleIn,
)
from ..services import publishing
from ..services.publishing import TargetSpec

jobs_router = APIRouter(prefix="/publish-jobs", tags=["publishing"])
targets_router = APIRouter(prefix="/publish-targets", tags=["publishing"])


def target_out(target: PublishTarget) -> TargetOut:
    platform = target.variant.platform_code
    capability = get_platform(platform)
    channel = target.channel
    return TargetOut(
        id=target.id,
        job_id=target.job_id,
        platform_code=platform,
        risk_level=capability.risk_level if capability else "high",
        variant_id=target.variant_id,
        variant_version=target.variant_version,
        account=AccountRef.model_validate(target.account),
        channel=(
            ChannelRef(
                id=channel.id, kind=channel.kind, name=channel.name, health_status=channel.health_status
            )
            if channel
            else None
        ),
        state=target.state,  # type: ignore[arg-type]
        payload=target.payload,
        payload_sha256=target.payload_sha256,
        handle=target.handle,
        filled_url=target.filled_url,
        post_url=target.post_url,
        external_id=target.external_id,
        scheduled_at=target.scheduled_at,
        auto_submit=target.auto_submit,
        confirmed_by=target.confirmed_by,
        confirmed_at=target.confirmed_at,
        confirmed_via=target.confirmed_via,
        published_at=target.published_at,
        error=target.error,
        error_code=target.error_code,
        error_params=target.error_params,
        attempts=target.attempts,
        logs=[LogEntry.model_validate(entry) for entry in target.logs],
        created_at=target.created_at,
        updated_at=target.updated_at,
    )


def job_out(job: PublishJob) -> JobOut:
    return JobOut(
        id=job.id,
        content_id=job.content_id,
        content_title=job.content.title,
        status=job.status,  # type: ignore[arg-type]
        scheduled_at=job.scheduled_at,
        created_at=job.created_at,
        completed_at=job.completed_at,
        targets=[target_out(t) for t in job.targets],
    )


def _summary(job: PublishJob) -> JobSummary:
    return JobSummary(
        id=job.id,
        content_id=job.content_id,
        content_title=job.content.title,
        status=job.status,  # type: ignore[arg-type]
        scheduled_at=job.scheduled_at,
        created_at=job.created_at,
        completed_at=job.completed_at,
        states=dict(Counter(t.state for t in job.targets)),
    )


def _stale() -> ApiError:
    return ApiError(
        409,
        "STALE_PAYLOAD",
        "The content changed after it was prefilled; it will be prefilled again and needs a new confirmation",
    )


# --- jobs ----------------------------------------------------------------------------------------


@jobs_router.post("", response_model=JobOut, status_code=status.HTTP_201_CREATED)
def create_job(
    body: PublishJobIn,
    actor: Writer,
    request: Request,
    response: Response,
    session: WriteSession,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> JobOut:
    """Targets start ``pending`` and the worker prefills them. The same ``Idempotency-Key`` again
    returns the existing job with 200; with a different body, 409."""
    created = publishing.create_job(
        session,
        actor,
        content_id=body.content_id,
        targets=[
            TargetSpec(t.platform, t.account_id, t.channel_id, t.auto_submit, t.scheduled_at)
            for t in body.targets
        ],
        scheduled_at=body.scheduled_at,
        idempotency_key=idempotency_key,
        ip=client_ip(request),
    )
    session.commit()
    if not created.created:
        response.status_code = status.HTTP_200_OK
    return job_out(created.job)


@jobs_router.get("", response_model=Page[JobSummary])
def list_jobs(
    actor: Reader,
    session: ReadSession,
    status_: JobStatus | None = Query(default=None, alias="status"),
    content_id: uuid.UUID | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> Page[JobSummary]:
    flt = publishing.JobFilter(status=status_, content_id=content_id, limit=limit, offset=offset)
    rows, total = publishing.list_jobs(session, actor, flt)
    return Page[JobSummary](items=[_summary(j) for j in rows], total=total)


@jobs_router.get("/{job_id}", response_model=JobOut)
def get_job(job_id: uuid.UUID, actor: Reader, session: ReadSession) -> JobOut:
    return job_out(publishing.get_job(session, actor, job_id))


@jobs_router.patch("/{job_id}", response_model=JobOut)
def reschedule_job(
    job_id: uuid.UUID, body: ScheduleIn, actor: Writer, request: Request, session: WriteSession
) -> JobOut:
    """Move the time of every target that has not started prefilling (calendar drag and drop)."""
    job = publishing.reschedule_job(session, actor, job_id, body.scheduled_at, ip=client_ip(request))
    session.commit()
    return job_out(job)


@jobs_router.post("/{job_id}/cancel", response_model=JobOut)
def cancel_job(job_id: uuid.UUID, actor: Writer, request: Request, session: WriteSession) -> JobOut:
    job = publishing.cancel_job(session, actor, job_id, ip=client_ip(request))
    session.commit()
    return job_out(job)


@jobs_router.post("/{job_id}/confirm", response_model=BatchConfirmOut)
def confirm_job(
    job_id: uuid.UUID, body: BatchConfirmIn, actor: Publisher, request: Request, session: WriteSession
) -> BatchConfirmOut:
    """Confirm several ``ready`` targets at once (low and medium risk only)."""
    results = publishing.confirm_job(
        session, actor, job_id, body.target_ids, confirmed=body.confirmed, ip=client_ip(request)
    )
    session.commit()
    job = publishing.get_job(session, actor, job_id)
    return BatchConfirmOut(job=job_out(job), stale_target_ids=[r.target.id for r in results if r.stale])


# --- targets -------------------------------------------------------------------------------------


@targets_router.get("/{target_id}", response_model=TargetOut)
def get_target(target_id: uuid.UUID, actor: Reader, session: ReadSession) -> TargetOut:
    return target_out(publishing.get_target(session, actor, target_id))


@targets_router.patch("/{target_id}", response_model=TargetOut)
def reschedule_target(
    target_id: uuid.UUID, body: TargetScheduleIn, actor: Writer, request: Request, session: WriteSession
) -> TargetOut:
    fields = body.model_dump(exclude_unset=True)
    target = publishing.reschedule_target(
        session,
        actor,
        target_id,
        fields.get("scheduled_at"),
        has_scheduled_at="scheduled_at" in fields,
        auto_submit=fields.get("auto_submit"),
        has_auto_submit="auto_submit" in fields,
        ip=client_ip(request),
    )
    session.commit()
    return target_out(target)


@targets_router.post("/{target_id}/confirm", response_model=TargetOut)
def confirm_target(
    target_id: uuid.UUID,
    actor: Publisher,
    request: Request,
    session: WriteSession,
    body: Annotated[ConfirmIn | None, Body()] = None,
) -> TargetOut:
    """Submit a ``ready`` target. People always may; tokens only as docs/08 §4 allows."""
    result = publishing.confirm_target(
        session, actor, target_id, confirmed=body.confirmed if body else False, ip=client_ip(request)
    )
    session.commit()
    if result.stale:
        raise _stale()
    return target_out(result.target)


@targets_router.post("/{target_id}/cancel", response_model=TargetOut)
def cancel_target(target_id: uuid.UUID, actor: Writer, request: Request, session: WriteSession) -> TargetOut:
    target = publishing.cancel_target(session, actor, target_id, ip=client_ip(request))
    session.commit()
    return target_out(target)


@targets_router.post("/{target_id}/retry", response_model=TargetOut)
def retry_target(target_id: uuid.UUID, actor: Writer, request: Request, session: WriteSession) -> TargetOut:
    """Prefill a ``failed`` target again (at most three times); it needs confirming again after."""
    target = publishing.retry_target(session, actor, target_id, ip=client_ip(request))
    session.commit()
    return target_out(target)


@targets_router.post("/{target_id}/manual-done", response_model=TargetOut)
def manual_done(
    target_id: uuid.UUID, body: ManualDoneIn, actor: Writer, request: Request, session: WriteSession
) -> TargetOut:
    """ "I published it": paste the link. People only (403 HUMAN_ONLY for tokens)."""
    target = publishing.manual_done(
        session,
        actor,
        target_id,
        post_url=body.post_url,
        published_at=body.published_at,
        ip=client_ip(request),
    )
    session.commit()
    return target_out(target)


@targets_router.post("/{target_id}/reconcile", response_model=TargetOut)
async def reconcile_target(
    target_id: uuid.UUID,
    actor: Writer,
    request: Request,
    db: DatabaseDep,
    keys: KeysDep,
) -> TargetOut:
    """Trigger immediate reconciliation on an ``unknown`` target (zero DB session held during I/O)."""
    target = await publishing_flows.reconcile_now(
        db, actor, Cipher.from_keys(keys), target_id, ip=client_ip(request)
    )
    return target_out(target)


@targets_router.post("/{target_id}/resolve", response_model=TargetOut)
def resolve_target(
    target_id: uuid.UUID, body: ResolveIn, actor: Writer, request: Request, session: WriteSession
) -> TargetOut:
    """Say what happened to an ``unknown`` target after checking the platform. People only."""
    target = publishing.resolve_target(
        session,
        actor,
        target_id,
        outcome=body.outcome,
        post_url=body.post_url,
        published_at=body.published_at,
        ip=client_ip(request),
    )
    session.commit()
    return target_out(target)
