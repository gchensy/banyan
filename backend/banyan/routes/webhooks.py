"""Outbound webhook management, test trigger, and delivery history (admin-only, docs/09 §2, §6)."""

import asyncio
import uuid

from fastapi import APIRouter, Query, Request, status

from ..deps import Admin, DatabaseDep, KeysDep, ReadSession, WriteSession, client_ip
from ..flows import webhooks as webhook_flows
from ..models import Webhook, WebhookDelivery
from ..schemas.common import Page
from ..schemas.webhooks import (
    WebhookCreatedOut,
    WebhookCreateIn,
    WebhookDeliveryOut,
    WebhookOut,
    WebhookRotateSecretIn,
    WebhookUpdateIn,
)
from ..security import Cipher
from ..services import webhooks as webhook_service

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.get("", response_model=Page[WebhookOut])
def list_webhooks(
    actor: Admin,
    session: ReadSession,
    enabled: bool | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> Page[WebhookOut]:
    rows, total = webhook_service.list_webhooks(session, actor, enabled=enabled, limit=limit, offset=offset)
    return Page[WebhookOut](items=[WebhookOut.model_validate(r) for r in rows], total=total)


@router.post("", response_model=WebhookCreatedOut, status_code=status.HTTP_201_CREATED)
async def create_webhook(
    body: WebhookCreateIn,
    actor: Admin,
    request: Request,
    db: DatabaseDep,
    keys: KeysDep,
) -> WebhookCreatedOut:
    # Validate URL (including DNS SSRF checks) outside any database transaction.
    resolved = await asyncio.to_thread(webhook_service.validate_webhook_url, body.url)
    ip = client_ip(request)
    cipher = Cipher(keys.encryption_key)

    def _save() -> webhook_service.CreatedWebhook:
        with db.session() as session:
            created = webhook_service.create_webhook(
                session,
                actor,
                cipher,
                name=body.name,
                url=resolved,
                events=body.events,
                secret=body.secret,
                enabled=body.enabled,
                ip=ip,
            )
            session.commit()
            return created

    created = await asyncio.to_thread(_save)
    return WebhookCreatedOut(webhook=WebhookOut.model_validate(created.webhook), secret=created.secret)


@router.get("/{webhook_id}", response_model=WebhookOut)
def get_webhook(webhook_id: uuid.UUID, actor: Admin, session: ReadSession) -> Webhook:
    return webhook_service.get_webhook(session, actor, webhook_id)


@router.patch("/{webhook_id}", response_model=WebhookOut)
async def update_webhook(
    webhook_id: uuid.UUID,
    body: WebhookUpdateIn,
    actor: Admin,
    request: Request,
    db: DatabaseDep,
) -> Webhook:
    resolved = None
    if body.url is not None:
        # Check existence first so missing IDs return 404 without making a DNS query.
        def _exists() -> None:
            with db.read_session() as session:
                webhook_service.get_webhook(session, actor, webhook_id)

        await asyncio.to_thread(_exists)
        resolved = await asyncio.to_thread(webhook_service.validate_webhook_url, body.url)

    ip = client_ip(request)

    def _update() -> Webhook:
        with db.session() as session:
            updated = webhook_service.update_webhook(
                session,
                actor,
                webhook_id,
                name=body.name,
                url=resolved,
                events=body.events,
                enabled=body.enabled,
                ip=ip,
            )
            session.commit()
            return updated

    return await asyncio.to_thread(_update)


@router.post("/{webhook_id}/rotate-secret", response_model=WebhookCreatedOut)
def rotate_secret(
    webhook_id: uuid.UUID,
    actor: Admin,
    request: Request,
    session: WriteSession,
    keys: KeysDep,
    body: WebhookRotateSecretIn | None = None,
) -> WebhookCreatedOut:
    rotated = webhook_service.rotate_secret(
        session,
        actor,
        Cipher(keys.encryption_key),
        webhook_id,
        secret=body.secret if body is not None else None,
        ip=client_ip(request),
    )
    session.commit()
    return WebhookCreatedOut(webhook=WebhookOut.model_validate(rotated.webhook), secret=rotated.secret)


@router.delete("/{webhook_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_webhook(
    webhook_id: uuid.UUID,
    actor: Admin,
    request: Request,
    session: WriteSession,
) -> None:
    webhook_service.delete_webhook(session, actor, webhook_id, ip=client_ip(request))
    session.commit()


@router.post("/{webhook_id}/test", response_model=WebhookDeliveryOut)
async def test_webhook(
    webhook_id: uuid.UUID,
    actor: Admin,
    request: Request,
    db: DatabaseDep,
    keys: KeysDep,
) -> WebhookDelivery:
    return await webhook_flows.send_test(
        db,
        actor,
        Cipher(keys.encryption_key),
        webhook_id,
        ip=client_ip(request),
    )


@router.get("/{webhook_id}/deliveries", response_model=Page[WebhookDeliveryOut])
def list_deliveries(
    webhook_id: uuid.UUID,
    actor: Admin,
    session: ReadSession,
    event: str | None = None,
    success: bool | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> Page[WebhookDeliveryOut]:
    rows, total = webhook_service.list_deliveries(
        session,
        actor,
        webhook_id,
        event=event,
        success=success,
        limit=limit,
        offset=offset,
    )
    return Page[WebhookDeliveryOut](items=[WebhookDeliveryOut.model_validate(r) for r in rows], total=total)
