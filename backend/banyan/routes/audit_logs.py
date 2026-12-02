"""Reading the audit trail (administrators only, docs/09 §2)."""

import uuid

from fastapi import APIRouter, Query

from ..deps import Admin, ReadSession
from ..schemas.common import Page
from ..schemas.identity import AuditLogOut
from ..services import audit_logs as audit_service

router = APIRouter(prefix="/audit-logs", tags=["audit"])


@router.get("", response_model=Page[AuditLogOut])
def list_audit_logs(
    actor: Admin,
    session: ReadSession,
    actor_id: uuid.UUID | None = None,
    action: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> Page[AuditLogOut]:
    rows, total = audit_service.list_audit_logs(
        session,
        actor_id=actor_id,
        action=action,
        target_type=target_type,
        target_id=target_id,
        limit=limit,
        offset=offset,
    )
    return Page[AuditLogOut](items=[AuditLogOut.model_validate(r) for r in rows], total=total)
