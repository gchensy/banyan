"""Publish jobs and targets: creation, the target state machine and the human gate
(docs/05 §4–§7, docs/03 §5.3–§5.4, docs/08 §4).

Synchronous like every service. The worker's flows (``flows/publishing.py``) call the ``*_dispatch``
/ ``*_submit`` functions here through ``asyncio.to_thread``, each in its own short transaction, and
talk to the channel in between — never inside a transaction.

Who may move a target is decided here, by the ``Actor``, never per entry point: submitting is a
person's decision unless they opted a token in (``allow_agent_submit``, low/medium risk only), and
"it is published" (``manual-done``) or "it was / was not published" (``resolve``) can only be said by
a person.
"""

import hashlib
import json
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, object_session, selectinload

from .. import audit, jobs, media
from ..actors import Actor
from ..clock import utcnow
from ..crypto import Cipher
from ..db.base import Database
from ..errors import ApiError, forbidden, human_only, not_found
from ..models import (
    MANUAL_CHANNEL_ID,
    Account,
    AccountChannel,
    Channel,
    Content,
    ContentVariant,
    ExtensionTask,
    Material,
    PublishJob,
    PublishTarget,
    User,
)
from ..platforms.registry import get_platform
from ..platforms.rules import clean_tags, compose_body
from . import accounts as account_service
from . import channels as channel_service
from . import collection as collection_service
from . import contents, ideas, webhooks
from .scope import owned

PREFILLED = ("validating", "filling", "ready", "awaiting_manual")  # filled (or filling), not submitted
CANCELLABLE = ("pending", *PREFILLED)
TERMINAL = ("success", "failed", "cancelled")
SUBMITTING_CHANNELS = ("mcp", "api")  # channels that can submit for you; the others never do
MAX_RETRIES = 3
PREFILL_LEAD = timedelta(minutes=10)  # scheduled targets are filled this long before their time
LATE_GRACE = timedelta(minutes=10)  # a schedule that fires later than this never auto-submits
RECONCILE_DELAYS = (timedelta(seconds=60), timedelta(seconds=120), timedelta(seconds=240))
MAX_RECONCILE_ROUNDS = len(RECONCILE_DELAYS)
DUPLICATE_WINDOW = timedelta(days=30)
MAX_URL = 1000


# --- small helpers -------------------------------------------------------------------------------


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _log(target: PublishTarget, event: str, detail: Any = None) -> None:
    entry: dict[str, Any] = {"at": utcnow().isoformat(), "event": event}
    if detail is not None:
        entry["detail"] = detail
    target.logs = [*target.logs, entry]  # a new list, so the JSON column sees the change


def _invalid_state(target: PublishTarget, wanted: str) -> ApiError:
    return ApiError(
        409, "INVALID_STATE", f"The target is {target.state}; this needs {wanted}", {"state": target.state}
    )


