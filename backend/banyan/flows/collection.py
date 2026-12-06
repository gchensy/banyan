"""Async flows & worker jobs for automated daily account and post metrics collection
(docs/02 §6, docs/04 §5, docs/06 §3).

Every external adapter call (``adapter.collect_account()`` / ``adapter.collect_post()``) runs with
ZERO database session open; short read/write transactions execute via ``asyncio.to_thread``.
"""

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .. import jobs
from ..actors import Actor
from ..channels import (
    AccountCollectRequest,
    Collector,
    McpClientError,
    McpSafetyError,
    McpToolNotMappedError,
    McpTransportDisabledError,
    McpUrlError,
    PostCollectRequest,
    XApiError,
)
from ..clock import utcnow
from ..crypto import Cipher
from ..db.base import Database
from ..db.queue import ClaimedJob
from ..errors import ApiError
from ..models import AccountSnapshot, PostMetricSnapshot
from ..services import accounts as account_service
from ..services import channels as channel_service
from ..services import collection as collection_service
from . import channels as channel_flows
from . import runtime

log = logging.getLogger("banyan.flows.collection")


def _describe_error(error: BaseException) -> str:
    if isinstance(error, TimeoutError):
        return "Collection timed out waiting for the channel"
    return f"{type(error).__name__}: {error}"[:500]


def _resolve_collector(
    *,
    channel_kind: str,
    channel_id: uuid.UUID,
    channel_config: dict[str, Any],
    channel_secrets: dict[str, Any],
    credentials: dict[str, Any],
) -> tuple[Collector, bool]:
    if channel_kind == "api":
        adapter = channel_flows.build_x_api_channel(
            credentials=credentials or channel_secrets,
            channel_config=channel_config,
        )
        return adapter, True
    if channel_kind == "mcp":
        mcp_adapter = channel_flows.build_mcp_client_channel(
            channel_id=str(channel_id),
            config_public=channel_config,
            config_secrets=channel_secrets,
        )
        return mcp_adapter, True
    raise ValueError(f"Unsupported collecting channel kind '{channel_kind}'")


async def _close_if_owned(adapter: Collector, owned: bool) -> None:
    if owned:
        aclose = getattr(adapter, "aclose", None)
        if callable(aclose):
            await aclose()


# --- account collection --------------------------------------------------------------------------


@dataclass(frozen=True)
class AccountCollectOutcome:
    account_id: uuid.UUID
    collected: bool
    snapshot: AccountSnapshot | None = None
    channel_id: uuid.UUID | None = None
    channel_kind: str | None = None
    error: str | None = None
    consecutive_failures: int = 0
    collected_at: datetime = field(default_factory=utcnow)


