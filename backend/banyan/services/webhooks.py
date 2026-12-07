"""Outbound webhook management, event fan-out, and delivery persistence (docs/03 §4.F, docs/09 §6).

Synchronous like every service. Outbound HTTP lives in ``flows/webhooks.py`` and ``webhooks_net.py``
so database transactions never span network calls. Management endpoints are strictly admin-only.
"""

import secrets
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from cryptography.fernet import InvalidToken
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit, jobs
from ..actors import Actor
from ..clock import utcnow
from ..db.base import Database
from ..errors import ApiError, forbidden, not_found
from ..ids import new_id
from ..models import (
    WEBHOOK_EVENTS,
    WEBHOOK_TEST_EVENT,
    Account,
    Channel,
    PublishTarget,
    Report,
    Webhook,
    WebhookDelivery,
)
from ..security import Cipher
from ..webhooks_net import DeliveryResult, ResolvedUrl, WebhookUrlError, validate_url

WEBHOOK_SECRET_PREFIX = "whsec_"
MIN_SECRET_LENGTH = 16
MAX_SECRET_LENGTH = 256
MAX_NAME_LENGTH = 120
VALID_EVENTS = frozenset(WEBHOOK_EVENTS)


class SecretDecryptError(RuntimeError):
    """Stored webhook secret could not be decrypted with the current BANYAN_ENCRYPTION_KEY."""


@dataclass(frozen=True)
class CreatedWebhook:
    webhook: Webhook
    secret: str


@dataclass(frozen=True)
class DeliveryTicket:
    """Everything needed to deliver one webhook attempt outside any database session."""

    webhook_id: uuid.UUID
    url: str
    secret: str
    delivery_id: uuid.UUID
    event: str
    payload: dict[str, Any]


def new_webhook_secret() -> str:
    return WEBHOOK_SECRET_PREFIX + secrets.token_urlsafe(32)


def _require_admin(actor: Actor) -> None:
    if not actor.is_admin:
        raise forbidden("Only administrators can manage webhooks")


def _clean_name(name: str) -> str:
    cleaned = name.strip()
    if not cleaned:
        raise ApiError(422, "VALIDATION_FAILED", "Give the webhook a name")
    if len(cleaned) > MAX_NAME_LENGTH:
        raise ApiError(422, "VALIDATION_FAILED", f"Webhook name is at most {MAX_NAME_LENGTH} characters")
    return cleaned


def _clean_events(events: Sequence[str]) -> list[str]:
    unique = list(dict.fromkeys(events))
    if not unique:
        raise ApiError(422, "INVALID_WEBHOOK_EVENT", "Subscribe to at least one webhook event")
    unknown = [event for event in unique if event not in VALID_EVENTS]
    if unknown:
        raise ApiError(
            422,
            "INVALID_WEBHOOK_EVENT",
            f"Unknown webhook event: {', '.join(unknown)}",
            {"events": unknown},
        )
    return unique


def _clean_secret(secret: str | None) -> str:
    if secret is None:
        return new_webhook_secret()
    if not secret.strip() or len(secret) < MIN_SECRET_LENGTH or len(secret) > MAX_SECRET_LENGTH:
        raise ApiError(
            422,
            "INVALID_WEBHOOK_SECRET",
            f"Webhook secret must be {MIN_SECRET_LENGTH} to {MAX_SECRET_LENGTH} non-blank characters",
        )
    return secret


def validate_webhook_url(raw_url: str) -> ResolvedUrl:
    """Validate a webhook URL (including DNS SSRF rules); call outside DB write transactions."""
    try:
        return validate_url(raw_url)
    except WebhookUrlError as error:
        raise ApiError(422, error.code, error.message) from error


def _resolved_url_str(url: str | ResolvedUrl) -> str:
    if isinstance(url, ResolvedUrl):
        return url.url
    return validate_webhook_url(url).url


def list_webhooks(
    session: Session,
    actor: Actor,
    *,
    enabled: bool | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Webhook], int]:
    _require_admin(actor)
    query = select(Webhook)
    if enabled is not None:
        query = query.where(Webhook.enabled.is_(enabled))
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.order_by(Webhook.created_at.desc(), Webhook.id.desc()).limit(limit).offset(offset)
    ).all()
    return list(rows), total


