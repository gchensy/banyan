"""The audit trail. Callers add the row inside their own transaction and commit it with the change."""

from typing import Any

from sqlalchemy.orm import Session

from .actors import Actor
from .models import AuditLog


def record(
    session: Session,
    actor: Actor | None,
    action: str,
    *,
    target_type: str | None = None,
    target_id: object | None = None,
    ip: str | None = None,
    **meta: Any,
) -> None:
    """``actor=None`` means the system itself (a job, start-up, the CLI)."""
    if actor is not None:
        meta.setdefault("via", actor.via)
        if actor.token_id is not None:
            meta.setdefault("user_id", str(actor.user_id))
    session.add(
        AuditLog(
            actor_type=actor.audit_type if actor else "system",
            actor_id=actor.audit_id if actor else None,
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            meta=meta,
            ip=ip,
        )
    )