async def collect_account(
    db: Database,
    account_id: uuid.UUID,
    *,
    actor: Actor | None = None,
    cipher: Cipher | None = None,
    force: bool = False,
    timezone: str | None = None,
    ip: str | None = None,
) -> AccountCollectOutcome | None:
    """Collect one account's metrics asynchronously with ZERO DB session open during I/O."""
    active_cipher = cipher if cipher is not None else runtime.cipher_optional()
    tz = timezone or runtime.timezone()
    try:
        ticket = await asyncio.to_thread(
            collection_service.prepare_account_collect_ticket,
            db,
            account_id,
            actor=actor,
            cipher=active_cipher,
            force=force,
        )
    except (channel_service.ChannelSecretDecryptError, account_service.CredentialDecryptError) as error:
        if actor is not None:
            raise ApiError(500, "ENCRYPTION_KEY_MISMATCH", str(error)) from error
        raise jobs.JobFailed(str(error)) from error

    if ticket is None:
        return None
    if ticket.skipped_reason is not None:
        return AccountCollectOutcome(
            account_id=ticket.account_id,
            collected=False,
            channel_id=ticket.channel_id,
            channel_kind=ticket.channel_kind,
            error=None,
            consecutive_failures=ticket.consecutive_failures,
            collected_at=utcnow(),
        )

    try:
        adapter, owned = _resolve_collector(
            channel_kind=ticket.channel_kind,
            channel_id=ticket.channel_id,
            channel_config=ticket.channel_config,
            channel_secrets=ticket.channel_secrets,
            credentials=ticket.credentials,
        )
    except ValueError as error:
        failures = await asyncio.to_thread(
            collection_service.record_account_collect_failure,
            db,
            ticket.account_id,
            channel_id=ticket.channel_id,
            channel_kind=ticket.channel_kind,
            error=str(error),
            audit_actor=actor,
            audit_ip=ip,
        )
        if actor is None:
            raise jobs.JobFailed(str(error)) from error
        return AccountCollectOutcome(
            account_id=ticket.account_id,
            collected=False,
            channel_id=ticket.channel_id,
            channel_kind=ticket.channel_kind,
            error=str(error),
            consecutive_failures=failures,
            collected_at=utcnow(),
        )

    request = AccountCollectRequest(
        platform=ticket.platform,
        remote_account_id=ticket.remote_account_id,
        account_handle=ticket.handle,
        channel_config=ticket.channel_config,
        channel_secrets=ticket.channel_secrets,
        credentials=ticket.credentials,
    )
    try:
        data = await asyncio.wait_for(adapter.collect_account(request), adapter.timeout_s)
    except (XApiError, McpClientError, TimeoutError, Exception) as error:  # noqa: BLE001
        err_msg = _describe_error(error)
        failures = await asyncio.to_thread(
            collection_service.record_account_collect_failure,
            db,
            ticket.account_id,
            channel_id=ticket.channel_id,
            channel_kind=ticket.channel_kind,
            error=err_msg,
            audit_actor=actor,
            audit_ip=ip,
        )
        if actor is None:
            # Never immediately retry inside the 1h cooldown window (docs/04 §5).
            raise jobs.JobFailed(err_msg) from error
        return AccountCollectOutcome(
            account_id=ticket.account_id,
            collected=False,
            channel_id=ticket.channel_id,
            channel_kind=ticket.channel_kind,
            error=err_msg,
            consecutive_failures=failures,
            collected_at=utcnow(),
        )
    finally:
        await _close_if_owned(adapter, owned)

    if data is None:
        empty_err = "Channel returned no account metrics"
        failures = await asyncio.to_thread(
            collection_service.record_account_collect_failure,
            db,
            ticket.account_id,
            channel_id=ticket.channel_id,
            channel_kind=ticket.channel_kind,
            error=empty_err,
            audit_actor=actor,
            audit_ip=ip,
        )
        if actor is None:
            raise jobs.JobFailed(empty_err)
        return AccountCollectOutcome(
            account_id=ticket.account_id,
            collected=False,
            channel_id=ticket.channel_id,
            channel_kind=ticket.channel_kind,
            error=empty_err,
            consecutive_failures=failures,
            collected_at=utcnow(),
        )

    source = ticket.channel_kind if ticket.channel_kind in ("api", "mcp") else data.source
    values = {
        "followers": data.followers,
        "following": data.following,
        "posts_count": data.posts_count,
        "likes_total": data.likes_total,
        "reads_total": data.reads_total,
        "collects_total": data.collects_total,
    }
    if all(v is None for v in values.values()):
        no_num_err = "Channel returned no numeric metrics"
        failures = await asyncio.to_thread(
            collection_service.record_account_collect_failure,
            db,
            ticket.account_id,
            channel_id=ticket.channel_id,
            channel_kind=ticket.channel_kind,
            error=no_num_err,
            audit_actor=actor,
            audit_ip=ip,
        )
        if actor is None:
            raise jobs.JobFailed(no_num_err)
        return AccountCollectOutcome(
            account_id=ticket.account_id,
            collected=False,
            channel_id=ticket.channel_id,
            channel_kind=ticket.channel_kind,
            error=no_num_err,
            consecutive_failures=failures,
            collected_at=utcnow(),
        )

    snapshot = await asyncio.to_thread(
        collection_service.record_account_collect_success,
        db,
        ticket.account_id,
        channel_id=ticket.channel_id,
        channel_kind=ticket.channel_kind,
        source=source,
        values=values,
        captured_at=data.captured_at,
        raw=data.raw,
        timezone=tz,
        audit_actor=actor,
        audit_ip=ip,
    )
    if snapshot is None:
        return None
    return AccountCollectOutcome(
        account_id=ticket.account_id,
        collected=True,
        snapshot=snapshot,
        channel_id=ticket.channel_id,
        channel_kind=ticket.channel_kind,
        error=None,
        consecutive_failures=0,
        collected_at=utcnow(),
    )


@jobs.job_type("metrics.collect_account", max_attempts=2)
async def collect_account_job(db: Database, job: ClaimedJob) -> None:
    """Daily or single-account metrics collection worker job (docs/02 §6, docs/04 §5)."""
    raw_account_id = job.payload.get("account_id")
    if not raw_account_id:
        raise jobs.JobFailed("metrics.collect_account job missing account_id")
    force = bool(job.payload.get("force", False))
    await collect_account(db, uuid.UUID(str(raw_account_id)), force=force)


