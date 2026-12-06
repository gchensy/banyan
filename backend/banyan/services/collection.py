"""Automated account & post metric collection state, rate-limiting, backoff, and persistence
(docs/02 §6, docs/04 §5, docs/06 §3).

Synchronous like every service and never imports ``channels/``. Async external adapter calls live
in ``flows/collection.py`` with ZERO database sessions held open during I/O.
"""

import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .. import audit, jobs
from ..actors import Actor
from ..clock import utcnow
from ..crypto import Cipher
from ..db import ops
from ..db.base import Database
from ..errors import ApiError
from ..ids import new_id
from ..models import (
    Account,
    AccountChannel,
    AccountSnapshot,
    AuditLog,
    Channel,
    Job,
    PostMetricSnapshot,
    PublishTarget,
)
from . import accounts as account_service
from . import channels as channel_service
from . import metrics as metrics_service
from . import webhooks
from .account_analytics import ACCOUNT_METRIC_FIELDS

COLLECTING_KINDS = ("api", "mcp")
ACTIVE_ACCOUNT_STATUSES = ("active", "expiring")

# docs/04 §5: minimum 1h interval per account; after 3 consecutive failures double up to 24h.
MIN_COLLECT_INTERVAL = timedelta(hours=1)
FAILURE_BACKOFF_THRESHOLD = 3
MAX_BACKOFF_INTERVAL = timedelta(hours=24)

# Daily catch-up lookback for missed post metric windows (docs/06 §3).
POST_CATCHUP_LOOKBACK = timedelta(days=90)

_ACTION_COLLECTED = "metrics.account_collected"
_ACTION_FAILED = "metrics.account_collect_failed"

_X_STATUS_RE = re.compile(r"/status/(\d+)")
_BILI_VIDEO_RE = re.compile(r"/video/(BV[0-9A-Za-z]+|av\d+)", re.IGNORECASE)
_BILI_ARTICLE_RE = re.compile(r"/read/(cv\d+)", re.IGNORECASE)
_BILI_DYNAMIC_RE = re.compile(r"/(?:opus/)?(\d{10,})")
_ZHIHU_ARTICLE_RE = re.compile(r"/p/(\d+)")
_XHS_NOTE_RE = re.compile(r"/(?:explore|discovery/item)/([0-9A-Za-z]+)")


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def backoff_interval(consecutive_failures: int) -> timedelta:
    """docs/04 §5: 1h baseline; starting at 3 consecutive failures double each time up to 24h."""
    if consecutive_failures < FAILURE_BACKOFF_THRESHOLD:
        return MIN_COLLECT_INTERVAL
    exponent = consecutive_failures - (FAILURE_BACKOFF_THRESHOLD - 1)
    # Cap shift so huge failure counts cannot overflow timedelta.
    hours = 1 << min(exponent, 10)
    return min(MAX_BACKOFF_INTERVAL, timedelta(hours=hours))


@dataclass(frozen=True)
class AccountCollectState:
    last_attempt_at: datetime | None
    consecutive_failures: int
    min_interval: timedelta
    next_allowed_at: datetime | None


def account_collect_state(session: Session, account_id: uuid.UUID) -> AccountCollectState:
    """Inspect recent collection audit rows for ``account_id`` to compute cooldown and failure backoff."""
    rows = list(
        session.scalars(
            select(AuditLog)
            .where(
                AuditLog.target_type == "account",
                AuditLog.target_id == str(account_id),
                AuditLog.action.in_((_ACTION_COLLECTED, _ACTION_FAILED)),
            )
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .limit(12)
        )
    )
    if not rows:
        return AccountCollectState(
            last_attempt_at=None,
            consecutive_failures=0,
            min_interval=MIN_COLLECT_INTERVAL,
            next_allowed_at=None,
        )
    last_attempt_at = _aware(rows[0].created_at)
    consecutive_failures = 0
    for row in rows:
        if row.action == _ACTION_FAILED:
            consecutive_failures += 1
        else:
            break
    interval = backoff_interval(consecutive_failures)
    return AccountCollectState(
        last_attempt_at=last_attempt_at,
        consecutive_failures=consecutive_failures,
        min_interval=interval,
        next_allowed_at=last_attempt_at + interval,
    )


def _default_collect_link(session: Session, account_id: uuid.UUID) -> AccountChannel | None:
    return session.scalar(
        select(AccountChannel)
        .join(Channel, Channel.id == AccountChannel.channel_id)
        .where(
            AccountChannel.account_id == account_id,
            AccountChannel.is_default_collect.is_(True),
            Channel.enabled.is_(True),
            Channel.kind.in_(COLLECTING_KINDS),
        )
        .order_by(AccountChannel.created_at, AccountChannel.id)
        .limit(1)
    )


