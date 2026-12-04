"""Calendar range query endpoint (docs/05 §6, docs/09 §2)."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Query

from ..deps import Reader, ReadSession, SettingsDep
from ..schemas.calendar import CalendarIdeaOut, CalendarOut, CalendarTargetOut
from ..schemas.publishing import AccountRef, ChannelRef, TargetState
from ..services import calendar

router = APIRouter(prefix="/calendar", tags=["calendar"])


def _entry_out(entry: calendar.CalendarEntry) -> CalendarTargetOut:
    target = entry.target
    variant = target.variant
    content = variant.content
    channel = target.channel
    return CalendarTargetOut(
        id=target.id,
        job_id=target.job_id,
        job_status=target.job.status,  # type: ignore[arg-type]
        content_id=content.id,
        content_title=content.title,
        content_type=content.content_type,  # type: ignore[arg-type]
        variant_id=target.variant_id,
        platform_code=variant.platform_code,
        risk_level=entry.risk_level,  # type: ignore[arg-type]
        account=AccountRef.model_validate(target.account),
        channel=(
            ChannelRef(
                id=channel.id, kind=channel.kind, name=channel.name, health_status=channel.health_status
            )
            if channel
            else None
        ),
        state=target.state,  # type: ignore[arg-type]
        at=entry.at,
        scheduled_at=target.scheduled_at,
        published_at=target.published_at,
        auto_submit=target.auto_submit,
        reschedulable=entry.reschedulable,
        waiting_for_review=entry.waiting_for_review,
        post_url=target.post_url,
        filled_url=target.filled_url,
        error_code=target.error_code,
    )


@router.get("", response_model=CalendarOut)
def get_calendar(
    actor: Reader,
    session: ReadSession,
    settings: SettingsDep,
    start: datetime = Query(description="Inclusive range start (ISO 8601)"),
    end: datetime = Query(description="Exclusive range end (ISO 8601; max 93 days after start)"),
    platform: str | None = None,
    account_id: uuid.UUID | None = None,
    state: TargetState | None = None,
    include_cancelled: bool = False,
    include_ideas: bool = True,
) -> CalendarOut:
    """Scheduled & published targets in ``[start, end)`` plus scheduled ideas in the covered days."""
    result = calendar.list_range(
        session,
        actor,
        start=start,
        end=end,
        timezone=settings.timezone,
        platform=platform,
        account_id=account_id,
        state=state,
        include_cancelled=include_cancelled,
        include_ideas=include_ideas,
    )
    return CalendarOut(
        timezone=result.timezone,
        start=result.start,
        end=result.end,
        targets=[_entry_out(entry) for entry in result.targets],
        ideas=[CalendarIdeaOut.model_validate(idea) for idea in result.ideas],
    )