@jobs.tick
def schedule_account_collection(db: Database) -> None:
    """Daily tick: enqueue ``metrics.collect_account`` for accounts with an active default collecting
    channel. Checks in ``read_session()`` first so idle SQLite instances take ZERO write locks."""
    due = collection_service.account_collection_due_items(db, timezone=runtime.timezone())
    if not due:
        return
    with db.session() as session:
        for account_id, key in due:
            jobs.enqueue(
                session,
                "metrics.collect_account",
                {"account_id": str(account_id)},
                idempotency_key=key,
            )
        session.commit()


# --- post collection -----------------------------------------------------------------------------


async def collect_post(
    db: Database,
    target_id: uuid.UUID,
    *,
    cipher: Cipher | None = None,
) -> PostMetricSnapshot | None:
    """Collect one published target's post metrics with ZERO DB session open during I/O."""
    active_cipher = cipher if cipher is not None else runtime.cipher_optional()
    try:
        ticket = await asyncio.to_thread(
            collection_service.prepare_post_collect_ticket, db, target_id, cipher=active_cipher
        )
    except (channel_service.ChannelSecretDecryptError, account_service.CredentialDecryptError) as error:
        raise jobs.JobFailed(str(error)) from error

    if ticket is None:
        return None

    try:
        adapter, owned = _resolve_collector(
            channel_kind=ticket.channel_kind,
            channel_id=ticket.channel_id,
            channel_config=ticket.channel_config,
            channel_secrets=ticket.channel_secrets,
            credentials=ticket.credentials,
        )
    except ValueError as error:
        raise jobs.JobFailed(str(error)) from error

    request = PostCollectRequest(
        platform=ticket.platform,
        remote_id=ticket.remote_id,
        post_url=ticket.post_url,
        remote_account_id=ticket.remote_account_id,
        account_handle=ticket.account_handle,
        channel_config=ticket.channel_config,
        channel_secrets=ticket.channel_secrets,
        credentials=ticket.credentials,
    )
    try:
        data = await asyncio.wait_for(adapter.collect_post(request), adapter.timeout_s)
    except (
        McpSafetyError,
        McpToolNotMappedError,
        McpTransportDisabledError,
        McpUrlError,
        ValueError,
    ) as error:
        raise jobs.JobFailed(str(error)) from error
    except McpClientError as error:
        # Per docs/08 §5.3: MCP parse / tool errors are non-retryable and fail immediately.
        if not error.retryable:
            raise jobs.JobFailed(error.message) from error
        raise
    except XApiError as error:
        if not error.retryable:
            raise jobs.JobFailed(error.message) from error
        raise
    finally:
        await _close_if_owned(adapter, owned)

    if data is None:
        return None

    source = ticket.channel_kind if ticket.channel_kind in ("api", "mcp") else data.source
    values = {
        "views": data.views,
        "likes": data.likes,
        "comments": data.comments,
        "shares": data.shares,
        "saves": data.saves,
    }
    return await asyncio.to_thread(
        collection_service.record_post_collect_success,
        db,
        ticket.target_id,
        channel_id=ticket.channel_id,
        channel_kind=ticket.channel_kind,
        source=source,
        values=values,
        captured_at=data.captured_at,
        raw=data.raw,
    )


@jobs.job_type("metrics.collect_post", max_attempts=3)
async def collect_post_job(db: Database, job: ClaimedJob) -> None:
    """D+1 / D+7 / D+30 or daily catch-up post metrics collection job (docs/02 §6, docs/06 §3)."""
    raw_target_id = job.payload.get("target_id")
    if not raw_target_id:
        raise jobs.JobFailed("metrics.collect_post job missing target_id")
    await collect_post(db, uuid.UUID(str(raw_target_id)))


@jobs.tick
def schedule_post_collection_catchup(db: Database) -> None:
    """Daily catch-up tick for published posts that missed a D+1 / D+7 / D+30 window.

    Checks in ``read_session()`` first so idle SQLite instances take ZERO write locks.
    """
    due = collection_service.post_catchup_due_items(db, timezone=runtime.timezone())
    if not due:
        return
    with db.session() as session:
        for target_id, window_kind, key in due:
            jobs.enqueue(
                session,
                "metrics.collect_post",
                {"target_id": str(target_id), "window_kind": window_kind},
                idempotency_key=key,
            )
        session.commit()
