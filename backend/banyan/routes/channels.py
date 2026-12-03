"""Channels (docs/09 §2). P2 creates browser-extension channels; MCP and API channels arrive in P3."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Request, status

from ..actors import Actor
from ..deps import Reader, ReadSession, Writer, WriteSession, client_ip
from ..models import MANUAL_CHANNEL_ID, AccountChannel, Channel
from ..schemas.library import (
    AccountChannelOut,
    AccountChannelUpdateIn,
    AccountLinkIn,
    ChannelCreatedOut,
    ChannelCreateIn,
    ChannelOut,
    ChannelUpdateIn,
    PairingOut,
)
from ..services import channels, extension

router = APIRouter(prefix="/channels", tags=["channels"])
links_router = APIRouter(prefix="/accounts", tags=["accounts"])


def channel_out(channel: Channel, actor: Actor) -> ChannelOut:
    config = channel.config_public
    paired_at = config.get("paired_at") if channel.kind == "extension" else None
    return ChannelOut(
        id=channel.id,
        name=channel.name,
        kind=channel.kind,  # type: ignore[arg-type]
        is_shared=channel.is_shared,
        enabled=channel.enabled,
        health_status=channel.health_status,  # type: ignore[arg-type]
        health_checked_at=channel.health_checked_at,
        health_error=channel.health_error,
        built_in=channel.id == MANUAL_CHANNEL_ID,
        manageable=channel.owner_id is not None and (channel.owner_id == actor.user_id or actor.is_admin),
        paired_at=datetime.fromisoformat(paired_at) if paired_at else None,
        extension_version=config.get("extension_version") if channel.kind == "extension" else None,
    )


def _link_out(link: AccountChannel, actor: Actor) -> AccountChannelOut:
    return AccountChannelOut(
        account_id=link.account_id,
        channel=channel_out(link.channel, actor),
        is_default_publish=link.is_default_publish,
        is_default_collect=link.is_default_collect,
        created_at=link.created_at,
    )


@router.get("", response_model=list[ChannelOut])
def list_channels(actor: Reader, session: ReadSession) -> list[ChannelOut]:
    return [channel_out(c, actor) for c in channels.list_channels(session, actor)]


@router.post("", response_model=ChannelCreatedOut, status_code=status.HTTP_201_CREATED)
def create_channel(
    body: ChannelCreateIn, actor: Writer, request: Request, session: WriteSession
) -> ChannelCreatedOut:
    """A browser-extension channel and its one-time pairing code (people only: 403 HUMAN_ONLY)."""
    channel, pairing = extension.create_channel(session, actor, name=body.name, ip=client_ip(request))
    session.commit()
    return ChannelCreatedOut(
        channel=channel_out(channel, actor),
        pairing=PairingOut(code=pairing.code, expires_at=pairing.expires_at),
    )


@router.get("/{channel_id}", response_model=ChannelOut)
def get_channel(channel_id: uuid.UUID, actor: Reader, session: ReadSession) -> ChannelOut:
    return channel_out(channels.get_channel(session, actor, channel_id), actor)


@router.patch("/{channel_id}", response_model=ChannelOut)
def update_channel(
    channel_id: uuid.UUID, body: ChannelUpdateIn, actor: Writer, request: Request, session: WriteSession
) -> ChannelOut:
    channel = channels.update_channel(
        session, actor, channel_id, name=body.name, enabled=body.enabled, ip=client_ip(request)
    )
    session.commit()
    return channel_out(channel, actor)


@router.delete("/{channel_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_channel(channel_id: uuid.UUID, actor: Writer, request: Request, session: WriteSession) -> None:
    channels.delete_channel(session, actor, channel_id, ip=client_ip(request))
    session.commit()


@router.post("/{channel_id}/pairing-code", response_model=PairingOut)
def new_pairing_code(
    channel_id: uuid.UUID, actor: Writer, request: Request, session: WriteSession
) -> PairingOut:
    """A fresh code, e.g. for a second browser or after the first one expired. The paired extension
    keeps working until the new code is used."""
    channel = channels.managed_channel(session, actor, channel_id)
    pairing = extension.new_pairing_code(session, actor, channel, ip=client_ip(request))
    session.commit()
    return PairingOut(code=pairing.code, expires_at=pairing.expires_at)


@router.post("/{channel_id}/accounts", response_model=list[AccountChannelOut])
def link_accounts(
    channel_id: uuid.UUID, body: AccountLinkIn, actor: Writer, request: Request, session: WriteSession
) -> list[AccountChannelOut]:
    links = channels.link_accounts(session, actor, channel_id, body.account_ids, ip=client_ip(request))
    session.commit()
    return [_link_out(link, actor) for link in links]


@links_router.get("/{account_id}/channels", response_model=list[AccountChannelOut])
def account_channels(account_id: uuid.UUID, actor: Reader, session: ReadSession) -> list[AccountChannelOut]:
    return [_link_out(link, actor) for link in channels.account_links(session, actor, account_id)]


@links_router.patch("/{account_id}/channels/{channel_id}", response_model=AccountChannelOut)
def update_account_channel(
    account_id: uuid.UUID,
    channel_id: uuid.UUID,
    body: AccountChannelUpdateIn,
    actor: Writer,
    request: Request,
    session: WriteSession,
) -> AccountChannelOut:
    link = channels.update_link(
        session,
        actor,
        account_id,
        channel_id,
        is_default_publish=body.is_default_publish,
        is_default_collect=body.is_default_collect,
        ip=client_ip(request),
    )
    session.commit()
    return _link_out(link, actor)


@links_router.delete("/{account_id}/channels/{channel_id}", status_code=status.HTTP_204_NO_CONTENT)
def unlink_account_channel(
    account_id: uuid.UUID, channel_id: uuid.UUID, actor: Writer, request: Request, session: WriteSession
) -> None:
    channels.unlink(session, actor, account_id, channel_id, ip=client_ip(request))
    session.commit()