def get_webhook(session: Session, actor: Actor, webhook_id: uuid.UUID) -> Webhook:
    _require_admin(actor)
    webhook = session.get(Webhook, webhook_id)
    if webhook is None:
        raise not_found("Webhook")
    return webhook


def create_webhook(
    session: Session,
    actor: Actor,
    cipher: Cipher,
    *,
    name: str,
    url: str | ResolvedUrl,
    events: Sequence[str],
    secret: str | None = None,
    enabled: bool = True,
    ip: str | None = None,
) -> CreatedWebhook:
    _require_admin(actor)
    cleaned_name = _clean_name(name)
    cleaned_url = _resolved_url_str(url)
    cleaned_events = _clean_events(events)
    plain_secret = _clean_secret(secret)

    webhook = Webhook(
        id=new_id(),
        name=cleaned_name,
        url=cleaned_url,
        secret_enc=cipher.encrypt(plain_secret),
        events=cleaned_events,
        enabled=enabled,
        created_by=actor.user_id,
    )
    session.add(webhook)
    session.flush()
    audit.record(
        session,
        actor,
        "webhook.created",
        target_type="webhook",
        target_id=webhook.id,
        ip=ip,
        url=cleaned_url,
        events=cleaned_events,
        enabled=enabled,
    )
    return CreatedWebhook(webhook=webhook, secret=plain_secret)


def update_webhook(
    session: Session,
    actor: Actor,
    webhook_id: uuid.UUID,
    *,
    name: str | None = None,
    url: str | ResolvedUrl | None = None,
    events: Sequence[str] | None = None,
    enabled: bool | None = None,
    ip: str | None = None,
) -> Webhook:
    webhook = get_webhook(session, actor, webhook_id)
    changed: list[str] = []
    if name is not None:
        cleaned_name = _clean_name(name)
        if cleaned_name != webhook.name:
            webhook.name = cleaned_name
            changed.append("name")
    if url is not None:
        cleaned_url = _resolved_url_str(url)
        if cleaned_url != webhook.url:
            webhook.url = cleaned_url
            changed.append("url")
    if events is not None:
        cleaned_events = _clean_events(events)
        if cleaned_events != webhook.events:
            webhook.events = cleaned_events
            changed.append("events")
    if enabled is not None and enabled != webhook.enabled:
        webhook.enabled = enabled
        changed.append("enabled")
    if changed:
        audit.record(
            session,
            actor,
            "webhook.updated",
            target_type="webhook",
            target_id=webhook.id,
            ip=ip,
            fields=sorted(changed),
        )
    return webhook


def rotate_secret(
    session: Session,
    actor: Actor,
    cipher: Cipher,
    webhook_id: uuid.UUID,
    *,
    secret: str | None = None,
    ip: str | None = None,
) -> CreatedWebhook:
    webhook = get_webhook(session, actor, webhook_id)
    plain_secret = _clean_secret(secret)
    webhook.secret_enc = cipher.encrypt(plain_secret)
    audit.record(
        session,
        actor,
        "webhook.secret_rotated",
        target_type="webhook",
        target_id=webhook.id,
        ip=ip,
    )
    return CreatedWebhook(webhook=webhook, secret=plain_secret)


def delete_webhook(
    session: Session,
    actor: Actor,
    webhook_id: uuid.UUID,
    *,
    ip: str | None = None,
) -> None:
    webhook = get_webhook(session, actor, webhook_id)
    session.delete(webhook)
    audit.record(
        session,
        actor,
        "webhook.deleted",
        target_type="webhook",
        target_id=webhook_id,
        ip=ip,
    )


