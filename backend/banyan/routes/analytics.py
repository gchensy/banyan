"""Analytics (docs/06, docs/09 §2): the overview, one content across platforms, the CSV export."""

import uuid
from datetime import date

from fastapi import APIRouter, Query, Response

from ..deps import Reader, ReadSession, SettingsDep
from ..schemas.account_analytics import AccountsAnalyticsOut
from ..schemas.analytics import OverviewOut, PerformanceOut, Window
from ..services import account_analytics, analytics

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/overview", response_model=OverviewOut)
def overview(actor: Reader, session: ReadSession, settings: SettingsDep) -> OverviewOut:
    return OverviewOut.model_validate(analytics.overview(session, actor, settings.timezone))


@router.get("/contents/{content_id}/performance", response_model=PerformanceOut)
def content_performance(
    content_id: uuid.UUID,
    actor: Reader,
    session: ReadSession,
    window: Window = Query(default="d7", description="d7 is what rankings use"),
) -> PerformanceOut:
    return PerformanceOut.model_validate(analytics.content_performance(session, actor, content_id, window))


@router.get("/accounts", response_model=AccountsAnalyticsOut)
def accounts_analytics(
    actor: Reader,
    session: ReadSession,
    settings: SettingsDep,
    account_ids: list[uuid.UUID] | None = Query(default=None),
    platform: str | None = None,
    days: int = Query(default=90, ge=7, le=365),
    since: date | None = None,
    until: date | None = None,
) -> AccountsAnalyticsOut:
    """Account growth curves, 30d comparison cards, weekly cadence, and anomaly alerts (docs/04 §6)."""
    return AccountsAnalyticsOut.model_validate(
        account_analytics.accounts_analytics(
            session,
            actor,
            timezone=settings.timezone,
            account_ids=account_ids,
            platform=platform,
            days=days,
            since=since,
            until=until,
        )
    )


@router.get("/export.csv", response_class=Response)
def export_csv(actor: Reader, session: ReadSession) -> Response:
    return Response(
        analytics.export_csv(session, actor),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="banyan-posts.csv"'},
    )
