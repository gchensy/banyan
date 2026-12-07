"""Platform accounts, credentials, health checks, snapshots, analytics, and collection
(docs/04, docs/09 §2)."""

import uuid
from datetime import date

from fastapi import APIRouter, Query, Request, Response, status

from ..crypto import Cipher
from ..deps import (
    DatabaseDep,
    KeysDep,
    Reader,
    ReadSession,
    SettingsDep,
    Writer,
    WriteSession,
    client_ip,
)
from ..errors import not_found
from ..flows import channels as channel_flows
from ..flows import collection as collection_flows
from ..models import Account
from ..schemas.account_analytics import (
    AccountCollectIn,
    AccountCollectOut,
    AccountSnapshotIn,
    AccountSnapshotOut,
    MetricSource,
    SingleAccountAnalyticsOut,
)
from ..schemas.common import Page
from ..schemas.library import (
    AccountCheckOut,
    AccountCreateIn,
    AccountCredentialIn,
    AccountOut,
    AccountStatus,
    AccountUpdateIn,
)
from ..services import account_analytics, accounts
from ._cache import respond_cached_model

router = APIRouter(prefix="/accounts", tags=["accounts"])


@router.get("", response_model=Page[AccountOut])
def list_accounts(
    actor: Reader,
    session: ReadSession,
    platform: str | None = None,
    status_: AccountStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> Page[AccountOut]:
    rows, total = accounts.list_accounts(
        session, actor, accounts.AccountFilter(platform=platform, status=status_, limit=limit, offset=offset)
    )
    return Page[AccountOut](items=[AccountOut.model_validate(r) for r in rows], total=total)


@router.post("", response_model=AccountOut, status_code=status.HTTP_201_CREATED)
def create_account(body: AccountCreateIn, actor: Writer, request: Request, session: WriteSession) -> Account:
    fields = body.model_dump(exclude={"platform_code", "display_name"})
    account = accounts.create_account(
        session,
        actor,
        platform=body.platform_code,
        display_name=body.display_name,
        ip=client_ip(request),
        **fields,
    )
    session.commit()
    return account


@router.get("/{account_id}", response_model=AccountOut)
def get_account(account_id: uuid.UUID, actor: Reader, session: ReadSession) -> Account:
    return accounts.get_account(session, actor, account_id)


@router.patch("/{account_id}", response_model=AccountOut)
def update_account(
    account_id: uuid.UUID, body: AccountUpdateIn, actor: Writer, request: Request, session: WriteSession
) -> Account:
    account = accounts.update_account(
        session, actor, account_id, body.model_dump(exclude_unset=True), ip=client_ip(request)
    )
    session.commit()
    return account


@router.delete("/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_account(account_id: uuid.UUID, actor: Writer, request: Request, session: WriteSession) -> None:
    accounts.delete_account(session, actor, account_id, ip=client_ip(request))
    session.commit()


@router.post("/{account_id}/credentials", response_model=AccountOut)
def set_account_credentials(
    account_id: uuid.UUID,
    body: AccountCredentialIn,
    actor: Writer,
    request: Request,
    session: WriteSession,
    keys: KeysDep,
) -> Account:
    """Store or rotate encrypted platform credentials (e.g. X API token). Plaintext is never returned."""
    account = accounts.set_credentials(
        session,
        actor,
        Cipher.from_keys(keys),
        account_id,
        kind=body.kind,
        secret=body.secret,
        meta=body.meta,
        expires_at=body.expires_at,
        ip=client_ip(request),
    )
    session.commit()
    return account


@router.delete("/{account_id}/credentials", status_code=status.HTTP_204_NO_CONTENT)
def delete_account_credentials(
    account_id: uuid.UUID,
    actor: Writer,
    request: Request,
    session: WriteSession,
) -> None:
    """Physically delete stored credentials for this account (docs/11 §4)."""
    accounts.delete_credentials(session, actor, account_id, ip=client_ip(request))
    session.commit()


@router.post("/{account_id}/check", response_model=AccountCheckOut)
async def check_account_health(
    account_id: uuid.UUID,
    actor: Writer,
    request: Request,
    db: DatabaseDep,
    keys: KeysDep,
) -> AccountCheckOut:
    """Check an account's health via its linked api/mcp channel with zero DB session held during I/O.

    Manual and extension-only accounts are skipped cleanly (docs/04 §4).
    """
    result = await channel_flows.check_account(
        db,
        account_id,
        actor=actor,
        cipher=Cipher.from_keys(keys),
        ip=client_ip(request),
    )
    if result is None:
        raise not_found("Account")
    return AccountCheckOut(
        account=AccountOut.model_validate(result.account),
        checked=result.checked,
        skipped_reason=result.skipped_reason,
        channel_id=result.channel_id,
        channel_kind=result.channel_kind,  # type: ignore[arg-type]
        previous_status=result.previous_status,  # type: ignore[arg-type]
        status=result.status,  # type: ignore[arg-type]
        health_status=result.health_status,  # type: ignore[arg-type]
        error=result.error,
        capabilities=result.capabilities,
        checked_at=result.checked_at,
    )


@router.get("/{account_id}/snapshots", response_model=Page[AccountSnapshotOut])
def list_account_snapshots(
    account_id: uuid.UUID,
    actor: Reader,
    session: ReadSession,
    since: date | None = None,
    until: date | None = None,
    source: MetricSource | None = None,
    limit: int = Query(default=90, ge=1, le=365),
    offset: int = Query(default=0, ge=0),
) -> Page[AccountSnapshotOut]:
    rows, total = account_analytics.list_snapshots(
        session,
        actor,
        account_id,
        since=since,
        until=until,
        source=source,
        limit=limit,
        offset=offset,
    )
    return Page[AccountSnapshotOut](items=[AccountSnapshotOut.model_validate(r) for r in rows], total=total)


@router.post(
    "/{account_id}/snapshots", response_model=AccountSnapshotOut, status_code=status.HTTP_201_CREATED
)
def record_account_snapshot(
    account_id: uuid.UUID,
    body: AccountSnapshotIn,
    actor: Writer,
    request: Request,
    session: WriteSession,
    settings: SettingsDep,
) -> AccountSnapshotOut:
    """Upsert a manual daily snapshot on ``(account_id, captured_on, source='manual')`` (docs/04 §5)."""
    snapshot = account_analytics.record_manual_snapshot(
        session,
        actor,
        account_id,
        body.model_dump(
            include={
                "followers",
                "following",
                "posts_count",
                "likes_total",
                "reads_total",
                "collects_total",
            }
        ),
        captured_on=body.captured_on,
        raw=body.raw,
        timezone=settings.timezone,
        ip=client_ip(request),
    )
    session.commit()
    return AccountSnapshotOut.model_validate(snapshot)


@router.delete("/{account_id}/snapshots/{snapshot_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_account_snapshot(
    account_id: uuid.UUID,
    snapshot_id: uuid.UUID,
    actor: Writer,
    request: Request,
    session: WriteSession,
) -> None:
    """Delete a hand-entered (``source == 'manual'``) account snapshot."""
    account_analytics.delete_snapshot(session, actor, account_id, snapshot_id, ip=client_ip(request))
    session.commit()


@router.get("/{account_id}/analytics", response_model=SingleAccountAnalyticsOut)
def get_account_analytics(
    account_id: uuid.UUID,
    actor: Reader,
    request: Request,
    response: Response,
    session: ReadSession,
    settings: SettingsDep,
    days: int = Query(default=90, ge=7, le=365),
    since: date | None = None,
    until: date | None = None,
) -> SingleAccountAnalyticsOut | Response:
    """Single-account growth curve, 30d card, weekly cadence, and anomaly alerts (docs/04 §6)."""
    model = SingleAccountAnalyticsOut.model_validate(
        account_analytics.single_account_analytics(
            session,
            actor,
            account_id,
            timezone=settings.timezone,
            days=days,
            since=since,
            until=until,
        )
    )
    return respond_cached_model(request, response, owner_id=actor.user_id, model=model)


@router.post("/{account_id}/collect", response_model=AccountCollectOut)
async def collect_account_now(
    account_id: uuid.UUID,
    actor: Writer,
    request: Request,
    db: DatabaseDep,
    keys: KeysDep,
    settings: SettingsDep,
    body: AccountCollectIn | None = None,
) -> AccountCollectOut:
    """Trigger immediate account metrics collection via the account's default collecting channel.

    Enforces the 1-hour minimum interval and 3-failure exponential backoff unless ``force=True``.
    Runs external I/O with zero DB session held open.
    """
    force = body.force if body is not None else False
    outcome = await collection_flows.collect_account(
        db,
        account_id,
        actor=actor,
        cipher=Cipher.from_keys(keys),
        force=force,
        timezone=settings.timezone,
        ip=client_ip(request),
    )
    if outcome is None:
        raise not_found("Account")
    return AccountCollectOut(
        account_id=outcome.account_id,
        collected=outcome.collected,
        snapshot=AccountSnapshotOut.model_validate(outcome.snapshot)
        if outcome.snapshot is not None
        else None,
        channel_id=outcome.channel_id,
        channel_kind=outcome.channel_kind,  # type: ignore[arg-type]
        error=outcome.error,
        consecutive_failures=outcome.consecutive_failures,
        collected_at=outcome.collected_at,
    )
