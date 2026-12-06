"""Querying the audit trail (writing it is ``banyan.audit.record``)."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from ..db.search import starts_with_text
from ..errors import ApiError
from ..models import ACTOR_TYPES, AuditLog, PublishTarget


def _aware(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


def list_audit_logs(
    session: Session,
    *,
    actor_type: str | None = None,
    actor_id: uuid.UUID | None = None,
    action: str | None = None,
    action_prefix: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    job_id: uuid.UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[AuditLog], int]:
    if actor_type is not None and actor_type not in ACTOR_TYPES:
        raise ApiError(422, "INVALID_ACTOR_TYPE", f"Unknown actor_type '{actor_type}'")
    since_utc = _aware(since) if since is not None else None
    until_utc = _aware(until) if until is not None else None
    if since_utc is not None and until_utc is not None and since_utc > until_utc:
        raise ApiError(422, "INVALID_RANGE", "until must be on or after since")

    query = select(AuditLog)
    if actor_type is not None:
        query = query.where(AuditLog.actor_type == actor_type)
    if actor_id is not None:
        query = query.where(AuditLog.actor_id == actor_id)
    if action is not None:
        query = query.where(AuditLog.action == action)
    if action_prefix is not None and action_prefix.strip():
        query = query.where(starts_with_text(AuditLog.action, action_prefix.strip()))
    if target_type is not None:
        query = query.where(AuditLog.target_type == target_type)
    if target_id is not None:
        query = query.where(AuditLog.target_id == target_id)
    if job_id is not None:
        # Pure portable SQL: match the job row itself and every target row belonging to it.
        target_ids = [
            str(tid)
            for tid in session.scalars(select(PublishTarget.id).where(PublishTarget.job_id == job_id)).all()
        ]
        job_match = and_(AuditLog.target_type == "publish_job", AuditLog.target_id == str(job_id))
        if target_ids:
            query = query.where(
                or_(
                    job_match,
                    and_(AuditLog.target_type == "publish_target", AuditLog.target_id.in_(target_ids)),
                )
            )
        else:
            query = query.where(job_match)
    if since_utc is not None:
        query = query.where(AuditLog.created_at >= since_utc)
    if until_utc is not None:
        query = query.where(AuditLog.created_at <= until_utc)

    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit).offset(offset)
    ).all()
    return list(rows), total
