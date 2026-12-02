"""API tokens for agents and scripts. Managing them is human-only (docs/08 §4.1, docs/09 §2)."""

import uuid

from fastapi import APIRouter, Query, Request, status

from ..deps import Human, ReadSession, WriteSession, client_ip
from ..models import ApiToken
from ..schemas.identity import TokenCreatedOut, TokenCreateIn, TokenOut, TokenUpdateIn
from ..services import identity

router = APIRouter(prefix="/api-tokens", tags=["api tokens"])


@router.get("", response_model=list[TokenOut])
def list_tokens(
    actor: Human, session: ReadSession, all_users: bool = Query(default=False, alias="all")
) -> list[ApiToken]:
    """Your own tokens; an administrator may pass ``all=true`` to see everyone's."""
    return identity.list_tokens(session, actor, all_users=all_users)


@router.post("", response_model=TokenCreatedOut, status_code=status.HTTP_201_CREATED)
def create_token(
    body: TokenCreateIn, actor: Human, request: Request, session: WriteSession
) -> TokenCreatedOut:
    created = identity.create_token(
        session,
        actor,
        name=body.name,
        scopes=list(body.scopes),
        expires_at=body.expires_at,
        allow_agent_submit=body.allow_agent_submit,
        ip=client_ip(request),
    )
    session.commit()
    return TokenCreatedOut(token=TokenOut.model_validate(created.token), secret=created.secret)


@router.patch("/{token_id}", response_model=TokenOut)
def update_token(
    token_id: uuid.UUID, body: TokenUpdateIn, actor: Human, request: Request, session: WriteSession
) -> ApiToken:
    token = identity.update_token(
        session,
        actor,
        token_id,
        name=body.name,
        allow_agent_submit=body.allow_agent_submit,
        ip=client_ip(request),
    )
    session.commit()
    return token


@router.delete("/{token_id}", response_model=TokenOut)
def revoke_token(token_id: uuid.UUID, actor: Human, request: Request, session: WriteSession) -> ApiToken:
    token = identity.revoke_token(session, actor, token_id, ip=client_ip(request))
    session.commit()
    return token