# --- account collection tickets, tick & persistence ----------------------------------------------


@dataclass(frozen=True)
class AccountCollectTicket:
    """Plain snapshot for running ``adapter.collect_account()`` outside any database session."""

    account_id: uuid.UUID
    platform: str
    handle: str | None
    channel_id: uuid.UUID
    channel_kind: str
    channel_config: dict[str, Any] = field(default_factory=dict)
    channel_secrets: dict[str, Any] = field(default_factory=dict, repr=False)
    credentials: dict[str, Any] = field(default_factory=dict, repr=False)
    remote_account_id: str | None = None
    consecutive_failures: int = 0
    skipped_reason: str | None = None
    next_allowed_at: datetime | None = None


def prepare_account_collect_ticket(
    db: Database,
    account_id: uuid.UUID,
    *,
    actor: Actor | None = None,
    cipher: Cipher | None = None,
    force: bool = False,
) -> AccountCollectTicket | None:
    """Load account, default collecting channel, decrypted secrets, and check 1h/backoff cooldown."""
    with db.read_session() as session:
        account: Account | None
        if actor is not None:
            account = account_service.get_account(session, actor, account_id)
        else:
            account = session.get(Account, account_id)
            if account is None or account.deleted_at is not None:
                return None

        if account.status not in ACTIVE_ACCOUNT_STATUSES:
            if actor is not None:
                raise ApiError(
                    409,
                    "ACCOUNT_INACTIVE",
                    f"Account is {account.status} and cannot be collected",
                    {"status": account.status},
                )
            return None

        link = _default_collect_link(session, account.id)
        if link is None:
            if actor is not None:
                raise ApiError(
                    422,
                    "NO_COLLECT_CHANNEL",
                    "Account has no enabled default collecting channel (api or mcp)",
                )
            return None

        state = account_collect_state(session, account.id)
        now = utcnow()
        if not force and state.next_allowed_at is not None and now < state.next_allowed_at:
            if actor is not None:
                retry_after = max(1, int((state.next_allowed_at - now).total_seconds()))
                raise ApiError(
                    429,
                    "COLLECT_RATE_LIMITED",
                    f"Account was collected recently; retry after {retry_after} seconds",
                    {
                        "retry_after_s": retry_after,
                        "next_allowed_at": state.next_allowed_at.isoformat(),
                        "consecutive_failures": state.consecutive_failures,
                    },
                )
            return AccountCollectTicket(
                account_id=account.id,
                platform=account.platform_code,
                handle=account.handle,
                channel_id=link.channel.id,
                channel_kind=link.channel.kind,
                consecutive_failures=state.consecutive_failures,
                skipped_reason="rate_limited",
                next_allowed_at=state.next_allowed_at,
            )

        channel = link.channel
        channel_secrets = channel_service.decrypt_channel_secrets(cipher, channel.config_enc)
        credentials = account_service.decrypt_credentials(session, cipher, account.id)
        return AccountCollectTicket(
            account_id=account.id,
            platform=account.platform_code,
            handle=account.handle,
            channel_id=channel.id,
            channel_kind=channel.kind,
            channel_config=dict(channel.config_public),
            channel_secrets=channel_secrets,
            credentials=credentials,
            remote_account_id=link.remote_account_id,
            consecutive_failures=state.consecutive_failures,
        )


