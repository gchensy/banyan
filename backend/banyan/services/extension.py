"""The browser-extension channel, server side (docs/05 §5.2): pairing, the extension's credential,
and the tasks it claims, fills and reports.

The extension fills a platform's publish page in the person's own browser and never submits, so a
task ends in ``filled`` (the target waits for the person: ``awaiting_manual``) and, when the
platform navigates to the new post, ``published`` (the target succeeds with that link). Its
credential can do nothing else: claim this channel's tasks, fetch their media, report on them.

Pairing secrets and the credential are stored as SHA-256 hashes in ``channels.config_public``;
neither is ever returned again after it is shown once.
"""

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import ColumnElement, and_, or_, select, update
from sqlalchemy.orm import Session

from .. import audit, media
from ..actors import Actor
from ..clock import utcnow
from ..db.base import Database
from ..errors import ApiError, forbidden, human_only, not_found, unauthenticated
from ..ids import new_id
from ..models import Channel, ExtensionTask, Material, PublishTarget
from . import publishing

CREDENTIAL_PREFIX = "banyan_ext_"
PAIRING_TTL = timedelta(minutes=15)
CLAIM_BATCH = 5  # new tasks handed out per poll
MAX_OPEN = 20  # claimed, unreported tasks sent again per poll
OFFLINE_AFTER = timedelta(minutes=2)  # health: no claim for this long → down (docs/05 §5.2)
# A queued task fails when its extension has not been seen for this long (docs/05 §9); a claimed one,
# open in a tab, gets longer: a restarted browser picks it up again.
UNCLAIMED_AFTER = timedelta(minutes=10)
ABANDONED_AFTER = timedelta(hours=1)
MAX_URL = 1000


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _pairing_code() -> str:
    """Short enough to type, e.g. ``K7QM-2XPA``; no 0/O/1/I to misread."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    raw = "".join(secrets.choice(alphabet) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def _normalise_code(code: str) -> str:
    return code.strip().upper().replace(" ", "")


# --- pairing (people) ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Pairing:
    code: str
    expires_at: datetime


def new_pairing_code(session: Session, actor: Actor, channel: Channel, *, ip: str | None = None) -> Pairing:
    """A one-time code for the extension (docs/08 §4.1: pairing is a person's act). The channel's
    current credential keeps working until a new pairing completes."""
    if not actor.is_human:
        raise human_only()
    if channel.kind != "extension":
        raise ApiError(422, "NOT_EXTENSION", "Only an extension channel is paired")
    if channel.owner_id != actor.user_id and not actor.is_admin:
        raise forbidden("Only the channel's owner can pair it")
    if not channel.enabled:
        # Its credential would be refused at once; switch the channel on first.
        raise ApiError(422, "CHANNEL_DISABLED", "Switch the channel on before pairing it")
    code = _pairing_code()
    expires = utcnow() + PAIRING_TTL
    channel.config_public = {
        **channel.config_public,
        "pairing_code_sha256": _hash(_normalise_code(code)),
        "pairing_expires_at": expires.isoformat(),
    }
    audit.record(session, actor, "channel.pairing_code", target_type="channel", target_id=channel.id, ip=ip)
    return Pairing(code, expires)


def create_channel(
    session: Session, actor: Actor, *, name: str, ip: str | None = None
) -> tuple[Channel, Pairing]:
    """A new extension channel and its first pairing code. Any member may create one for themself: it
    runs in their own browser with their own sign-ins, so it is never shared (docs/03 §8)."""
    if not actor.is_human:
        raise human_only()
    name = name.strip()
    if not name:
        raise ApiError(422, "VALIDATION_FAILED", "Give the channel a name")
    channel = Channel(id=new_id(), owner_id=actor.user_id, name=name, kind="extension", is_shared=False)
    session.add(channel)
    session.flush()
    audit.record(
        session,
        actor,
        "channel.created",
        target_type="channel",
        target_id=channel.id,
        ip=ip,
        kind="extension",
    )
    return channel, new_pairing_code(session, actor, channel, ip=ip)


def pair(
    session: Session, code: str, *, version: str | None = None, ip: str | None = None
) -> tuple[Channel, str]:
    """Exchange a pairing code for the extension's credential (shown once)."""
    wanted = _hash(_normalise_code(code))
    now = utcnow()
    for channel in session.scalars(select(Channel).where(Channel.kind == "extension")):
        config = channel.config_public
        if config.get("pairing_code_sha256") != wanted:
            continue
        expires = config.get("pairing_expires_at")
        if not expires or _aware(datetime.fromisoformat(expires)) < now or not channel.enabled:
            break
        credential = CREDENTIAL_PREFIX + secrets.token_urlsafe(32)
        rest = {k: v for k, v in config.items() if k not in ("pairing_code_sha256", "pairing_expires_at")}
        channel.config_public = {
            **rest,
            "credential_sha256": _hash(credential),
            "paired_at": now.isoformat(),
            "extension_version": (version or "")[:40] or None,
        }
        channel.health_status, channel.health_checked_at, channel.health_error = "ok", now, None
        audit.record(
            session,
            None,
            "channel.paired",
            target_type="channel",
            target_id=channel.id,
            ip=ip,
            via="extension",
        )
        return channel, credential
    raise ApiError(
        400, "INVALID_PAIRING_CODE", "The pairing code is wrong or has expired; make a new one in Banyan"
    )


def authenticate(session: Session, credential: str) -> Channel | None:
    """The extension channel this credential belongs to, or None."""
    if not credential.startswith(CREDENTIAL_PREFIX):
        return None
    wanted = _hash(credential)
    for channel in session.scalars(select(Channel).where(Channel.kind == "extension")):
        if secrets.compare_digest(channel.config_public.get("credential_sha256", ""), wanted):
            return channel if channel.enabled else None
    return None


# --- tasks (the extension) -----------------------------------------------------------------------


SEEN_EVERY = timedelta(seconds=30)  # health is written at most this often, not on every poll


def _seen(channel: Channel) -> None:
    now = utcnow()
    checked = channel.health_checked_at
    if channel.health_status == "ok" and checked is not None and _aware(checked) > now - SEEN_EVERY:
        return
    channel.health_status, channel.health_checked_at, channel.health_error = "ok", now, None


def claim(session: Session, channel: Channel) -> list[ExtensionTask]:
    """Queued tasks for this channel, now claimed; also refreshes the channel's health. Tasks claimed
    earlier but not reported yet come back too, so a restarted browser picks up where it was."""
    _seen(channel)

    def ids(state: str, limit: int) -> list[uuid.UUID]:
        return list(
            session.scalars(
                select(ExtensionTask.id)
                .where(ExtensionTask.channel_id == channel.id, ExtensionTask.state == state)
                .order_by(ExtensionTask.created_at, ExtensionTask.id)
                .limit(limit)
            )
        )

    # New work is never held back by tabs the person has not finished yet.
    fresh, open_ = ids("queued", CLAIM_BATCH), ids("claimed", MAX_OPEN)
    if fresh:
        # Conditional, so a task cancelled meanwhile stays cancelled.
        session.execute(
            update(ExtensionTask)
            .where(ExtensionTask.id.in_(fresh), ExtensionTask.state == "queued")
            .values(state="claimed", claimed_at=utcnow())
        )
    if not fresh and not open_:
        return []
    return list(
        session.scalars(
            select(ExtensionTask)
            .where(ExtensionTask.id.in_(fresh + open_), ExtensionTask.state == "claimed")
            .order_by(ExtensionTask.created_at, ExtensionTask.id)
            .execution_options(populate_existing=True)
        )
    )


def load_channel(session: Session, channel_id: uuid.UUID) -> Channel:
    """The authenticated extension's channel, loaded in the request's session."""
    found = session.get(Channel, channel_id)
    if found is None or found.kind != "extension" or not found.enabled:
        raise unauthenticated()
    return found


def _task(session: Session, channel_id: uuid.UUID, task_id: uuid.UUID) -> ExtensionTask:
    task = session.get(ExtensionTask, task_id)
    if task is None or task.channel_id != channel_id:
        raise not_found("Task")
    return task


def media_file(
    session: Session, channel_id: uuid.UUID, task_id: uuid.UUID, index: int, data_dir: Path
) -> tuple[Path, str]:
    """The n-th media file of a task's payload, for the extension to put into the upload box."""
    task = _task(session, channel_id, task_id)
    items = task.payload.get("media", [])
    if not 0 <= index < len(items):
        raise not_found("Media")
    material = session.get(Material, uuid.UUID(items[index]["material_id"]))
    if material is None or not material.file_path:
        raise not_found("Media")
    path = media.resolve(data_dir, material.file_path)
    if not path.is_file():
        raise not_found("Media")
    return path, material.mime or "application/octet-stream"


def _lock(session: Session, task: ExtensionTask) -> tuple[ExtensionTask, PublishTarget | None]:
    """Lock the target, then the task, freshly read: the order publishing uses (it locks a target and
    then withdraws its task), so the two never deadlock. The target is None unless the task is its
    current attempt: a cancelled or re-dispatched target has another handle, or none."""
    target = session.get(PublishTarget, task.target_id, with_for_update=True, populate_existing=True)
    locked = session.get(ExtensionTask, task.id, with_for_update=True, populate_existing=True)
    assert locked is not None  # tasks go only with their target, and the target is locked now
    if target is None or target.handle != str(locked.id):
        return locked, None
    return locked, target


def report_filled(
    session: Session,
    channel: Channel,
    task_id: uuid.UUID,
    *,
    unfilled: list[str],
    tab_url: str | None,
    ip: str | None = None,
) -> ExtensionTask:
    _seen(channel)
    task, target = _lock(session, _task(session, channel.id, task_id))
    if task.state not in ("queued", "claimed"):
        return task
    task.state, task.unfilled, task.finished_at = "filled", [str(f)[:40] for f in unfilled][:20], utcnow()
    if target is not None:
        publishing.extension_filled(session, target, unfilled=task.unfilled, tab_url=_url(tab_url), ip=ip)
    return task


def report_failed(
    session: Session, channel: Channel, task_id: uuid.UUID, *, error: str, ip: str | None = None
) -> ExtensionTask:
    _seen(channel)
    task, target = _lock(session, _task(session, channel.id, task_id))
    if task.state not in ("queued", "claimed"):
        return task
    task.state, task.error, task.finished_at = "failed", error[:500], utcnow()
    if target is not None:
        publishing.extension_failed(session, target, error=task.error, ip=ip)
    return task


def report_published(
    session: Session, channel: Channel, task_id: uuid.UUID, *, post_url: str, ip: str | None = None
) -> ExtensionTask:
    """The platform navigated to the new post after the person clicked publish: the link is captured
    (audited as ``publish.link_captured``). The person published; the extension only saw the URL."""
    _seen(channel)
    url = _url(post_url)
    if url is None:
        raise ApiError(422, "INVALID_POST_URL", "post_url must be an http(s) link")
    task, target = _lock(session, _task(session, channel.id, task_id))
    if task.state == "published":
        return task
    if task.state not in ("filled", "claimed"):
        raise ApiError(409, "INVALID_STATE", "This task cannot be marked published", {"state": task.state})
    task.state, task.post_url, task.finished_at = "published", url, utcnow()
    if target is not None:
        publishing.extension_published(session, target, post_url=url, ip=ip)
    return task


def _url(value: str | None) -> str | None:
    url = (value or "").strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc or len(url) > MAX_URL:
        return None
    return url


# --- worker side ---------------------------------------------------------------------------------


def sweep(db: Database) -> None:
    """Once a minute: channels not seen for 2 minutes are down. Tasks fail their targets only when
    their extension is gone, judged by when it last checked in, never by a task's age alone: a busy,
    online extension works through its queue. Queued tasks go after 10 minutes without the extension,
    claimed ones (open in a tab) after an hour."""
    now = utcnow()

    def unseen(since: timedelta) -> ColumnElement[bool]:
        return or_(Channel.health_checked_at.is_(None), Channel.health_checked_at < now - since)

    offline = select(Channel.id).where(
        Channel.kind == "extension", Channel.health_status == "ok", unseen(OFFLINE_AFTER)
    )
    unclaimed = (
        select(ExtensionTask.id)
        .join(Channel, Channel.id == ExtensionTask.channel_id)
        .where(
            or_(
                and_(
                    ExtensionTask.state == "queued",
                    ExtensionTask.created_at < now - UNCLAIMED_AFTER,
                    unseen(UNCLAIMED_AFTER),
                ),
                and_(ExtensionTask.state == "claimed", unseen(ABANDONED_AFTER)),
            )
        )
    )
    with db.read_session() as session:
        # Most minutes there is nothing to do; only then take the write lock.
        if session.scalar(offline.limit(1)) is None and session.scalar(unclaimed.limit(1)) is None:
            return
    with db.session() as session:
        for channel in session.scalars(select(Channel).where(Channel.id.in_(offline))):
            channel.health_status = "down"
            channel.health_error = "The browser extension has not checked in"
        for stale in session.scalars(select(ExtensionTask).where(ExtensionTask.id.in_(unclaimed))).all():
            task, target = _lock(session, stale)
            if task.state not in ("queued", "claimed"):
                continue  # reported or cancelled meanwhile
            task.state, task.error, task.finished_at = "failed", "The browser extension went away", now
            if target is not None:
                publishing.extension_failed(session, target, error=None)
        session.commit()


def task_out(task: ExtensionTask) -> dict[str, Any]:
    return {
        "id": task.id,
        "target_id": task.target_id,
        "platform_code": task.platform_code,
        "state": task.state,
        "scheduled": bool(task.payload.get("scheduled_at")),
        "payload": task.payload,
        "created_at": task.created_at,
    }
