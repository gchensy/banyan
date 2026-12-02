"""Platform accounts (docs/09 §2). P1: manual accounts and their profiles."""

import uuid

from fastapi import APIRouter, Query, Request, status

from ..deps import Reader, ReadSession, Writer, WriteSession, client_ip
from ..models import Account
from ..schemas.common import Page
from ..schemas.library import AccountCreateIn, AccountOut, AccountStatus, AccountUpdateIn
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
