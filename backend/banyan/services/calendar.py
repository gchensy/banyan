"""Calendar range query (docs/05 §6, docs/09 §2).

Read-only: serves the week / month calendar view from a single read session, never taking SQLite's
write lock. Each publish target appears at most once — positioned by ``published_at`` once it has
succeeded, otherwise by ``scheduled_at`` — alongside non-dropped ideas with a ``scheduled_for`` date.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session, joinedload

from ..actors import Actor
from ..errors import ApiError
from ..models import ContentVariant, Idea, PublishJob, PublishTarget
from ..platforms.registry import get_platform
from .scope import owned

MAX_RANGE = timedelta(days=93)


def _aware(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


@dataclass(frozen=True)
class CalendarEntry:
    target: PublishTarget
    at: datetime
    risk_level: str
    reschedulable: bool
    waiting_for_review: bool


@dataclass(frozen=True)
class CalendarRange:
    timezone: str
    start: datetime
    end: datetime
    targets: list[CalendarEntry]
    ideas: list[Idea]


def list_range(
    session: Session,
    actor: Actor,
    *,
    start: datetime,
    end: datetime,
    timezone: str,
    platform: str | None = None,
    account_id: uuid.UUID | None = None,
    state: str | None = None,
    include_cancelled: bool = False,
    include_ideas: bool = True,
) -> CalendarRange:
    """Scheduled & published targets in ``[start, end)`` plus scheduled ideas in the covered local days."""
    start_utc = _aware(start)
    end_utc = _aware(end)
    if end_utc <= start_utc:
        raise ApiError(422, "INVALID_RANGE", "end must be after start")
    if end_utc - start_utc > MAX_RANGE:
        raise ApiError(422, "RANGE_TOO_LARGE", f"Calendar range is at most {MAX_RANGE.days} days")

    in_range = or_(
        and_(
            PublishTarget.state == "success",
            PublishTarget.published_at.is_not(None),
            PublishTarget.published_at >= start_utc,
            PublishTarget.published_at < end_utc,
        ),
        and_(
            PublishTarget.state != "success",
            PublishTarget.scheduled_at.is_not(None),
            PublishTarget.scheduled_at >= start_utc,
            PublishTarget.scheduled_at < end_utc,
        ),
    )
    query = owned(
        select(PublishTarget).join(PublishJob, PublishJob.id == PublishTarget.job_id).where(in_range),
        PublishJob.created_by,
        actor,
    )
    if state is not None:
        query = query.where(PublishTarget.state == state)
    elif not include_cancelled:
        query = query.where(PublishTarget.state != "cancelled")
    if account_id is not None:
        query = query.where(PublishTarget.account_id == account_id)
    if platform is not None:
        query = query.join(ContentVariant, ContentVariant.id == PublishTarget.variant_id).where(
            ContentVariant.platform_code == platform
        )
    query = query.options(
        joinedload(PublishTarget.variant).joinedload(ContentVariant.content),
        joinedload(PublishTarget.account),
        joinedload(PublishTarget.channel),
        joinedload(PublishTarget.job),
    )
    rows = list(session.scalars(query).unique())

    entries: list[CalendarEntry] = []
    for target in rows:
        ts = target.published_at if target.state == "success" else target.scheduled_at
        assert ts is not None
        at = _aware(ts)
        variant = target.variant
        capability = get_platform(variant.platform_code)
        waiting_for_review = target.state == "pending" and (
            variant.status != "approved" or variant.version != target.variant_version
        )
        entries.append(
            CalendarEntry(
                target=target,
                at=at,
                risk_level=capability.risk_level if capability else "high",
                reschedulable=target.state == "pending",
                waiting_for_review=waiting_for_review,
            )
        )
    entries.sort(key=lambda item: (item.at, item.target.id))

    idea_rows: list[Idea] = []
    if include_ideas:
        tz = ZoneInfo(timezone)
        start_date = start_utc.astimezone(tz).date()
        end_date = (end_utc - timedelta(microseconds=1)).astimezone(tz).date()
        idea_rows = list(
            session.scalars(
                owned(
                    select(Idea).where(
                        Idea.scheduled_for.is_not(None),
                        Idea.scheduled_for >= start_date,
                        Idea.scheduled_for <= end_date,
                        Idea.status != "dropped",
                    ),
                    Idea.owner_id,
                    actor,
                ).order_by(
                    Idea.scheduled_for.asc(),
                    Idea.score.is_(None),
                    Idea.score.desc(),
                    Idea.id.asc(),
                )
            ).all()
        )

    return CalendarRange(
        timezone=timezone,
        start=start_utc,
        end=end_utc,
        targets=entries,
        ideas=idea_rows,
    )
