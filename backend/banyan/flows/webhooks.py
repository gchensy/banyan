"""Async webhook delivery job and manual test flow (docs/02 §6, docs/09 §6).

Database sessions are kept strictly short and closed before outbound HTTP starts:
1. Read webhook URL and decrypt its signing secret in a short read-only session.
2. Re-validate SSRF rules, sign with HMAC-SHA256, and POST with no DB session open.
3. Persist the attempt in ``webhook_deliveries`` in a short write session.
"""

import asyncio
import uuid
from datetime import timedelta

from .. import jobs
from ..actors import Actor
from ..db.base import Database
from ..db.queue import ClaimedJob
from ..errors import ApiError, not_found
from ..models import WebhookDelivery
from ..security import Cipher
from ..services import webhooks as webhook_service
from ..webhooks_net import deliver_http
from .runtime import cipher

MAX_DELIVERY_ATTEMPTS = 6  # 1 initial attempt + 5 retries (docs/09 §6)
BASE_RETRY_DELAY = timedelta(seconds=30)


@jobs.job_type("webhook.deliver", max_attempts=MAX_DELIVERY_ATTEMPTS, base_delay=BASE_RETRY_DELAY)
async def deliver(db: Database, job: ClaimedJob) -> None:
    """Deliver one queued webhook event with exponential backoff on retryable failures."""
    webhook_id = uuid.UUID(str(job.payload["webhook_id"]))
    delivery_id = uuid.UUID(str(job.payload["delivery_id"]))
    event = str(job.payload["event"])
    payload = dict(job.payload["payload"])

    try:
        ticket = await asyncio.to_thread(
            webhook_service.load_delivery_ticket,
            db,
            cipher(),
            webhook_id=webhook_id,
            delivery_id=delivery_id,
            event=event,
            payload=payload,
            require_enabled=True,
        )
    except webhook_service.SecretDecryptError as error:
        raise jobs.JobFailed(str(error)) from error

    if ticket is None:
        # Webhook was deleted or disabled after the event was queued.
        return

    result = await asyncio.to_thread(
        deliver_http,
        ticket.url,
        secret=ticket.secret,
        event=ticket.event,
        delivery_id=str(ticket.delivery_id),
        payload=ticket.payload,
    )

    await asyncio.to_thread(
        webhook_service.record_delivery,
        db,
        webhook_id=ticket.webhook_id,
        delivery_id=ticket.delivery_id,
        event=ticket.event,
        payload=ticket.payload,
        attempt=job.attempts,
        result=result,
    )

    if not result.success:
        message = result.error or "Webhook delivery failed"
        if not result.retryable:
            raise jobs.JobFailed(message)
        raise RuntimeError(message)


async def send_test(
    db: Database,
    actor: Actor,
    webhook_cipher: Cipher,
    webhook_id: uuid.UUID,
    *,
    ip: str | None = None,
) -> WebhookDelivery:
    """Send a single signed ``webhook.test`` delivery immediately without holding a DB session."""
    try:
        ticket = await asyncio.to_thread(
            webhook_service.prepare_test_ticket, db, actor, webhook_cipher, webhook_id
        )
    except webhook_service.SecretDecryptError as error:
        raise ApiError(500, "ENCRYPTION_KEY_MISMATCH", str(error)) from error
    result = await asyncio.to_thread(
        deliver_http,
        ticket.url,
        secret=ticket.secret,
        event=ticket.event,
        delivery_id=str(ticket.delivery_id),
        payload=ticket.payload,
    )
    delivery = await asyncio.to_thread(
        webhook_service.record_delivery,
        db,
        webhook_id=ticket.webhook_id,
        delivery_id=ticket.delivery_id,
        event=ticket.event,
        payload=ticket.payload,
        attempt=1,
        result=result,
        audit_actor=actor,
        audit_ip=ip,
    )
    if delivery is None:
        raise not_found("Webhook")
    return delivery
