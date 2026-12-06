"""Post metric snapshots: recording them, and reading them the way analysis needs (docs/06 §2–§3, §8).

A snapshot's window is decided by how long after publishing it was read, for every source alike: a
number read on day 40 is not a D+7 number, however it arrived. Missing numbers stay missing (NULL),
never 0, and derived rates are only computed from what is there.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..actors import Actor
from ..clock import utcnow
from ..errors import ApiError, not_found
from ..models import PostMetricSnapshot, PublishTarget
from . import publishing

FIELDS = ("views", "likes", "comments", "shares", "saves")
INTERACTIONS = ("likes", "comments", "shares", "saves")
# docs/06 §3: when each window is read, with its tolerance.
WINDOWS: dict[str, tuple[timedelta, timedelta]] = {
    "d1": (timedelta(hours=24), timedelta(hours=36)),
    "d7": (timedelta(days=7), timedelta(days=8)),
    "d30": (timedelta(days=30), timedelta(days=33)),
}
# docs/06 §8: several readings in one window → the most trustworthy source, then the latest.
TRUST = {"api": 3, "mcp": 2, "import": 1, "manual": 0}
FUTURE_SLACK = timedelta(minutes=5)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def window_for(published_at: datetime, captured_at: datetime) -> str:
    elapsed = _aware(captured_at) - _aware(published_at)
    for kind, (start, end) in WINDOWS.items():
        if start <= elapsed <= end:
            return kind
    return "custom"


# --- derived numbers -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Derived:
    views: int | None
    likes: int | None
    comments: int | None
    shares: int | None
    saves: int | None
    er: float | None
    like_rate: float | None
    comment_rate: float | None
    save_rate: float | None
    partial: bool  # some interaction counts are missing, so ER only covers the ones that are there


def _rate(part: int | None, views: int | None) -> float | None:
    if part is None or not views:
        return None
    return part / views


def derive(snapshot: PostMetricSnapshot) -> Derived:
    """docs/06 §2: ER = (likes + comments + shares + saves) / views; nothing without views."""
    present = [getattr(snapshot, name) for name in INTERACTIONS if getattr(snapshot, name) is not None]
    views = snapshot.views
    er = sum(present) / views if present and views else None
    return Derived(
        views=views,
        likes=snapshot.likes,
        comments=snapshot.comments,
        shares=snapshot.shares,
        saves=snapshot.saves,
        er=er,
        like_rate=_rate(snapshot.likes, views),
        comment_rate=_rate(snapshot.comments, views),
        save_rate=_rate(snapshot.saves, views),
        partial=er is not None and len(present) < len(INTERACTIONS),
    )


def pick(snapshots: Iterable[PostMetricSnapshot], window: str) -> PostMetricSnapshot | None:
    """The snapshot that stands for a window (``d1`` / ``d7`` / ``d30``), or the newest one
    (``latest``). Ties go to the more trustworthy source, then the later reading."""
    candidates = [s for s in snapshots if window == "latest" or s.window_kind == window]
    if not candidates:
        return None
    if window == "latest":
        return max(candidates, key=lambda s: (_aware(s.captured_at), TRUST.get(s.source, 0)))
    return max(candidates, key=lambda s: (TRUST.get(s.source, 0), _aware(s.captured_at)))


def snapshots_for(
    session: Session, target_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[PostMetricSnapshot]]:
    found: dict[uuid.UUID, list[PostMetricSnapshot]] = {tid: [] for tid in target_ids}
    if not target_ids:
        return found
    rows = session.scalars(
        select(PostMetricSnapshot)
        .where(PostMetricSnapshot.target_id.in_(target_ids))
        .order_by(PostMetricSnapshot.captured_at, PostMetricSnapshot.id)
    )
    for row in rows:
        found[row.target_id].append(row)
    return found


# --- recording -----------------------------------------------------------------------------------


def _published(session: Session, actor: Actor, target_id: uuid.UUID) -> PublishTarget:
    target = publishing.get_target(session, actor, target_id)
    if target.state != "success" or target.published_at is None:
        raise ApiError(
            409, "NOT_PUBLISHED", "Numbers can only be recorded for a published post", {"state": target.state}
        )
    return target


def list_snapshots(session: Session, actor: Actor, target_id: uuid.UUID) -> list[PostMetricSnapshot]:
    target = publishing.get_target(session, actor, target_id)
    return snapshots_for(session, [target.id])[target.id]


def record(
    session: Session,
    actor: Actor,
    target_id: uuid.UUID,
    values: dict[str, int | None],
    *,
    captured_at: datetime | None = None,
    raw: dict[str, Any] | None = None,
    ip: str | None = None,
) -> PostMetricSnapshot:
    """A reading typed in by a person or an agent (``source = manual``, docs/06 §8: shown as such)."""
    target = _published(session, actor, target_id)
    numbers = {name: values.get(name) for name in FIELDS}
    if all(value is None for value in numbers.values()):
        raise ApiError(422, "NO_METRICS", "Fill in at least one number")
    if any(value is not None and value < 0 for value in numbers.values()):
        raise ApiError(422, "INVALID_METRICS", "Numbers cannot be negative")
    now = utcnow()
    when = _aware(captured_at) if captured_at is not None else now
    published_at = _aware(target.published_at)  # type: ignore[arg-type]
    if when > now + FUTURE_SLACK:
        raise ApiError(422, "CAPTURED_IN_FUTURE", "The reading time cannot be in the future")
    if when < published_at:
        raise ApiError(422, "CAPTURED_BEFORE_PUBLISH", "The reading time is before the post was published")
    snapshot = PostMetricSnapshot(
        target_id=target.id,
        window_kind=window_for(published_at, when),
        captured_at=when,
        source="manual",
        raw=dict(raw or {}),
        created_by=actor.user_id,
        **numbers,
    )
    session.add(snapshot)
    session.flush()
    audit.record(
        session,
        actor,
        "metrics.recorded",
        target_type="publish_target",
        target_id=target.id,
        ip=ip,
        job_id=str(target.job_id),
        window_kind=snapshot.window_kind,
    )
    return snapshot


def delete(
    session: Session, actor: Actor, target_id: uuid.UUID, snapshot_id: uuid.UUID, *, ip: str | None = None
) -> None:
    """Undo a typo. Only hand-entered readings can go; collected ones are the platform's word."""
    target = publishing.get_target(session, actor, target_id)
    snapshot = session.get(PostMetricSnapshot, snapshot_id)
    if snapshot is None or snapshot.target_id != target.id:
        raise not_found("Snapshot")
    if snapshot.source != "manual":
        raise ApiError(409, "NOT_MANUAL", "Only hand-entered numbers can be deleted")
    session.delete(snapshot)
    audit.record(
        session,
        actor,
        "metrics.deleted",
        target_type="publish_target",
        target_id=target.id,
        ip=ip,
        job_id=str(target.job_id),
    )
