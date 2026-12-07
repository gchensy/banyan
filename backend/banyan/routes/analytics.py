"""Analytics (docs/06, docs/09 §2, docs/12 §5): overview, content comparison, account growth,
5-dimension history analytics, top posts, and CSV export with private ETag caching."""

import uuid
from datetime import date

from fastapi import APIRouter, Query, Request, Response

from ..deps import Reader, ReadSession, SettingsDep
from ..schemas.account_analytics import AccountsAnalyticsOut
from ..schemas.analytics import OverviewOut, PerformanceOut, Window
from ..schemas.history_analytics import (
    HistoryAnalyticsOut,
    HistoryDimension,
    TimeGranularity,
    TopMetric,
    TopOrder,
    TopPostsOut,
)
from ..services import account_analytics, analytics, history_analytics
from ._cache import respond_cached_model, respond_cached_text

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/overview", response_model=OverviewOut)
def overview(
    actor: Reader,
    request: Request,
    response: Response,
    session: ReadSession,
    settings: SettingsDep,
) -> OverviewOut | Response:
    model = OverviewOut.model_validate(analytics.overview(session, actor, settings.timezone))
    return respond_cached_model(request, response, owner_id=actor.user_id, model=model)


@router.get("/contents/{content_id}/performance", response_model=PerformanceOut)
def content_performance(
    content_id: uuid.UUID,
    actor: Reader,
    request: Request,
    response: Response,
    session: ReadSession,
    window: Window = Query(default="d7", description="d7 is what rankings use"),
) -> PerformanceOut | Response:
    model = PerformanceOut.model_validate(analytics.content_performance(session, actor, content_id, window))
    return respond_cached_model(request, response, owner_id=actor.user_id, model=model)


@router.get("/accounts", response_model=AccountsAnalyticsOut)
def accounts_analytics(
    actor: Reader,
    request: Request,
    response: Response,
    session: ReadSession,
    settings: SettingsDep,
    account_ids: list[uuid.UUID] | None = Query(default=None),
    platform: str | None = None,
    days: int = Query(default=90, ge=7, le=365),
    since: date | None = None,
    until: date | None = None,
) -> AccountsAnalyticsOut | Response:
    """Account growth curves, 30d comparison cards, weekly cadence, and anomaly alerts (docs/04 §6)."""
    model = AccountsAnalyticsOut.model_validate(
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
    return respond_cached_model(request, response, owner_id=actor.user_id, model=model)


@router.get("/history", response_model=HistoryAnalyticsOut)
def history(
    actor: Reader,
    request: Request,
    response: Response,
    session: ReadSession,
    settings: SettingsDep,
    dimension: HistoryDimension = Query(
        default="all",
        description="all returns all 5 dimensions; pass content|platform|topic|format|type|time for one",
    ),
    window: Window = Query(default="d7", description="d7 is the default ranking window"),
    granularity: TimeGranularity = Query(default="week", description="Trend bucket granularity: week|month"),
    platform: str | None = None,
    account_id: uuid.UUID | None = None,
    since: date | None = None,
    until: date | None = None,
    days: int | None = Query(default=None, ge=1, le=3650),
) -> HistoryAnalyticsOut | Response:
    """5-dimension history analytics: content, platform, topic/tag/series, format, and time/anomalies."""
    model = HistoryAnalyticsOut.model_validate(
        history_analytics.history_analytics(
            session,
            actor,
            timezone=settings.timezone,
            dimension=dimension,
            window=window,
            granularity=granularity,
            platform=platform,
            account_id=account_id,
            since=since,
            until=until,
            days=days,
        )
    )
    return respond_cached_model(request, response, owner_id=actor.user_id, model=model)


@router.get("/top", response_model=TopPostsOut)
def top_posts(
    actor: Reader,
    request: Request,
    response: Response,
    session: ReadSession,
    settings: SettingsDep,
    metric: TopMetric = Query(default="er"),
    window_kind: Window = Query(default="d7"),
    order: TopOrder = Query(default="top"),
    platform: str | None = None,
    since: date | None = None,
    until: date | None = None,
    limit: int = Query(default=10, ge=1, le=50),
) -> TopPostsOut | Response:
    """Top or bottom N published posts ranked by the chosen metric and window (docs/09 §2)."""
    model = TopPostsOut.model_validate(
        history_analytics.top_posts(
            session,
            actor,
            timezone=settings.timezone,
            metric=metric,
            window_kind=window_kind,
            order=order,
            platform=platform,
            since=since,
            until=until,
            limit=limit,
        )
    )
    return respond_cached_model(request, response, owner_id=actor.user_id, model=model)


@router.get("/export.csv", response_class=Response)
def export_csv(actor: Reader, request: Request, session: ReadSession) -> Response:
    return respond_cached_text(
        request,
        owner_id=actor.user_id,
        content=analytics.export_csv(session, actor),
        media_type="text/csv; charset=utf-8",
        extra_headers={"Content-Disposition": 'attachment; filename="banyan-posts.csv"'},
    )