def record_account_collect_success(
    db: Database,
    account_id: uuid.UUID,
    *,
    channel_id: uuid.UUID,
    channel_kind: str,
    source: str,
    values: dict[str, int | None],
    captured_at: datetime | None,
    raw: dict[str, Any] | None,
    timezone: str,
    audit_actor: Actor | None = None,
    audit_ip: str | None = None,
) -> AccountSnapshot | None:
    """Upsert collected ``AccountSnapshot``, record audit, and emit ``metrics.collected`` webhook."""
    numbers: dict[str, int | None] = {name: values.get(name) for name in ACCOUNT_METRIC_FIELDS}
    if all(v is None for v in numbers.values()):
        return None
    now = utcnow()
    when = _aware(captured_at) if captured_at is not None else now
    captured_on = when.astimezone(ZoneInfo(timezone)).date()

    with db.session() as session:
        account = session.get(Account, account_id)
        if account is None or account.deleted_at is not None:
            return None
        row: dict[str, Any] = {
            "id": new_id(),
            "account_id": account.id,
            "captured_on": captured_on,
            **numbers,
            "source": source,
            "raw": dict(raw or {}),
            "import_id": None,
            "created_by": audit_actor.user_id if audit_actor is not None else None,
            "created_at": now,
        }
        ops.upsert(
            session,
            AccountSnapshot,
            row,
            conflict_cols=["account_id", "captured_on", "source"],
            update_cols=[*ACCOUNT_METRIC_FIELDS, "raw"],
        )
        snapshot = session.scalar(
            select(AccountSnapshot)
            .where(
                AccountSnapshot.account_id == account.id,
                AccountSnapshot.captured_on == captured_on,
                AccountSnapshot.source == source,
            )
            .execution_options(populate_existing=True)
        )
        assert snapshot is not None
        audit.record(
            session,
            audit_actor,
            _ACTION_COLLECTED,
            target_type="account",
            target_id=account.id,
            ip=audit_ip,
            snapshot_id=str(snapshot.id),
            captured_on=captured_on.isoformat(),
            source=source,
            channel_id=str(channel_id),
            channel_kind=channel_kind,
        )
        webhooks.emit_metrics_collected_event(
            session,
            scope="account",
            account=account,
            channel_id=channel_id,
            channel_kind=channel_kind,
            source=source,
            metrics=numbers,
            captured_on=captured_on.isoformat(),
            captured_at=when,
        )
        session.commit()
        return snapshot


def record_account_collect_failure(
    db: Database,
    account_id: uuid.UUID,
    *,
    channel_id: uuid.UUID,
    channel_kind: str,
    error: str,
    audit_actor: Actor | None = None,
    audit_ip: str | None = None,
) -> int:
    """Persist a failed account collection attempt for backoff tracking and return new failure count."""
    with db.session() as session:
        audit.record(
            session,
            audit_actor,
            _ACTION_FAILED,
            target_type="account",
            target_id=account_id,
            ip=audit_ip,
            channel_id=str(channel_id),
            channel_kind=channel_kind,
            error=error[:500],
        )
        session.flush()
        state = account_collect_state(session, account_id)
        session.commit()
        return state.consecutive_failures


def account_collection_due_items(db: Database, *, timezone: str) -> list[tuple[uuid.UUID, str]]:
    """Read-only tick check: return ``(account_id, idempotency_key)`` pairs due for daily collection.

    Takes ZERO SQLite write locks when idle or when today's jobs are already enqueued.
    """
    now = utcnow()
    today_str = now.astimezone(ZoneInfo(timezone)).date().isoformat()
    with db.read_session() as session:
        candidate_ids = list(
            session.scalars(
                select(Account.id)
                .join(AccountChannel, AccountChannel.account_id == Account.id)
                .join(Channel, Channel.id == AccountChannel.channel_id)
                .where(
                    Account.deleted_at.is_(None),
                    Account.status.in_(ACTIVE_ACCOUNT_STATUSES),
                    AccountChannel.is_default_collect.is_(True),
                    Channel.enabled.is_(True),
                    Channel.kind.in_(COLLECTING_KINDS),
                )
                .order_by(Account.created_at, Account.id)
            )
        )
        if not candidate_ids:
            return []
        unique_ids = list(dict.fromkeys(candidate_ids))
        keyed = [(aid, f"metrics.collect_account:{aid}:{today_str}") for aid in unique_ids]
        existing_keys = set(
            session.scalars(select(Job.idempotency_key).where(Job.idempotency_key.in_([k for _, k in keyed])))
        )
        due: list[tuple[uuid.UUID, str]] = []
        for aid, key in keyed:
            if key in existing_keys:
                continue
            state = account_collect_state(session, aid)
            if state.next_allowed_at is not None and now < state.next_allowed_at:
                continue
            due.append((aid, key))
        return due


# --- post collection scheduling, catch-up tick & persistence -------------------------------------


def extract_remote_id(platform: str, external_id: str | None, post_url: str | None) -> str | None:
    """Resolve the remote post id from ``external_id`` or parse it from ``post_url``."""
    if external_id and external_id.strip():
        return external_id.strip()
    if not post_url or not post_url.strip():
        return None
    url = post_url.strip()
    path = urlsplit(url).path
    if platform == "x":
        m = _X_STATUS_RE.search(path)
        return m.group(1) if m else None
    if platform == "bilibili":
        for pattern in (_BILI_VIDEO_RE, _BILI_ARTICLE_RE, _BILI_DYNAMIC_RE):
            m = pattern.search(path)
            if m:
                return m.group(1)
    elif platform == "zhihu":
        m = _ZHIHU_ARTICLE_RE.search(path)
        if m:
            return m.group(1)
    elif platform == "xiaohongshu":
        m = _XHS_NOTE_RE.search(path)
        if m:
            return m.group(1)
    return url


