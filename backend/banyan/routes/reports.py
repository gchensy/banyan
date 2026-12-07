"""Weekly analytics reports endpoints (docs/06 §6, docs/09 §2)."""

import uuid
from datetime import date

from fastapi import APIRouter, Query, Request, Response, status

from ..deps import Reader, ReadSession, SettingsDep, Writer, WriteSession, client_ip
from ..models import Report
from ..schemas.common import Page
from ..schemas.reports import ReportGenerateIn, ReportListItemOut, ReportOut, ReportSummaryOut
from ..services import reports

router = APIRouter(prefix="/reports", tags=["reports"])


def _list_item(report: Report) -> ReportListItemOut:
    return ReportListItemOut(
        id=report.id,
        period_start=report.period_start,
        period_end=report.period_end,
        created_at=report.created_at,
        summary=ReportSummaryOut.model_validate(reports.extract_summary(report)),
    )


@router.get("", response_model=Page[ReportListItemOut])
def list_reports(
    actor: Reader,
    session: ReadSession,
    since: date | None = None,
    until: date | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> Page[ReportListItemOut]:
    rows, total = reports.list_reports(session, actor, since=since, until=until, limit=limit, offset=offset)
    return Page[ReportListItemOut](items=[_list_item(r) for r in rows], total=total)


@router.post("/generate", response_model=ReportOut, status_code=status.HTTP_201_CREATED)
def generate_report(
    actor: Writer,
    request: Request,
    session: WriteSession,
    settings: SettingsDep,
    body: ReportGenerateIn | None = None,
) -> ReportOut:
    """Generate (or regenerate via upsert) a Mon-Sun weekly report and emit ``report.generated``."""
    period_start = body.period_start if body is not None else None
    report = reports.generate_report(
        session,
        actor,
        period_start=period_start,
        timezone=settings.timezone,
        trigger="manual",
        ip=client_ip(request),
    )
    session.commit()
    return ReportOut.model_validate(report)


@router.get("/{report_id}", response_model=ReportOut)
def get_report(report_id: uuid.UUID, actor: Reader, session: ReadSession) -> ReportOut:
    return ReportOut.model_validate(reports.get_report(session, actor, report_id))


@router.get("/{report_id}/markdown", response_class=Response)
def download_report_markdown(report_id: uuid.UUID, actor: Reader, session: ReadSession) -> Response:
    report = reports.get_report(session, actor, report_id)
    filename = f"banyan-report-{report.period_start.isoformat()}.md"
    return Response(
        content=report.body_md,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-cache",
        },
    )
