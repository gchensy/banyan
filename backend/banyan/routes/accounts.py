"""Platform accounts, credentials, and health checks (docs/04, docs/09 §2)."""

import uuid

from fastapi import APIRouter, Query, Request, status

from ..crypto import Cipher
from ..deps import DatabaseDep, KeysDep, Reader, ReadSession, Writer, WriteSession, client_ip
from ..errors import not_found
from ..flows import channels as channel_flows
from ..models import Account
from ..schemas.common import Page
from ..schemas.library import (
    AccountCheckOut,
    AccountCreateIn,
    AccountCredentialIn,
    AccountOut,
    AccountStatus,
    AccountUpdateIn,
)
from ..services import accounts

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