def schedule_post_collection_windows(session: Session, target: PublishTarget) -> list[str]:
    """Called in-transaction when a ``PublishTarget`` transitions to ``success``.

    Enqueues D+1, D+7, and D+30 ``metrics.collect_post`` jobs with idempotency keys whenever the
    account has an active default collecting channel (``api``/``mcp``) and ``external_id`` or
    ``post_url`` is populated.
    """
    if "metrics.collect_post" not in jobs.REGISTRY:
        return []
    if target.state != "success" or target.published_at is None:
        return []
    if not (target.external_id or target.post_url):
        return []

    account = session.get(Account, target.account_id)
    if account is None or account.deleted_at is not None or account.status not in ACTIVE_ACCOUNT_STATUSES:
        return []
    if _default_collect_link(session, account.id) is None:
        return []

    now = utcnow()
    published_at = _aware(target.published_at)
    enqueued_windows: list[str] = []
    for window_kind, (start, end) in metrics_service.WINDOWS.items():
        if now > published_at + end:
            continue
        run_after = max(now, published_at + start)
        key = f"metrics.collect_post:{target.id}:{window_kind}"
        jobs.enqueue(
            session,
            "metrics.collect_post",
            {"target_id": str(target.id), "window_kind": window_kind},
            idempotency_key=key,
            run_after=run_after,
        )
        enqueued_windows.append(window_kind)
    return enqueued_windows


@dataclass(frozen=True)
class PostCollectTicket:
    """Plain snapshot for running ``adapter.collect_post()`` outside any database session."""

    target_id: uuid.UUID
    job_id: uuid.UUID
    account_id: uuid.UUID
    platform: str
    remote_id: str
    post_url: str | None
    published_at: datetime
    account_handle: str | None
    channel_id: uuid.UUID
    channel_kind: str
    channel_config: dict[str, Any] = field(default_factory=dict)
    channel_secrets: dict[str, Any] = field(default_factory=dict, repr=False)
    credentials: dict[str, Any] = field(default_factory=dict, repr=False)
    remote_account_id: str | None = None


def prepare_post_collect_ticket(
    db: Database,
    target_id: uuid.UUID,
    *,
    cipher: Cipher | None = None,
) -> PostCollectTicket | None:
    """Load target, account, default collecting channel, and decrypted secrets in a short read tx."""
    with db.read_session() as session:
        target = session.get(PublishTarget, target_id)
        if target is None or target.state != "success" or target.published_at is None:
            return None
        account = target.account
        if account.deleted_at is not None or account.status not in ACTIVE_ACCOUNT_STATUSES:
            return None
        link = _default_collect_link(session, account.id)
        if link is None:
            return None
        platform = target.variant.platform_code
        remote_id = extract_remote_id(platform, target.external_id, target.post_url)
        if not remote_id:
            return None
        channel = link.channel
        channel_secrets = channel_service.decrypt_channel_secrets(cipher, channel.config_enc)
        credentials = account_service.decrypt_credentials(session, cipher, account.id)
        return PostCollectTicket(
            target_id=target.id,
            job_id=target.job_id,
            account_id=account.id,
            platform=platform,
            remote_id=remote_id,
            post_url=target.post_url,
            published_at=_aware(target.published_at),
            account_handle=account.handle,
            channel_id=channel.id,
            channel_kind=channel.kind,
            channel_config=dict(channel.config_public),
            channel_secrets=channel_secrets,
            credentials=credentials,
            remote_account_id=link.remote_account_id,
        )