def payload_hash(payload: dict[str, Any], account_id: uuid.UUID) -> str:
    """What exactly goes out, to which account: confirmations and the duplicate check compare this."""
    canonical = json.dumps(
        {"payload": payload, "account_id": str(account_id)},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def _owner_actor(session: Session, user_id: uuid.UUID) -> Actor:
    """The job creator, for checks the worker runs on their behalf (their word lists, their files)."""
    user = session.get(User, user_id)
    return Actor.human(user_id, user.role if user else "member")


def summarize(states: Sequence[str], scheduled_ahead: bool) -> str:
    """A job's status from its targets (docs/03 §5.3)."""
    if not states:
        return "cancelled"
    if all(s == "cancelled" for s in states):
        return "cancelled"
    if all(s in TERMINAL for s in states):
        return "done" if any(s == "success" for s in states) else "failed"
    non_cancelled = [s for s in states if s != "cancelled"]
    if scheduled_ahead and all(s == "pending" for s in non_cancelled):
        return "scheduled"
    return "active"


def _ahead(target: PublishTarget, now: datetime) -> bool:
    scheduled = _aware(target.scheduled_at)
    return scheduled is not None and scheduled > now


def refresh_job(job: PublishJob) -> None:
    now = utcnow()
    non_cancelled = [t for t in job.targets if t.state != "cancelled"]
    ahead = bool(non_cancelled) and all(_ahead(t, now) for t in non_cancelled)
    status = summarize([t.state for t in job.targets], ahead)
    job.status = status
    if status in ("done", "failed", "cancelled"):
        job.completed_at = job.completed_at or now
    else:
        job.completed_at = None


def _enqueue_dispatch(session: Session, target: PublishTarget) -> None:
    """Fill now, or ``PREFILL_LEAD`` before the scheduled time. Keys carry ``attempts``, so a target
    re-dispatched after a retry or a re-approval gets a fresh job; an older queued one sees that its
    attempt is stale and does nothing."""
    now = utcnow()
    scheduled = _aware(target.scheduled_at)
    run_after = max(now, scheduled - PREFILL_LEAD) if scheduled else now
    payload = {"target_id": str(target.id), "attempts": target.attempts}
    jobs.enqueue(
        session,
        "publish.dispatch",
        payload,
        idempotency_key=f"publish.dispatch:{target.id}:{target.attempts}",
        run_after=run_after,
    )
    if scheduled is not None and scheduled > now:
        jobs.enqueue(
            session,
            "schedule.fire",
            payload,
            idempotency_key=f"schedule.fire:{target.id}:{target.attempts}",
            run_after=scheduled,
        )


def _enqueue_cancel(session: Session, target: PublishTarget) -> None:
    """Withdraw whatever the channel prefilled; nothing to do for the manual channel. An extension
    task is withdrawn right here: it is a row the extension has not filled yet, not a remote draft."""
    if target.handle and target.channel is not None and target.channel.kind == "extension":
        session.execute(
            update(ExtensionTask)
            .where(
                ExtensionTask.id == uuid.UUID(target.handle), ExtensionTask.state.in_(("queued", "claimed"))
            )
            .values(state="cancelled", finished_at=utcnow())
        )
        return
    if target.handle and target.channel is not None:
        jobs.enqueue(
            session,
            "publish.cancel",
            {"channel_kind": target.channel.kind, "handle": target.handle},
            idempotency_key=f"publish.cancel:{target.id}:{target.attempts}",
        )


def _clear_prefill(target: PublishTarget) -> None:
    target.payload = None
    target.payload_sha256 = None
    target.handle = None
    target.filled_url = None
    target.confirmed_by = None
    target.confirmed_at = None
    target.confirmed_via = None


def _redispatch(session: Session, target: PublishTarget, event: str) -> None:
    """Back to ``pending`` with a new attempt: the old prefill is withdrawn, confirmations void."""
    if target.variant.status == "approved":
        # A retry publishes what is approved now (the person may have fixed the post meanwhile).
        target.variant_version = target.variant.version
    _enqueue_cancel(session, target)
    _clear_prefill(target)
    target.state = "pending"
    _set_error(target, None)
    target.attempts += 1
    _log(target, event)
    _enqueue_dispatch(session, target)


# --- creating jobs -------------------------------------------------------------------------------


@dataclass(frozen=True)
class TargetSpec:
    platform: str
    account_id: uuid.UUID | None = None
    channel_id: uuid.UUID | None = None
    auto_submit: bool = False
    scheduled_at: datetime | None = None


@dataclass(frozen=True)
class Created:
    job: PublishJob
    created: bool  # False: an earlier request with the same Idempotency-Key


def _request_hash(content_id: uuid.UUID, specs: Sequence[TargetSpec], scheduled_at: datetime | None) -> str:
    def iso(value: datetime | None) -> str | None:
        aware = _aware(value)
        return aware.isoformat() if aware is not None else None

    body = {
        "content_id": str(content_id),
        "scheduled_at": iso(scheduled_at),
        "targets": [
            [s.platform, str(s.account_id or ""), str(s.channel_id or ""), s.auto_submit, iso(s.scheduled_at)]
            for s in specs
        ],
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def _refuse(code: str, message: str, platform: str, **details: Any) -> ApiError:
    return ApiError(422, code, message, {"platform": platform, **details})


def _check_auto_submit(
    actor: Actor, risk: str, channel_kind: str | None, scheduled_at: datetime | None, platform: str
) -> None:
    """A standing "submit it for me when the time comes": a person's decision, low risk only,
    and only on a channel that can submit (docs/05 §6)."""
    if not actor.is_human:
        raise human_only()
    if risk != "low" or channel_kind not in SUBMITTING_CHANNELS or scheduled_at is None:
        raise _refuse(
            "AUTO_SUBMIT_NOT_ALLOWED",
            "Auto-submit needs a scheduled time, a low-risk platform and a channel that can submit",
            platform,
        )


def _pick_account(session: Session, actor: Actor, spec: TargetSpec) -> Account:
    if spec.account_id is not None:
        account = session.scalar(
            owned(
                select(Account).where(Account.id == spec.account_id, Account.deleted_at.is_(None)),
                Account.owner_id,
                actor,
            )
        )
        if account is None:
            raise _refuse("ACCOUNT_NOT_FOUND", "Account not found", spec.platform)
        if account.platform_code != spec.platform:
            raise _refuse("ACCOUNT_PLATFORM_MISMATCH", "That account is on another platform", spec.platform)
    else:
        account = session.scalar(
            owned(
                select(Account).where(
                    Account.platform_code == spec.platform,
                    Account.is_default.is_(True),
                    Account.deleted_at.is_(None),
                ),
                Account.owner_id,
                actor,
            )
        )
        if account is None:
            raise _refuse(
                "NO_DEFAULT_ACCOUNT", "Choose an account: this platform has no default one", spec.platform
            )
    if account.status in ("expired", "disabled"):
        raise _refuse(
            "ACCOUNT_INACTIVE", f"The account is {account.status}", spec.platform, status=account.status
        )
    return account


def _pick_channel(session: Session, actor: Actor, account: Account, spec: TargetSpec, risk: str) -> Channel:
    """docs/05 §5.6: the one asked for, else the account's default publish channel, else manual."""
    if spec.channel_id is not None:
        channel = channel_service.get_channel(session, actor, spec.channel_id)
    else:
        linked = session.scalar(
            select(Channel)
            .join(AccountChannel, AccountChannel.channel_id == Channel.id)
            .where(AccountChannel.account_id == account.id, AccountChannel.is_default_publish.is_(True))
        )
        channel = linked or channel_service.get_channel(session, actor, MANUAL_CHANNEL_ID)
    if not channel.enabled:
        raise _refuse("CHANNEL_DISABLED", "That channel is switched off", spec.platform)
    if risk == "high" and channel.kind in SUBMITTING_CHANNELS:
        # A high-risk platform is only ever published by a person on the platform itself.
        raise _refuse(
            "CHANNEL_NOT_ALLOWED",
            "This platform can only use the manual channel or the extension",
            spec.platform,
        )
    if channel.kind != "manual":
        link = session.scalar(
            select(AccountChannel.id).where(
                AccountChannel.account_id == account.id, AccountChannel.channel_id == channel.id
            )
        )
        if link is None:
            raise _refuse("CHANNEL_NOT_LINKED", "That account is not linked to the channel", spec.platform)
    return channel


def create_job(
    session: Session,
    actor: Actor,
    *,
    content_id: uuid.UUID,
    targets: Sequence[TargetSpec],
    scheduled_at: datetime | None = None,
    idempotency_key: str | None,
    ip: str | None = None,
) -> Created:
    if not idempotency_key or not idempotency_key.strip():
        raise ApiError(
            428, "IDEMPOTENCY_KEY_REQUIRED", "Send an Idempotency-Key header to create a publish job"
        )
    key = idempotency_key.strip()
    if len(key) > 200:
        raise ApiError(422, "INVALID_IDEMPOTENCY_KEY", "Idempotency-Key is at most 200 characters")
    scheduled_at = _aware(scheduled_at)
    request_sha = _request_hash(content_id, targets, scheduled_at)
    existing = session.scalar(
        select(PublishJob).where(PublishJob.created_by == actor.user_id, PublishJob.idempotency_key == key)
    )
    if existing is not None:
        if existing.request_sha256 != request_sha:
            raise ApiError(
                409, "IDEMPOTENCY_CONFLICT", "This Idempotency-Key was already used for a different request"
            )
        return Created(existing, created=False)

    content = contents.get_content(session, actor, content_id)
    if not targets:
        raise ApiError(422, "NO_TARGETS", "Choose at least one platform")
    now = utcnow()
    if scheduled_at is not None and scheduled_at < now - timedelta(minutes=1):
        raise ApiError(422, "SCHEDULE_IN_PAST", "The scheduled time has already passed")
    if scheduled_at is not None and scheduled_at <= now:
        scheduled_at = None

    job = PublishJob(
        content_id=content.id,
        created_by=actor.user_id,
        scheduled_at=scheduled_at,
        idempotency_key=key,
        request_sha256=request_sha,
    )
    seen: set[tuple[uuid.UUID, uuid.UUID]] = set()
    planned: list[PublishTarget] = []
    for spec in targets:
        capability = get_platform(spec.platform)
        if capability is None:
            raise _refuse("UNKNOWN_PLATFORM", f"Unknown platform '{spec.platform}'", spec.platform)
        variant = session.scalar(
            select(ContentVariant).where(
                ContentVariant.content_id == content.id, ContentVariant.platform_code == spec.platform
            )
        )
        if variant is None:
            raise _refuse(
                "VALIDATION_FAILED",
                "Only approved variants can be published",
                spec.platform,
                status=None,
            )
        if variant.agent_modified_at is not None:
            raise _refuse(
                "AGENT_EDITS_UNREVIEWED", "An agent changed this variant since it was reviewed", spec.platform
            )
        if variant.status != "approved":
            raise _refuse(
                "VALIDATION_FAILED",
                "Only approved variants can be published",
                spec.platform,
                status=variant.status,
            )
        account = _pick_account(session, actor, spec)
        channel = _pick_channel(session, actor, account, spec, capability.risk_level)
        if spec.scheduled_at is not None:
            target_when = _aware(spec.scheduled_at)
            assert target_when is not None
            if target_when < now - timedelta(minutes=1):
                raise _refuse("SCHEDULE_IN_PAST", "The scheduled time has already passed", spec.platform)
            if target_when <= now:
                target_when = None
        else:
            target_when = scheduled_at
        if spec.auto_submit:
            _check_auto_submit(actor, capability.risk_level, channel.kind, target_when, spec.platform)
        pair = (variant.id, account.id)
        if pair in seen:
            raise _refuse("DUPLICATE_TARGET", "The same account is listed twice", spec.platform)
        seen.add(pair)
        planned.append(
            PublishTarget(
                job=job,
                variant_id=variant.id,
                variant_version=variant.version,
                account_id=account.id,
                channel=channel,
                channel_id=channel.id,
                scheduled_at=target_when,
                auto_submit=spec.auto_submit,
                logs=[],
            )
        )
    scheduled_times = [t.scheduled_at for t in planned if t.scheduled_at is not None]
    if job.scheduled_at is None and len(scheduled_times) == len(planned):
        job.scheduled_at = min(scheduled_times)
    session.add(job)
    try:
        session.flush()
    except IntegrityError as error:
        # The same key, sent twice at once: the other request created it.
        raise ApiError(
            409, "IDEMPOTENCY_CONFLICT", "This request is already being processed; retry it"
        ) from error
    for target in planned:
        _log(target, "created")
        _enqueue_dispatch(session, target)
    refresh_job(job)
    audit.record(
        session,
        actor,
        "publish.created",
        target_type="publish_job",
        target_id=job.id,
        ip=ip,
        job_id=str(job.id),
        content_id=str(content.id),
        platforms=[s.platform for s in targets],
        scheduled=any(t.scheduled_at is not None for t in planned),
    )
    return Created(job, created=True)


# --- reading -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class JobFilter:
    status: str | None = None
    content_id: uuid.UUID | None = None
    limit: int = 20
    offset: int = 0


def get_job(session: Session, actor: Actor, job_id: uuid.UUID) -> PublishJob:
    job = session.get(PublishJob, job_id)
    if job is None or job.created_by != actor.user_id:
        raise not_found("Publish job")
    return job


def list_jobs(session: Session, actor: Actor, flt: JobFilter) -> tuple[list[PublishJob], int]:
    query = select(PublishJob).where(PublishJob.created_by == actor.user_id)
    if flt.status is not None:
        query = query.where(PublishJob.status == flt.status)
    if flt.content_id is not None:
        query = query.where(PublishJob.content_id == flt.content_id)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.options(selectinload(PublishJob.targets), selectinload(PublishJob.content))
        .order_by(PublishJob.created_at.desc(), PublishJob.id.desc())
        .limit(flt.limit)
        .offset(flt.offset)
    ).all()
    return list(rows), total


def get_target(session: Session, actor: Actor, target_id: uuid.UUID, *, lock: bool = False) -> PublishTarget:
    """``lock`` for anything that changes the target: two transitions racing on PostgreSQL must not
    overwrite each other (a cancel lost under a confirm). SQLite's BEGIN IMMEDIATE already serialises
    writers, and FOR UPDATE renders as nothing there."""
    target = _load(session, target_id) if lock else session.get(PublishTarget, target_id)
    if target is None or target.job.created_by != actor.user_id:
        raise not_found("Publish target")
    return target


def _load(session: Session, target_id: uuid.UUID) -> PublishTarget | None:
    """The target, row-locked and freshly read."""
    return session.get(PublishTarget, target_id, with_for_update=True, populate_existing=True)


def _lock_targets(session: Session, job: PublishJob) -> None:
    session.scalars(
        select(PublishTarget)
        .where(PublishTarget.job_id == job.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()


# --- variant changes (called from services/contents.py) -----------------------------------------


def reset_for_variant(session: Session, variant_id: uuid.UUID) -> None:
    """The variant was written: every target that is not yet submitted goes back to ``pending`` and
    waits for the variant to be approved again; prefills, confirmations and auto-submit are void."""
    targets = session.scalars(
        select(PublishTarget)
        .where(PublishTarget.variant_id == variant_id, PublishTarget.state.in_(CANCELLABLE))
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    for target in targets:
        if target.state != "pending":
            _enqueue_cancel(session, target)
            _clear_prefill(target)
            target.state = "pending"
        target.auto_submit = False
        _log(target, "variant_changed")
        refresh_job(target.job)


def redispatch_for_variant(session: Session, variant: ContentVariant) -> None:
    """The variant was approved again: its waiting targets prefill the new version."""
    targets = session.scalars(
        select(PublishTarget)
        .where(PublishTarget.variant_id == variant.id, PublishTarget.state == "pending")
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    for target in targets:
        # Always a new attempt: an older dispatch, queued or already run (and found the variant under
        # review), sees its attempt is stale and does nothing.
        target.variant_version = variant.version
        target.attempts += 1
        _log(target, "reapproved", {"version": variant.version})
        _enqueue_dispatch(session, target)
        refresh_job(target.job)


def target_states(session: Session, variant_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, dict[str, int]]:
    """How many publish targets each variant has in each state: "published 2, failed 1" (docs/10 §4)."""
    ids = list(variant_ids)
    counts: dict[uuid.UUID, dict[str, int]] = {vid: {} for vid in ids}
    if not ids:
        return counts
    rows = session.execute(
        select(PublishTarget.variant_id, PublishTarget.state, func.count())
        .where(PublishTarget.variant_id.in_(ids))
        .group_by(PublishTarget.variant_id, PublishTarget.state)
    ).all()
    for variant_id, state, n in rows:
        counts[variant_id][state] = n
    return counts


def has_targets(session: Session, variant_id: uuid.UUID) -> bool:
    return (
        session.scalar(select(PublishTarget.id).where(PublishTarget.variant_id == variant_id).limit(1))
        is not None
    )


# --- payload -------------------------------------------------------------------------------------


def build_payload(session: Session, target: PublishTarget) -> dict[str, Any]:
    """The post exactly as it goes out (docs/03 §4.D): tags rendered the platform's way, media by id
    and hash. Frozen on the target; after success it is the record of what was published."""
    variant = target.variant
    content = variant.content
    capability = get_platform(variant.platform_code)
    rules = capability.rules(content.content_type) if capability else None
    if capability is None or rules is None:
        raise ValueError(f"{variant.platform_code} does not take {content.content_type}")
    tags = clean_tags(variant.tags)
    extra = dict(variant.extra)
    thread = extra.pop("thread", [])
    return {
        "platform": variant.platform_code,
        "content_type": content.content_type,
        "title": variant.title,
        "body": compose_body(variant.body, tags, rules.tag_syntax),
        # Platforms with a tag field (B站, 知乎) get the words separately; the others have them in the body.
        "tags": tags if rules.tag_syntax == "list" else [],
        "thread": list(thread),
        "extra": extra,
        "media": [
            {
                "material_id": str(m.material_id),
                "role": m.role,
                "position": m.position,
                "kind": m.material.kind,
                "mime": m.material.mime,
                "sha256": m.material.sha256,
                "width": m.material.width,
                "height": m.material.height,
            }
            for m in variant.media
        ],
        "publish_url": rules.publish_url,
    }


@dataclass(frozen=True)
class Problem:
    """Why a target failed: a stable code and its numbers for the UI, an English line as fallback."""

    code: str
    message: str
    params: dict[str, Any] = field(default_factory=dict)


def _preflight(session: Session, target: PublishTarget, data_dir: Path) -> list[Problem]:
    """The checks run before every prefill (docs/05 §7). Each returned problem blocks."""
    problems: list[Problem] = []
    content = target.variant.content
    if content.deleted_at is not None:
        problems.append(Problem("CONTENT_DELETED", "The content was deleted"))
        return problems
    account = target.account
    if account.deleted_at is not None or account.status in ("expired", "disabled"):
        status = "deleted" if account.deleted_at else account.status
        problems.append(Problem("ACCOUNT_INACTIVE", f"The account is {status}", {"status": status}))
    elif account.status == "expiring":
        # Not blocking (docs/05 §7), but the publish center shows it: the login may lapse mid-way.
        _log(target, "warning", "account_expiring")
    channel = target.channel
    capability = get_platform(target.variant.platform_code)
    if channel is None or not channel.enabled:
        problems.append(Problem("CHANNEL_DISABLED", "The channel is switched off"))
    elif channel.kind in SUBMITTING_CHANNELS and (capability is None or capability.risk_level == "high"):
        problems.append(
            Problem(
                "CHANNEL_NOT_ALLOWED",
                "This platform can only use the manual channel or the extension",
                {"platform": target.variant.platform_code},
            )
        )
    elif channel.health_status == "down" and channel.kind != "extension":
        # An offline extension is not a failure yet: its task waits to be claimed (docs/05 §9).
        problems.append(Problem("CHANNEL_DOWN", "The channel is down"))
    owner = _owner_actor(session, target.job.created_by)
    result = contents.validate_stored(session, owner, target.variant, content.content_type)
    blocking = sorted({i.rule for i in result.issues if i.level == "block"})
    if blocking:
        problems.append(
            Problem("VALIDATION_FAILED", "Validation failed: " + ", ".join(blocking), {"rules": blocking})
        )
    missing: list[str] = []
    for m in target.variant.media:
        try:
            path = media.resolve(data_dir, m.material.file_path or "")
            readable = path.is_file()
        except ApiError:
            readable = False
        if not readable:
            missing.append(m.material.title)
    if missing:
        problems.append(
            Problem("MEDIA_MISSING", "Media file missing: " + ", ".join(missing), {"titles": missing})
        )
    return problems


def _duplicate(session: Session, target: PublishTarget) -> bool:
    """Same account, same payload, published in the last 30 days (docs/05 §3)."""
    since = utcnow() - DUPLICATE_WINDOW
    return (
        session.scalar(
            select(PublishTarget.id)
            .where(
                PublishTarget.account_id == target.account_id,
                PublishTarget.payload_sha256 == target.payload_sha256,
                PublishTarget.state == "success",
                PublishTarget.published_at >= since,
                PublishTarget.id != target.id,
            )
            .limit(1)
        )
        is not None
    )


# --- worker side: dispatch -----------------------------------------------------------------------


@dataclass(frozen=True)
class Ticket:
    """Everything a flow needs to call the channel, read in one short transaction."""

    target_id: uuid.UUID
    attempts: int
    channel_id: uuid.UUID
    channel_kind: str
    platform: str
    content_type: str
    payload: dict[str, Any]
    handle: str | None
    account_handle: str | None
    remote_account_id: str | None
    channel_config: dict[str, Any]
    channel_secrets: dict[str, Any] = field(default_factory=dict, repr=False)
    credentials: dict[str, Any] = field(default_factory=dict, repr=False)
    media_paths: dict[str, str] = field(default_factory=dict)
    data_dir: str | None = None
    started_at: datetime | None = None
    external_id: str | None = None


def _media_paths(session: Session, payload: dict[str, Any], data_dir: Path | None) -> dict[str, str]:
    if data_dir is None:
        return {}
    raw_media = payload.get("media")
    if not isinstance(raw_media, list) or not raw_media:
        return {}
    paths: dict[str, str] = {}
    for entry in raw_media:
        if not isinstance(entry, dict):
            continue
        raw_mid = entry.get("material_id")
        if not isinstance(raw_mid, str) or not raw_mid:
            continue
        try:
            mid = uuid.UUID(raw_mid)
        except ValueError:
            continue
        material = session.get(Material, mid)
        if material is None or not material.file_path:
            continue
        try:
            resolved = media.resolve(data_dir, material.file_path)
        except ApiError:
            continue
        paths[raw_mid] = str(resolved)
    return paths


def _submit_started_at(target: PublishTarget) -> datetime | None:
    if target.confirmed_at is not None:
        return _aware(target.confirmed_at)
    for entry in reversed(target.logs):
        if isinstance(entry, dict) and entry.get("event") == "confirmed" and isinstance(entry.get("at"), str):
            try:
                return _aware(datetime.fromisoformat(entry["at"]))
            except ValueError:
                pass
    return _aware(target.updated_at or target.created_at)


def _ticket(
    session: Session,
    target: PublishTarget,
    *,
    cipher: Cipher | None = None,
    data_dir: Path | None = None,
) -> Ticket:
    assert target.channel is not None and target.payload is not None
    remote = session.scalar(
        select(AccountChannel.remote_account_id).where(
            AccountChannel.account_id == target.account_id, AccountChannel.channel_id == target.channel.id
        )
    )
    channel_secrets = channel_service.decrypt_channel_secrets(cipher, target.channel.config_enc)
    creds = account_service.decrypt_credentials(session, cipher, target.account_id)
    payload_copy = dict(target.payload)
    return Ticket(
        target_id=target.id,
        attempts=target.attempts,
        channel_id=target.channel.id,
        channel_kind=target.channel.kind,
        platform=target.variant.platform_code,
        content_type=target.variant.content.content_type,
        payload=payload_copy,
        handle=target.handle,
        account_handle=target.account.handle,
        remote_account_id=remote,
        channel_config=dict(target.channel.config_public),
        channel_secrets=channel_secrets,
        credentials=creds,
        media_paths=_media_paths(session, payload_copy, data_dir),
        data_dir=str(data_dir) if data_dir is not None else None,
        started_at=_submit_started_at(target),
        external_id=target.external_id,
    )


def _set_error(target: PublishTarget, problem: Problem | None) -> None:
    target.error = problem.message if problem else None
    target.error_code = problem.code if problem else None
    target.error_params = dict(problem.params) if problem else None


def _fail(
    target: PublishTarget,
    *problems: Problem,
    record_audit: bool = True,
    via: str | None = None,
    ip: str | None = None,
) -> None:
    """Failed, for the first reason; every reason is kept in ``error_params.problems``."""
    first = problems[0]
    if len(problems) > 1:
        first = Problem(
            first.code,
            "; ".join(p.message for p in problems),
            {**first.params, "problems": [{"code": p.code, "params": p.params} for p in problems]},
        )
    target.state = "failed"
    _set_error(target, first)
    _log(target, "failed", {"code": first.code, "message": first.message})
    refresh_job(target.job)
    session = object_session(target)
    if session is not None:
        webhooks.emit_publish_event(session, "publish.failed", target)
        if record_audit:
            meta: dict[str, Any] = {"job_id": str(target.job_id), "error_code": first.code}
            if via is not None:
                meta["via"] = via
            audit.record(
                session,
                None,
                "publish.failed",
                target_type="publish_target",
                target_id=target.id,
                ip=ip,
                **meta,
            )


def start_dispatch(
    db: Database,
    target_id: uuid.UUID,
    attempts: int,
    data_dir: Path,
    *,
    cipher: Cipher | None = None,
) -> Ticket | None:
    """pending → (checks) → filling, freezing the payload. None when there is nothing to do: the attempt
    is stale, the target moved on, or its variant waits for review."""
    with db.session() as session:
        target = _load(session, target_id)
        if target is None or target.attempts != attempts:
            return None
        if target.state == "filling" and target.payload is not None:
            try:
                return _ticket(session, target, cipher=cipher, data_dir=data_dir)
            except (
                channel_service.ChannelSecretDecryptError,
                account_service.CredentialDecryptError,
            ) as error:
                _clear_prefill(target)
                _fail(target, Problem("ENCRYPTION_KEY_MISMATCH", str(error)))
                session.commit()
                return None
        if target.state != "pending":
            return None
        variant = target.variant
        if variant.status != "approved" or variant.version != target.variant_version:
            _log(target, "waiting_for_review")
            session.commit()
            return None
        problems = _preflight(session, target, data_dir)
        if not problems:
            target.payload = build_payload(session, target)
            target.payload_sha256 = payload_hash(target.payload, target.account_id)
            if _duplicate(session, target):
                problems.append(
                    Problem(
                        "DUPLICATE_POST",
                        "Already published to this account in the last 30 days",
                        {"days": 30},
                    )
                )
        if problems:
            _clear_prefill(target)
            _fail(target, *problems)
            session.commit()
            return None
        target.state = "filling"
        _log(target, "filling")
        refresh_job(target.job)
        try:
            ticket = _ticket(session, target, cipher=cipher, data_dir=data_dir)
        except (
            channel_service.ChannelSecretDecryptError,
            account_service.CredentialDecryptError,
        ) as error:
            _clear_prefill(target)
            _fail(target, Problem("ENCRYPTION_KEY_MISMATCH", str(error)))
            session.commit()
            return None
        session.commit()
        return ticket


def finish_dispatch(
    db: Database,
    target_id: uuid.UUID,
    attempts: int,
    *,
    state: str,
    handle: str | None,
    filled_url: str | None,
) -> bool:
    """Record the channel's fill. False when the target moved on meanwhile (cancelled, or its variant
    changed): the caller then withdraws the fill from the channel."""
    with db.session() as session:
        target = _load(session, target_id)
        if target is None or target.attempts != attempts or target.state != "filling":
            return False
        target.handle = handle
        target.filled_url = filled_url[:MAX_URL] if filled_url else None
        if state in ("ready", "awaiting_manual"):
            target.state = state
        if (
            state == "filling"
            and handle
            and target.channel is not None
            and target.channel.kind == "extension"
        ):
            _queue_extension_task(session, target, handle)
        _log(target, state)
        refresh_job(target.job)
        # If a scheduled auto_submit target finished filling at or after its due time, verify all
        # safety gates right now and advance to submitting (never bypassing LATE_GRACE or risk gates).
        auto_submitted = False
        if state == "ready" and target.auto_submit and target.scheduled_at is not None:
            scheduled = _aware(target.scheduled_at)
            if scheduled is not None and scheduled <= utcnow():
                auto_submitted = _attempt_due_auto_submit(session, target)
        if state in ("ready", "awaiting_manual") and not auto_submitted:
            webhooks.emit_publish_event(session, "publish.ready", target)
        session.commit()
        return True


def _queue_extension_task(session: Session, target: PublishTarget, handle: str) -> None:
    """The extension channel's fill(): a task the extension claims, with what it may fill."""
    assert target.channel is not None and target.payload is not None
    capability = get_platform(target.variant.platform_code)
    # Per content type: the same platform's 图文 and video pages fill differently (docs/02 §4).
    rules = capability.rules(target.payload["content_type"]) if capability else None
    scheduled = _aware(target.scheduled_at)
    session.add(
        ExtensionTask(
            id=uuid.UUID(handle),
            channel_id=target.channel.id,
            target_id=target.id,
            platform_code=target.variant.platform_code,
            payload={
                **target.payload,
                "fields": sorted(rules.extension_fills) if rules else [],
                "scheduled_at": scheduled.isoformat() if scheduled is not None else None,
            },
        )
    )


def extension_filled(
    session: Session,
    target: PublishTarget,
    *,
    unfilled: list[str],
    tab_url: str | None,
    ip: str | None = None,
) -> None:
    """The page is filled in the person's browser: they check it and publish there themselves."""
    if target.state != "filling":
        return
    target.state = "awaiting_manual"
    target.filled_url = tab_url
    _log(target, "awaiting_manual", {"unfilled": unfilled} if unfilled else None)
    refresh_job(target.job)
    webhooks.emit_publish_event(session, "publish.ready", target)
    meta: dict[str, Any] = {"job_id": str(target.job_id), "via": "extension"}
    if unfilled:
        meta["unfilled"] = list(unfilled)
    audit.record(
        session,
        None,
        "publish.filled",
        target_type="publish_target",
        target_id=target.id,
        ip=ip,
        **meta,
    )


def extension_failed(
    session: Session, target: PublishTarget, *, error: str | None, ip: str | None = None
) -> None:
    """The extension could not fill the page, or never came for the task (offline)."""
    if target.state != "filling":
        return
    _clear_prefill(target)
    if error is None:
        _fail(target, Problem("EXTENSION_OFFLINE", "The browser extension did not pick up the task in time"))
    else:
        _fail(
            target,
            Problem(
                "PREFILL_FAILED", f"The browser extension could not fill the page: {error}", {"error": error}
            ),
            via="extension",
            ip=ip,
        )


def extension_published(
    session: Session, target: PublishTarget, *, post_url: str, ip: str | None = None
) -> None:
    """The person published on the platform and the extension saw the new post's URL (docs/05 §5.2)."""
    if target.state not in ("filling", "awaiting_manual"):
        return
    _succeed(session, target, post_url, None, utcnow())
    audit.record(
        session,
        None,
        "publish.link_captured",
        target_type="publish_target",
        target_id=target.id,
        ip=ip,
        job_id=str(target.job_id),
        via="extension",
    )


def note_dispatch_error(
    db: Database, target_id: uuid.UUID, attempts: int, error: str, *, final: bool
) -> None:
    with db.session() as session:
        target = _load(session, target_id)
        if target is None or target.attempts != attempts or target.state not in ("pending", "filling"):
            return
        if final:
            _clear_prefill(target)
            _fail(
                target,
                Problem("PREFILL_FAILED", f"The channel could not prefill: {error}", {"error": error}),
            )
        else:
            _log(target, "fill_error", error[:500])
        session.commit()


def fail_dispatch(db: Database, target_id: uuid.UUID, attempts: int, problem: Problem) -> None:
    with db.session() as session:
        target = _load(session, target_id)
        if target is None or target.attempts != attempts or target.state not in ("pending", "filling"):
            return
        _clear_prefill(target)
        _fail(target, problem)
        session.commit()


# --- the human gate: confirm ---------------------------------------------------------------------


@dataclass(frozen=True)
class Confirmed:
    target: PublishTarget
    stale: bool  # the content changed since it was prefilled: back to pending, nothing submitted


def _check_gate(actor: Actor, risk: str, confirmed: bool) -> None:
    """docs/08 §4: people may submit anything; a token only when its owner opted it in, never for a
    high-risk platform, and only with an explicit ``confirmed: true``."""
    if not actor.can("publish"):
        raise forbidden("This needs the 'publish' scope")
    if actor.is_human:
        return
    if risk == "high":
        raise ApiError(
            403, "HIGH_RISK_REQUIRES_UI", "This platform can only be submitted by a person in the UI"
        )
    if not actor.allow_agent_submit:
        raise ApiError(403, "CONFIRM_REQUIRED", "A person must confirm this in Banyan (agent submit is off)")
    if not confirmed:
        raise ApiError(422, "CONFIRM_REQUIRED", "Send confirmed: true once the person has agreed")


def _submit(session: Session, target: PublishTarget, user_id: uuid.UUID, via: str) -> None:
    target.state = "submitting"
    target.confirmed_by = user_id
    target.confirmed_at = utcnow()
    target.confirmed_via = via
    _log(target, "confirmed", {"via": via})
    refresh_job(target.job)
    jobs.enqueue(
        session,
        "publish.submit",
        {"target_id": str(target.id), "attempts": target.attempts},
        idempotency_key=f"publish.submit:{target.id}:{target.attempts}",
    )


def _still_current(session: Session, target: PublishTarget) -> bool:
    """The variant is the approved version that was prefilled, and it still renders the same."""
    variant = target.variant
    if variant.status != "approved" or variant.version != target.variant_version or target.payload is None:
        return False
    return payload_hash(build_payload(session, target), target.account_id) == target.payload_sha256


def confirm_target(
    session: Session, actor: Actor, target_id: uuid.UUID, *, confirmed: bool = False, ip: str | None = None
) -> Confirmed:
    target = get_target(session, actor, target_id, lock=True)
    capability = get_platform(target.variant.platform_code)
    risk = capability.risk_level if capability else "high"
    _check_gate(actor, risk, confirmed)
    if target.channel is not None and target.channel.kind in SUBMITTING_CHANNELS and risk == "high":
        raise _refuse(
            "CHANNEL_NOT_ALLOWED",
            "This platform can only use the manual channel or the extension",
            target.variant.platform_code,
        )
    if target.state != "ready":
        raise _invalid_state(target, "ready")
    if not _still_current(session, target):
        _redispatch(session, target, "stale_payload")
        refresh_job(target.job)
        return Confirmed(target, stale=True)
    via = "ui" if actor.is_human else actor.via
    _submit(session, target, actor.user_id, via)
    audit.record(
        session,
        actor,
        "publish.confirm",
        target_type="publish_target",
        target_id=target.id,
        ip=ip,
        job_id=str(target.job_id),
        platform=target.variant.platform_code,
        # Visible on the overview: an agent submitted to a medium-risk platform (docs/08 §4).
        agent_direct=not actor.is_human and risk == "medium",
    )
    return Confirmed(target, stale=False)


def confirm_job(
    session: Session,
    actor: Actor,
    job_id: uuid.UUID,
    target_ids: Iterable[uuid.UUID],
    *,
    confirmed: bool = False,
    ip: str | None = None,
) -> list[Confirmed]:
    """Batch confirm: low and medium risk only; high-risk targets are confirmed one by one."""
    job = get_job(session, actor, job_id)
    _lock_targets(session, job)
    wanted = set(target_ids)
    chosen = [t for t in job.targets if t.id in wanted]
    if len(chosen) != len(wanted):
        raise ApiError(422, "UNKNOWN_TARGET", "Some targets are not in this job")
    for target in chosen:
        capability = get_platform(target.variant.platform_code)
        if capability is None or capability.risk_level == "high":
            raise ApiError(
                422,
                "HIGH_RISK_REQUIRES_INDIVIDUAL",
                "High-risk platforms are confirmed one at a time",
                {"target_id": str(target.id)},
            )
    return [confirm_target(session, actor, t.id, confirmed=confirmed, ip=ip) for t in chosen]


# --- worker side: submit -------------------------------------------------------------------------


def start_submit(
    db: Database,
    target_id: uuid.UUID,
    attempts: int,
    *,
    data_dir: Path | None = None,
    cipher: Cipher | None = None,
) -> Ticket | None:
    with db.session() as session:
        target = _load(session, target_id)
        if target is None or target.attempts != attempts or target.state != "submitting":
            return None
        capability = get_platform(target.variant.platform_code)
        if (
            target.channel is not None
            and target.channel.kind in SUBMITTING_CHANNELS
            and (capability is None or capability.risk_level == "high")
        ):
            _fail(
                target,
                Problem(
                    "CHANNEL_NOT_ALLOWED",
                    "This platform can only use the manual channel or the extension",
                    {"platform": target.variant.platform_code},
                ),
            )
            session.commit()
            return None
        try:
            return _ticket(session, target, cipher=cipher, data_dir=data_dir)
        except (
            channel_service.ChannelSecretDecryptError,
            account_service.CredentialDecryptError,
        ) as error:
            _fail(target, Problem("ENCRYPTION_KEY_MISMATCH", str(error)))
            session.commit()
            return None


def _succeed(
    session: Session,
    target: PublishTarget,
    post_url: str | None,
    external_id: str | None,
    published_at: datetime,
) -> None:
    target.state = "success"
    target.post_url = post_url
    target.external_id = external_id
    target.published_at = published_at
    _set_error(target, None)
    _log(target, "success", post_url)
    content: Content = target.variant.content
    if content.published_at is None:
        content.published_at = published_at
        ideas.mark_done_for(session, content)  # the idea it was written from is done (docs/07 §7)
    if content.status == "draft":
        content.status = "published"
    refresh_job(target.job)
    webhooks.emit_publish_event(session, "publish.success", target)
    collection_service.schedule_post_collection_windows(session, target)


def finish_submit(
    db: Database,
    target_id: uuid.UUID,
    attempts: int,
    *,
    state: str,
    post_url: str | None = None,
    external_id: str | None = None,
    published_at: datetime | None = None,
    error: str | None = None,
    error_code: str | None = None,
    error_params: dict[str, Any] | None = None,
) -> None:
    with db.session() as session:
        target = _load(session, target_id)
        if target is None or target.attempts != attempts or target.state != "submitting":
            return
        if state == "success":
            _succeed(
                session,
                target,
                (post_url or "")[:MAX_URL] or None,
                external_id,
                _aware(published_at) or utcnow(),
            )
            audit.record(
                session,
                None,
                "publish.success",
                target_type="publish_target",
                target_id=target.id,
                job_id=str(target.job_id),
            )
        elif state == "failed":
            code = error_code or "CHANNEL_REFUSED"
            message = error or "The channel refused the post"
            params = error_params if error_params is not None else ({"error": error} if error else {})
            if code == "AUTH_EXPIRED" and target.account.status == "active":
                # docs/05 §9: auth failure moves the account to expiring so the user sees it.
                target.account.status = "expiring"
            _fail(target, Problem(code, message, params))
        elif state == "unknown":
            if post_url:
                target.post_url = post_url[:MAX_URL]
            if external_id:
                target.external_id = external_id
            if published_at is not None:
                target.published_at = _aware(published_at)
            code = error_code or "OUTCOME_UNKNOWN"
            message = error or "The channel could not confirm whether the post was published"
            params = dict(error_params) if error_params is not None else {"cause": "uncertain"}
            if "cause" not in params:
                params["cause"] = "uncertain"
            _to_unknown(session, target, Problem(code, message, params))
        else:
            # Non-terminal or unexpected answer: never auto-retry, hand to reconciliation / human.
            _to_unknown(
                session,
                target,
                Problem(
                    "OUTCOME_UNKNOWN",
                    "The channel accepted the post but did not say whether it was published",
                    {"cause": "no_answer"},
                ),
            )
        session.commit()


def _enqueue_reconcile(session: Session, target: PublishTarget, *, round_num: int) -> None:
    if round_num < 1 or round_num > MAX_RECONCILE_ROUNDS:
        return
    if target.channel is None or target.channel.kind not in SUBMITTING_CHANNELS:
        return
    delay = RECONCILE_DELAYS[round_num - 1]
    jobs.enqueue(
        session,
        "publish.reconcile",
        {"target_id": str(target.id), "attempts": target.attempts, "round": round_num},
        idempotency_key=f"publish.reconcile:{target.id}:{target.attempts}:{round_num}",
        run_after=utcnow() + delay,
    )


def _to_unknown(session: Session, target: PublishTarget, problem: Problem) -> None:
    target.state = "unknown"
    _set_error(target, problem)
    _log(target, "unknown", {"code": problem.code, "message": problem.message})
    refresh_job(target.job)
    webhooks.emit_publish_event(session, "publish.unknown", target)
    meta: dict[str, Any] = {"job_id": str(target.job_id)}
    if cause := problem.params.get("cause"):
        meta["cause"] = cause
    audit.record(
        session,
        None,
        "publish.unknown",
        target_type="publish_target",
        target_id=target.id,
        **meta,
    )
    if "publish.reconcile" in jobs.REGISTRY:
        _enqueue_reconcile(session, target, round_num=1)


def submit_unknown(
    db: Database, target_id: uuid.UUID, attempts: int, message: str, *, cause: str = "broken_off"
) -> None:
    """Never retried: the platform may already have the post (docs/05 §4). ``cause`` is
    ``timeout`` / ``broken_off`` / ``worker_stopped``."""
    with db.session() as session:
        target = _load(session, target_id)
        if target is None or target.attempts != attempts or target.state != "submitting":
            return
        _to_unknown(session, target, Problem("OUTCOME_UNKNOWN", message, {"cause": cause}))
        session.commit()


# --- worker & REST side: unknown reconciliation (docs/03 §5.4, docs/05 §5.4) ---------------------


def start_reconcile(
    db: Database,
    target_id: uuid.UUID,
    attempts: int,
    *,
    data_dir: Path | None = None,
    cipher: Cipher | None = None,
) -> Ticket | None:
    """Read an ``unknown`` target's ticket in a short read-only session before calling ``reconcile()``."""
    with db.read_session() as session:
        target = session.get(PublishTarget, target_id)
        if (
            target is None
            or target.attempts != attempts
            or target.state != "unknown"
            or target.channel is None
            or target.payload is None
        ):
            return None
        return _ticket(session, target, cipher=cipher, data_dir=data_dir)


def prepare_reconcile_now(
    db: Database,
    actor: Actor,
    target_id: uuid.UUID,
    *,
    data_dir: Path | None = None,
    cipher: Cipher | None = None,
) -> Ticket:
    """Authorize owner and build a reconciliation ticket for ``POST /publish-targets/{id}/reconcile``."""
    with db.read_session() as session:
        target = get_target(session, actor, target_id)
        if target.state != "unknown":
            raise _invalid_state(target, "unknown")
        if target.channel is None or target.payload is None:
            raise ApiError(422, "CHANNEL_UNAVAILABLE", "Target has no channel or frozen payload to reconcile")
        try:
            return _ticket(session, target, cipher=cipher, data_dir=data_dir)
        except (
            channel_service.ChannelSecretDecryptError,
            account_service.CredentialDecryptError,
        ) as error:
            raise ApiError(500, "ENCRYPTION_KEY_MISMATCH", str(error)) from error


def finish_reconcile(
    db: Database,
    target_id: uuid.UUID,
    attempts: int | None,
    *,
    reconcile_state: str,
    post_url: str | None = None,
    external_id: str | None = None,
    published_at: datetime | None = None,
    error: str | None = None,
    round_num: int | None = None,
    schedule_next: bool = False,
    audit_actor: Actor | None = None,
    audit_ip: str | None = None,
) -> PublishTarget | None:
    """Apply reconciliation outcome in a short write session.

    Only ``published`` transitions ``unknown`` → ``success``. ``not_found`` and ``still_unknown``
    record a log entry and keep ``unknown`` for human ``resolve`` — NEVER auto-failing or re-submitting.
    """
    with db.session() as session:
        target = _load(session, target_id)
        if target is None:
            return None
        if target.state != "unknown" or (attempts is not None and target.attempts != attempts):
            # Eager-load relationships for caller response if needed.
            _ = (target.variant, target.account, target.channel, target.job)
            return target

        detail: dict[str, Any] = {"state": reconcile_state}
        if round_num is not None:
            detail["round"] = round_num
        if error:
            detail["error"] = error[:300]
        _log(target, "reconcile", detail)

        if reconcile_state == "published":
            final_url = (post_url or "")[:MAX_URL] or target.post_url
            final_ext = external_id or target.external_id
            final_at = _aware(published_at) or _aware(target.published_at) or utcnow()
            _succeed(session, target, final_url, final_ext, final_at)
            audit.record(
                session,
                audit_actor,
                "publish.success",
                target_type="publish_target",
                target_id=target.id,
                ip=audit_ip,
                job_id=str(target.job_id),
                via="reconcile",
            )
        else:
            # Stay unknown; schedule next bounded round only for channels that support reconciliation.
            if (
                schedule_next
                and round_num is not None
                and round_num < MAX_RECONCILE_ROUNDS
                and target.channel is not None
                and target.channel.kind == "api"
                and "publish.reconcile" in jobs.REGISTRY
            ):
                _enqueue_reconcile(session, target, round_num=round_num + 1)

        _ = (target.variant, target.account, target.channel, target.job)
        session.commit()
        return target


# --- worker side: scheduled time -----------------------------------------------------------------


def _attempt_due_auto_submit(session: Session, target: PublishTarget) -> bool:
    """Verify every due-time auto-submit safety gate and advance ``ready`` → ``submitting`` if clean.

    Returns True when the target was submitted; False when held back (or voided on miss/stale edit).
    """
    scheduled = _aware(target.scheduled_at)
    late = scheduled is not None and utcnow() - scheduled > LATE_GRACE
    creator = target.job.created_by
    still_current = _still_current(session, target) if target.auto_submit else False
    user = session.get(User, creator) if target.auto_submit else None
    capability = get_platform(target.variant.platform_code) if target.auto_submit else None
    can_auto_submit = (
        target.state == "ready"
        and target.auto_submit
        and not late
        and user is not None
        and user.status == "active"
        and capability is not None
        and capability.risk_level == "low"
        and target.channel is not None
        and target.channel.enabled
        and target.channel.health_status != "down"
        and target.channel.kind in SUBMITTING_CHANNELS
        and target.account.deleted_at is None
        and target.account.status not in ("expired", "disabled")
        and target.variant.content.deleted_at is None
        and target.variant.agent_modified_at is None
        and still_current
    )
    if can_auto_submit:
        _submit(session, target, creator, "ui")
        audit.record(
            session,
            _owner_actor(session, creator),
            "publish.auto_submit",
            target_type="publish_target",
            target_id=target.id,
            job_id=str(target.job_id),
            platform=target.variant.platform_code,
            trigger="schedule",
        )
        return True
    if target.auto_submit and (
        late
        or not still_current
        or target.variant.agent_modified_at is not None
        or target.variant.content.deleted_at is not None
    ):
        # Missed schedules, stale payloads, or unreviewed edits void standing auto-submit (docs/05 §6).
        target.auto_submit = False
    _log(target, "missed" if late else "due")
    refresh_job(target.job)
    return False


def fire_schedule(db: Database, target_id: uuid.UUID, attempts: int) -> None:
    """The scheduled time arrived. Only a target a person opted into auto-submit is submitted, only if
    it is on time, and only if it is still exactly what was approved (docs/05 §6). Missed times are
    never made up for."""
    with db.session() as session:
        target = _load(session, target_id)
        if (
            target is None
            or target.attempts != attempts
            or target.state in (*TERMINAL, "submitting", "unknown")
        ):
            return
        scheduled = _aware(target.scheduled_at)
        late = scheduled is not None and utcnow() - scheduled > LATE_GRACE
        if target.state in ("pending", "filling"):
            # Fill has not reached ``ready`` yet: void auto_submit only on late/stale/agent-edited,
            # otherwise preserve it so ``finish_dispatch`` can re-verify gates once fill() completes.
            variant = target.variant
            if target.auto_submit and (
                late
                or variant.status != "approved"
                or variant.version != target.variant_version
                or variant.agent_modified_at is not None
                or variant.content.deleted_at is not None
            ):
                target.auto_submit = False
            _log(target, "missed" if late else "due")
            refresh_job(target.job)
        else:
            _attempt_due_auto_submit(session, target)
        session.commit()


# --- people: cancel, retry, manual-done, resolve, reschedule -------------------------------------


def cancel_target(
    session: Session, actor: Actor, target_id: uuid.UUID, *, ip: str | None = None
) -> PublishTarget:
    target = get_target(session, actor, target_id, lock=True)
    _cancel(session, actor, target, ip)
    return target


def _cancel(session: Session, actor: Actor, target: PublishTarget, ip: str | None) -> None:
    if target.state == "cancelled":
        return
    if target.state not in CANCELLABLE:
        raise _invalid_state(target, "a state before submitting")
    _enqueue_cancel(session, target)
    target.state = "cancelled"
    _log(target, "cancelled")
    refresh_job(target.job)
    audit.record(
        session,
        actor,
        "publish.cancel",
        target_type="publish_target",
        target_id=target.id,
        ip=ip,
        job_id=str(target.job_id),
    )


def cancel_job(session: Session, actor: Actor, job_id: uuid.UUID, *, ip: str | None = None) -> PublishJob:
    """Cancels every target that can still be cancelled; submitting and unknown ones are left alone."""
    job = get_job(session, actor, job_id)
    _lock_targets(session, job)
    for target in job.targets:
        if target.state in CANCELLABLE:
            _cancel(session, actor, target, ip)
    return job


def retry_target(
    session: Session, actor: Actor, target_id: uuid.UUID, *, ip: str | None = None
) -> PublishTarget:
    target = get_target(session, actor, target_id, lock=True)
    if target.state != "failed":
        raise _invalid_state(target, "failed")
    retries = sum(1 for entry in target.logs if entry.get("event") == "retry")
    if retries >= MAX_RETRIES:
        raise ApiError(409, "RETRY_LIMIT", f"Retried {MAX_RETRIES} times already; create a new publish job")
    _redispatch(session, target, "retry")
    refresh_job(target.job)
    audit.record(
        session,
        actor,
        "publish.retry",
        target_type="publish_target",
        target_id=target.id,
        ip=ip,
        job_id=str(target.job_id),
    )
    return target


def _check_url(post_url: str) -> str:
    url = post_url.strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc or len(url) > MAX_URL:
        raise ApiError(422, "INVALID_POST_URL", "Paste the post's link (http or https)")
    return url


def _published_time(value: datetime | None) -> datetime:
    when = _aware(value) or utcnow()
    if when > utcnow() + timedelta(minutes=5):
        raise ApiError(422, "PUBLISHED_IN_FUTURE", "The publish time cannot be in the future")
    return when


def manual_done(
    session: Session,
    actor: Actor,
    target_id: uuid.UUID,
    *,
    post_url: str,
    published_at: datetime | None = None,
    ip: str | None = None,
) -> PublishTarget:
    """ "I published it": only the person who did can say so (docs/08 §4.1)."""
    if not actor.is_human:
        raise human_only()
    target = get_target(session, actor, target_id, lock=True)
    if target.state != "awaiting_manual":
        raise _invalid_state(target, "awaiting_manual")
    _succeed(session, target, _check_url(post_url), None, _published_time(published_at))
    target.confirmed_by, target.confirmed_at, target.confirmed_via = actor.user_id, utcnow(), "ui"
    audit.record(
        session,
        actor,
        "publish.manual_done",
        target_type="publish_target",
        target_id=target.id,
        ip=ip,
        job_id=str(target.job_id),
    )
    return target


def resolve_target(
    session: Session,
    actor: Actor,
    target_id: uuid.UUID,
    *,
    outcome: str,
    post_url: str | None = None,
    published_at: datetime | None = None,
    ip: str | None = None,
) -> PublishTarget:
    """A person checked the platform for an ``unknown`` target. Marking it wrongly causes a double
    post, so tokens never can (docs/08 §4.1)."""
    if not actor.is_human:
        raise human_only()
    target = get_target(session, actor, target_id, lock=True)
    if target.state != "unknown":
        raise _invalid_state(target, "unknown")
    if outcome == "success":
        if not post_url:
            raise ApiError(422, "INVALID_POST_URL", "Paste the post's link")
        _succeed(session, target, _check_url(post_url), None, _published_time(published_at))
    elif outcome == "failed":
        _fail(target, Problem("NOT_PUBLISHED", "A person checked: it was not published"), record_audit=False)
    else:
        raise ApiError(422, "INVALID_OUTCOME", "outcome is 'success' or 'failed'")
    audit.record(
        session,
        actor,
        "publish.resolve",
        target_type="publish_target",
        target_id=target.id,
        ip=ip,
        job_id=str(target.job_id),
        outcome=outcome,
    )
    return target


def _reschedule(
    session: Session, target: PublishTarget, when: datetime | None, *, clear_auto_submit: bool = False
) -> None:
    if target.state != "pending":
        raise _invalid_state(target, "pending (not yet prefilled)")
    target.scheduled_at = when
    if when is None or clear_auto_submit:
        # Auto-submit belongs to a human-chosen time; unscheduling or token rescheduling voids it.
        target.auto_submit = False
    target.attempts += 1
    _log(target, "rescheduled", when.isoformat() if when else None)
    _enqueue_dispatch(session, target)


def _future(when: datetime | None) -> datetime | None:
    when = _aware(when)
    now = utcnow()
    if when is not None and when < now - timedelta(minutes=1):
        raise ApiError(422, "SCHEDULE_IN_PAST", "The scheduled time has already passed")
    return when if when is not None and when > now else None


def reschedule_target(
    session: Session,
    actor: Actor,
    target_id: uuid.UUID,
    scheduled_at: datetime | None = None,
    *,
    has_scheduled_at: bool = True,
    auto_submit: bool | None = None,
    has_auto_submit: bool = False,
    ip: str | None = None,
) -> PublishTarget:
    if not has_scheduled_at and not has_auto_submit:
        raise ApiError(422, "INVALID_REQUEST", "Provide scheduled_at or auto_submit")
    if has_auto_submit and auto_submit is None:
        raise ApiError(422, "INVALID_REQUEST", "auto_submit must be true or false")
    if has_auto_submit and not actor.is_human:
        raise human_only()
    target = get_target(session, actor, target_id, lock=True)
    if target.state != "pending":
        raise _invalid_state(target, "pending (not yet prefilled)")
    effective_when = _future(scheduled_at) if has_scheduled_at else _aware(target.scheduled_at)
    if has_auto_submit and auto_submit is True:
        if (
            target.variant.status != "approved"
            or target.variant.version != target.variant_version
            or target.variant.agent_modified_at is not None
        ):
            raise _refuse(
                "VALIDATION_FAILED",
                "Approve the latest variant before turning on auto-submit",
                target.variant.platform_code,
            )
        capability = get_platform(target.variant.platform_code)
        risk = capability.risk_level if capability else "high"
        channel_kind = target.channel.kind if target.channel is not None else None
        future_when = effective_when if effective_when is not None and effective_when > utcnow() else None
        _check_auto_submit(actor, risk, channel_kind, future_when, target.variant.platform_code)
    if has_scheduled_at:
        _reschedule(session, target, effective_when, clear_auto_submit=not actor.is_human)
        if len(target.job.targets) == 1:
            target.job.scheduled_at = effective_when
    if has_auto_submit:
        assert auto_submit is not None
        if target.auto_submit != auto_submit:
            target.auto_submit = auto_submit
            _log(target, "auto_submit_updated", {"auto_submit": auto_submit})
    refresh_job(target.job)
    audit.record(
        session,
        actor,
        "publish.reschedule",
        target_type="publish_target",
        target_id=target.id,
        ip=ip,
        job_id=str(target.job_id),
        scheduled_at=target.scheduled_at.isoformat() if target.scheduled_at else None,
        auto_submit=target.auto_submit,
    )
    return target


def reschedule_job(
    session: Session, actor: Actor, job_id: uuid.UUID, scheduled_at: datetime | None, *, ip: str | None = None
) -> PublishJob:
    """Moves every target that has not started prefilling; the others keep their time."""
    job = get_job(session, actor, job_id)
    _lock_targets(session, job)
    pending = [t for t in job.targets if t.state == "pending"]
    if not pending:
        raise ApiError(
            409, "INVALID_STATE", "No pending targets to reschedule; prefilling has already started"
        )
    when = _future(scheduled_at)
    job.scheduled_at = when
    for target in pending:
        _reschedule(session, target, when, clear_auto_submit=not actor.is_human)
    refresh_job(job)
    audit.record(
        session,
        actor,
        "publish.reschedule",
        target_type="publish_job",
        target_id=job.id,
        ip=ip,
        job_id=str(job.id),
        scheduled_at=when.isoformat() if when else None,
        moved_targets=len(pending),
    )
    return job
