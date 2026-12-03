"""Analytics (docs/06, docs/09 §2): the overview, one content across platforms, the CSV export."""

import uuid

from fastapi import APIRouter, Query, Response

from ..deps import Reader, ReadSession, SettingsDep
from ..schemas.analytics import OverviewOut, PerformanceOut, Window
from ..services import analytics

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


@router.get("/export.csv", response_class=Response)
def export_csv(actor: Reader, session: ReadSession) -> Response:
    return Response(
        analytics.export_csv(session, actor),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="banyan-posts.csv"'},
    )