def record_post_collect_success(
    db: Database,
    target_id: uuid.UUID,
    *,
    channel_id: uuid.UUID,
    channel_kind: str,
    source: str,
    values: dict[str, int | None],
    captured_at: datetime | None,
    raw: dict[str, Any] | None,
) -> PostMetricSnapshot | None:
    """Persist collected ``PostMetricSnapshot``, classifying ``window_kind`` strictly per docs/06 §3."""
    numbers: dict[str, int | None] = {name: values.get(name) for name in metrics_service.FIELDS}
    if all(v is None for v in numbers.values()):
        return None
    when = _aware(captured_at) if captured_at is not None else utcnow()

    with db.session() as session:
        target = session.get(PublishTarget, target_id)
        if target is None or target.state != "success" or target.published_at is None:
            return None
        published_at = _aware(target.published_at)
        window_kind = metrics_service.window_for(published_at, when)
        snapshot = PostMetricSnapshot(
            id=new_id(),
            target_id=target.id,
            window_kind=window_kind,
            captured_at=when,
            **numbers,
            source=source,
            raw=dict(raw or {}),
            import_id=None,
            created_by=None,
        )
        session.add(snapshot)
        session.flush()
        audit.record(
            session,
            None,
            "metrics.collected",
            target_type="publish_target",
            target_id=target.id,
            job_id=str(target.job_id),
            snapshot_id=str(snapshot.id),
            window_kind=window_kind,
            source=source,
            channel_id=str(channel_id),
            channel_kind=channel_kind,
        )
        webhooks.emit_metrics_collected_event(
            session,
            scope="post",
            account=target.account,
            channel_id=channel_id,
            channel_kind=channel_kind,
            source=source,
            metrics=numbers,
            captured_at=when,
            target=target,
            window_kind=window_kind,
        )
        session.commit()
        return snapshot


def post_catchup_due_items(db: Database, *, timezone: str) -> list[tuple[uuid.UUID, str, str]]:
    """Read-only daily catch-up check for targets that missed a D+1 / D+7 / D+30 window (docs/06 §3).

    Returns ``(target_id, window_kind, idempotency_key)`` tuples not yet enqueued. Takes ZERO
    SQLite write locks when nothing needs catch-up.
    """
    now = utcnow()
    today_str = now.astimezone(ZoneInfo(timezone)).date().isoformat()
    min_age_cutoff = now - timedelta(hours=24)
    lookback_cutoff = now - POST_CATCHUP_LOOKBACK

    with db.read_session() as session:
        targets = list(
            session.scalars(
                select(PublishTarget)
                .join(Account, Account.id == PublishTarget.account_id)
                .join(AccountChannel, AccountChannel.account_id == Account.id)
                .join(Channel, Channel.id == AccountChannel.channel_id)
                .where(
                    PublishTarget.state == "success",
                    PublishTarget.published_at.is_not(None),
                    PublishTarget.published_at <= min_age_cutoff,
                    PublishTarget.published_at >= lookback_cutoff,
                    or_(PublishTarget.external_id.is_not(None), PublishTarget.post_url.is_not(None)),
                    Account.deleted_at.is_(None),
                    Account.status.in_(ACTIVE_ACCOUNT_STATUSES),
                    AccountChannel.is_default_collect.is_(True),
                    Channel.enabled.is_(True),
                    Channel.kind.in_(COLLECTING_KINDS),
                )
                .order_by(PublishTarget.published_at, PublishTarget.id)
            ).unique()
        )
        if not targets:
            return []

        snaps_by_target = metrics_service.snapshots_for(session, [t.id for t in targets])
        candidates: list[tuple[uuid.UUID, str, str]] = []
        for target in targets:
            assert target.published_at is not None
            published_at = _aware(target.published_at)
            snaps = snaps_by_target.get(target.id, ())
            chosen: tuple[str, str] | None = None
            # Prioritize currently open uncovered windows so we deduplicate against the canonical
            # ``:{kind}`` job key instead of enqueuing a duplicate ``:custom:{today}`` catch-up.
            for kind, (start, end) in metrics_service.WINDOWS.items():
                opens = published_at + start
                closes = published_at + end
                if not (opens <= now <= closes):
                    continue
                covered = any(s.window_kind == kind or _aware(s.captured_at) >= opens for s in snaps)
                if not covered:
                    chosen = (kind, f"metrics.collect_post:{target.id}:{kind}")
                    break
            if chosen is None:
                for kind, (start, end) in reversed(list(metrics_service.WINDOWS.items())):
                    opens = published_at + start
                    closes = published_at + end
                    if now <= closes:
                        continue
                    covered = any(s.window_kind == kind or _aware(s.captured_at) >= opens for s in snaps)
                    if not covered:
                        chosen = ("custom", f"metrics.collect_post:{target.id}:custom:{today_str}")
                        break
            if chosen is not None:
                candidates.append((target.id, chosen[0], chosen[1]))

        if not candidates:
            return []

        existing_keys = set(
            session.scalars(
                select(Job.idempotency_key).where(Job.idempotency_key.in_([k for _, _, k in candidates]))
            )
        )
        return [item for item in candidates if item[2] not in existing_keys]
