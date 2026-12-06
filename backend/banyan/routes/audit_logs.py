"""Reading the audit trail (administrators only, docs/09 §2)."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Query

from ..deps import Admin, ReadSession
from ..schemas.common import Page
from ..schemas.identity import ActorType, AuditLogOut
from ..services import audit_logs as audit_service

router = APIRouter(prefix="/audit-logs", tags=["audit"])


@router.get("", response_model=Page[AuditLogOut])
def list_audit_logs(
    actor: Admin,
    session: ReadSession,
    actor_type: ActorType | None = None,
    actor_id: uuid.UUID | None = None,
    action: str | None = None,
    action_prefix: str | None = Query(default=None, max_length=64),
    target_type: str | None = None,
    target_id: str | None = None,
    job_id: uuid.UUID | None = None,
    since: datetime | None = Query(
        default=None, description="Inclusive lower bound on created_at (ISO 8601)"
    ),
    until: datetime | None = Query(
        default=None, description="Inclusive upper bound on created_at (ISO 8601)"
    ),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> Page[AuditLogOut]:
    rows, total = audit_service.list_audit_logs(
        session,
        actor_type=actor_type,
        actor_id=actor_id,
        action=action,
        action_prefix=action_prefix,
        target_type=target_type,
        target_id=target_id,
        job_id=job_id,
        since=since,
        until=until,
        limit=limit,
        offset=offset,
    )
    return Page[AuditLogOut](items=[AuditLogOut.model_validate(r) for r in rows], total=total)