def list_deliveries(
    session: Session,
    actor: Actor,
    webhook_id: uuid.UUID,
    *,
    event: str | None = None,
    success: bool | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[WebhookDelivery], int]:
    get_webhook(session, actor, webhook_id)
    query = select(WebhookDelivery).where(WebhookDelivery.webhook_id == webhook_id)
    if event is not None:
        query = query.where(WebhookDelivery.event == event)
    if success is not None:
        query = query.where(WebhookDelivery.success.is_(success))
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.order_by(WebhookDelivery.created_at.desc(), WebhookDelivery.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return list(rows), total


# --- event fan-out (in-transaction enqueueing, never outbound HTTP) ------------------------------


def _matching_webhook_ids(session: Session, event: str) -> list[uuid.UUID]:
    rows = session.execute(select(Webhook.id, Webhook.events).where(Webhook.enabled.is_(True))).all()
    return [
        webhook_id for webhook_id, subscribed in rows if isinstance(subscribed, list) and event in subscribed
    ]


def emit_event(
    session: Session,
    event: str,
    data: dict[str, Any],
    *,
    occurred_at: datetime | None = None,
) -> list[uuid.UUID]:
    """Enqueue async ``webhook.deliver`` jobs for every enabled webhook subscribed to ``event``."""
    matched = _matching_webhook_ids(session, event)
    if not matched:
        return []
    when = (occurred_at or utcnow()).isoformat()
    delivery_ids: list[uuid.UUID] = []
    for webhook_id in matched:
        delivery_id = new_id()
        envelope = {
            "id": str(delivery_id),
            "event": event,
            "occurred_at": when,
            "data": data,
        }
        jobs.enqueue(
            session,
            "webhook.deliver",
            {
                "webhook_id": str(webhook_id),
                "delivery_id": str(delivery_id),
                "event": event,
                "payload": envelope,
            },
            idempotency_key=f"webhook.deliver:{delivery_id}",
        )
        delivery_ids.append(delivery_id)
    return delivery_ids


def emit_publish_event(session: Session, event: str, target: PublishTarget) -> list[uuid.UUID]:
    """Emit a publish lifecycle webhook event in the caller's transaction (no post body text)."""
    if not _matching_webhook_ids(session, event):
        return []
    variant = target.variant
    content = variant.content
    account = target.account
    data: dict[str, Any] = {
        "target_id": str(target.id),
        "job_id": str(target.job_id),
        "content_id": str(content.id),
        "content_title": content.title,
        "platform": variant.platform_code,
        "account_id": str(account.id),
        "account_handle": account.handle,
        "account_display_name": account.display_name,
        "channel_kind": target.channel.kind if target.channel is not None else None,
        "state": target.state,
        "filled_url": target.filled_url,
        "post_url": target.post_url,
        "published_at": target.published_at.isoformat() if target.published_at else None,
        "error_code": target.error_code,
        "error": target.error,
    }
    return emit_event(session, event, data)


def emit_account_event(
    session: Session,
    event: str,
    account: Account,
    *,
    previous_status: str | None = None,
    channel: Channel | None = None,
    error: str | None = None,
) -> list[uuid.UUID]:
    """Emit an account lifecycle webhook event (e.g. ``account.expired``) without any secrets."""
    if not _matching_webhook_ids(session, event):
        return []
    data: dict[str, Any] = {
        "account_id": str(account.id),
        "platform": account.platform_code,
        "handle": account.handle,
        "display_name": account.display_name,
        "status": account.status,
        "previous_status": previous_status,
        "channel_id": str(channel.id) if channel is not None else None,
        "channel_kind": channel.kind if channel is not None else None,
        "error": error,
    }
    return emit_event(session, event, data)


def emit_metrics_collected_event(
    session: Session,
    *,
    scope: str,
    account: Account,
    channel_id: uuid.UUID | None,
    channel_kind: str | None,
    source: str,
    metrics: dict[str, int | None],
    captured_on: str | None = None,
    captured_at: datetime | None = None,
    target: PublishTarget | None = None,
    window_kind: str | None = None,
) -> list[uuid.UUID]:
    """Emit a ``metrics.collected`` webhook event without secrets or post body text (docs/09 §6)."""
    if not _matching_webhook_ids(session, "metrics.collected"):
        return []
    data: dict[str, Any] = {
        "scope": scope,
        "account_id": str(account.id),
        "platform": account.platform_code,
        "account_handle": account.handle,
        "account_display_name": account.display_name,
        "channel_id": str(channel_id) if channel_id is not None else None,
        "channel_kind": channel_kind,
        "source": source,
        "metrics": metrics,
    }
    if captured_on is not None:
        data["captured_on"] = captured_on
    if captured_at is not None:
        data["captured_at"] = captured_at.isoformat()
    if target is not None:
        data["target_id"] = str(target.id)
        data["job_id"] = str(target.job_id)
        data["post_url"] = target.post_url
    if window_kind is not None:
        data["window_kind"] = window_kind
    return emit_event(session, "metrics.collected", data)


def emit_report_generated_event(session: Session, report: Report) -> list[uuid.UUID]:
    """Emit a ``report.generated`` webhook event with structured summary JSON (docs/06 §6, docs/09 §6)."""
    if not _matching_webhook_ids(session, "report.generated"):
        return []
    raw_data = report.data if isinstance(report.data, dict) else {}
    summary = raw_data.get("summary") if isinstance(raw_data.get("summary"), dict) else {}
    data: dict[str, Any] = {
        "report_id": str(report.id),
        "owner_id": str(report.owner_id),
        "period_start": report.period_start.isoformat(),
        "period_end": report.period_end.isoformat(),
        "created_at": report.created_at.isoformat(),
        "summary": summary,
    }
    return emit_event(session, "report.generated", data)


# --- worker / flow helpers (short transactions bracketing outbound HTTP) -------------------------


def _decrypt(cipher: Cipher, ciphertext: str) -> str:
    try:
        return cipher.decrypt(ciphertext)
    except InvalidToken as error:
        raise SecretDecryptError("Could not decrypt webhook secret; check BANYAN_ENCRYPTION_KEY") from error


def load_delivery_ticket(
    db: Database,
    cipher: Cipher,
    *,
    webhook_id: uuid.UUID,
    delivery_id: uuid.UUID,
    event: str,
    payload: dict[str, Any],
    require_enabled: bool = True,
) -> DeliveryTicket | None:
    """Read webhook config and decrypt its secret in a short read-only session."""
    with db.read_session() as session:
        webhook = session.get(Webhook, webhook_id)
        if webhook is None or (require_enabled and not webhook.enabled):
            return None
        secret = _decrypt(cipher, webhook.secret_enc)
        return DeliveryTicket(
            webhook_id=webhook.id,
            url=webhook.url,
            secret=secret,
            delivery_id=delivery_id,
            event=event,
            payload=payload,
        )


def prepare_test_ticket(
    db: Database,
    actor: Actor,
    cipher: Cipher,
    webhook_id: uuid.UUID,
) -> DeliveryTicket:
    """Authorise admin and build a ``webhook.test`` delivery ticket in a short read-only session."""
    with db.read_session() as session:
        webhook = get_webhook(session, actor, webhook_id)
        secret = _decrypt(cipher, webhook.secret_enc)
        delivery_id = new_id()
        payload: dict[str, Any] = {
            "id": str(delivery_id),
            "event": WEBHOOK_TEST_EVENT,
            "occurred_at": utcnow().isoformat(),
            "data": {
                "webhook_id": str(webhook.id),
                "webhook_name": webhook.name,
                "message": "Test webhook delivery from Banyan",
            },
        }
        return DeliveryTicket(
            webhook_id=webhook.id,
            url=webhook.url,
            secret=secret,
            delivery_id=delivery_id,
            event=WEBHOOK_TEST_EVENT,
            payload=payload,
        )


def record_delivery(
    db: Database,
    *,
    webhook_id: uuid.UUID,
    delivery_id: uuid.UUID,
    event: str,
    payload: dict[str, Any],
    attempt: int,
    result: DeliveryResult,
    audit_actor: Actor | None = None,
    audit_ip: str | None = None,
) -> WebhookDelivery | None:
    """Persist one delivery attempt in a short write transaction; None if the webhook was deleted."""
    with db.session() as session:
        if session.get(Webhook, webhook_id) is None:
            return None
        delivery = WebhookDelivery(
            id=new_id(),
            webhook_id=webhook_id,
            delivery_id=delivery_id,
            event=event,
            payload=payload,
            attempt=attempt,
            success=result.success,
            status_code=result.status_code,
            error=result.error,
            duration_ms=result.duration_ms,
        )
        session.add(delivery)
        session.flush()
        if audit_actor is not None:
            audit.record(
                session,
                audit_actor,
                "webhook.tested",
                target_type="webhook",
                target_id=webhook_id,
                ip=audit_ip,
                delivery_id=str(delivery_id),
                success=result.success,
                status_code=result.status_code,
            )
        session.commit()
        return delivery
