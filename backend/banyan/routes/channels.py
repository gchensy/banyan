"""Channels (docs/09 §2): browser-extension, MCP, and official API channels + health discovery."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Request, status

from ..actors import Actor
from ..crypto import Cipher
from ..deps import Admin, DatabaseDep, KeysDep, Reader, ReadSession, Writer, WriteSession, client_ip
from ..flows import channels as channel_flows
from ..models import MANUAL_CHANNEL_ID, AccountChannel, Channel
from ..schemas.channels import (
    AccountChannelOut,
    AccountChannelUpdateIn,
    AccountLinkIn,
    ChannelCheckOut,
    ChannelCreatedOut,
    ChannelCreateIn,
    ChannelOut,
    ChannelUpdateIn,
    DiscoveredAccountOut,
    DiscoveredToolOut,
    PairingOut,
)
from ..services import channels, extension

router = APIRouter(prefix="/channels", tags=["channels"])
links_router = APIRouter(prefix="/accounts", tags=["accounts"])


def channel_out(channel: Channel, actor: Actor, *, cipher: Cipher | None = None) -> ChannelOut:
    config = channel.config_public
    paired_at = config.get("paired_at") if channel.kind == "extension" else None
    manageable = channel.owner_id is not None and (channel.owner_id == actor.user_id or actor.is_admin)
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
        manageable=manageable,
        paired_at=datetime.fromisoformat(paired_at) if paired_at else None,
        extension_version=config.get("extension_version") if channel.kind == "extension" else None,
        config_public=channels.sanitize_public_config(channel.kind, config),
        has_secrets=bool(channel.config_enc),
        secret_keys=channels.secret_key_names(cipher, channel.config_enc) if manageable else [],
    )


def _link_out(link: AccountChannel, actor: Actor, *, cipher: Cipher | None = None) -> AccountChannelOut:
    return AccountChannelOut(
        account_id=link.account_id,
        channel=channel_out(link.channel, actor, cipher=cipher),
        remote_account_id=link.remote_account_id,
        capabilities=list(link.capabilities),
        is_default_publish=link.is_default_publish,
        is_default_collect=link.is_default_collect,
        created_at=link.created_at,
    )


@router.get("", response_model=list[ChannelOut])
def list_channels(actor: Reader, session: ReadSession, keys: KeysDep) -> list[ChannelOut]:
    cipher = Cipher.from_keys(keys)
    return [channel_out(c, actor, cipher=cipher) for c in channels.list_channels(session, actor)]


@router.post("", response_model=ChannelCreatedOut, status_code=status.HTTP_201_CREATED)
async def create_channel(
    body: ChannelCreateIn,
    actor: Writer,
    request: Request,
    db: DatabaseDep,
    keys: KeysDep,
) -> ChannelCreatedOut:
    """Create a browser-extension (member, human-only), MCP (admin-only; stdio is human-only), or API
    (admin-only) channel. HTTP MCP URLs are SSRF-validated outside any database transaction."""
    cipher = Cipher.from_keys(keys)
    channel, pairing = await channel_flows.create_channel(
        db,
        actor,
        cipher,
        kind=body.kind,
        name=body.name,
        is_shared=body.is_shared,
        enabled=body.enabled,
        config_public=body.config_public,
        config_secrets=body.config_secrets,
        acknowledge_stdio_risk=body.acknowledge_stdio_risk,
        ip=client_ip(request),
    )
    return ChannelCreatedOut(
        channel=channel_out(channel, actor, cipher=cipher),
        pairing=PairingOut(code=pairing.code, expires_at=pairing.expires_at) if pairing else None,
    )


@router.get("/{channel_id}", response_model=ChannelOut)
def get_channel(channel_id: uuid.UUID, actor: Reader, session: ReadSession, keys: KeysDep) -> ChannelOut:
    return channel_out(channels.get_channel(session, actor, channel_id), actor, cipher=Cipher.from_keys(keys))


@router.patch("/{channel_id}", response_model=ChannelOut)
async def update_channel(
    channel_id: uuid.UUID,
    body: ChannelUpdateIn,
    actor: Writer,
    request: Request,
    db: DatabaseDep,
    keys: KeysDep,
) -> ChannelOut:
    cipher = Cipher.from_keys(keys)
    fields = body.model_fields_set
    channel = await channel_flows.update_channel(
        db,
        actor,
        cipher,
        channel_id,
        name=body.name,
        enabled=body.enabled,
        is_shared=body.is_shared,
        config_public=body.config_public,
        has_config_public="config_public" in fields,
        config_secrets=body.config_secrets,
        has_config_secrets="config_secrets" in fields,
        acknowledge_stdio_risk=body.acknowledge_stdio_risk,
        ip=client_ip(request),
    )
    return channel_out(channel, actor, cipher=cipher)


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


@router.post("/{channel_id}/check", response_model=ChannelCheckOut)
async def check_channel(
    channel_id: uuid.UUID,
    actor: Admin,
    request: Request,
    db: DatabaseDep,
    keys: KeysDep,
) -> ChannelCheckOut:
    """Run health check + (for MCP) tool & remote-account discovery with zero DB session held during I/O."""
    cipher = Cipher.from_keys(keys)
    result = await channel_flows.check_channel(db, actor, cipher, channel_id, ip=client_ip(request))
    return ChannelCheckOut(
        channel=channel_out(result.channel, actor, cipher=cipher),
        health_status=result.health.status,
        health_error=result.health.error,
        checked_at=result.checked_at,
        rate_limited=result.health.rate_limited,
        retry_after_s=result.health.retry_after_s,
        tools=[
            DiscoveredToolOut(name=t.name, description=t.description, input_schema=t.input_schema)
            for t in result.tools
        ],
        remote_accounts=[
            DiscoveredAccountOut(
                platform=a.platform,
                remote_account_id=a.remote_account_id,
                handle=a.handle,
                display_name=a.display_name,
                avatar_url=a.avatar_url,
                profile_url=a.profile_url,
                status=a.status,
                capabilities=list(a.capabilities),
            )
            for a in result.remote_accounts
        ],
    )


@router.post("/{channel_id}/accounts", response_model=list[AccountChannelOut])
def link_accounts(
    channel_id: uuid.UUID,
    body: AccountLinkIn,
    actor: Writer,
    request: Request,
    session: WriteSession,
    keys: KeysDep,
) -> list[AccountChannelOut]:
    links = channels.link_accounts(
        session,
        actor,
        channel_id,
        body.account_ids,
        remote_account_ids=body.remote_account_ids,
        is_default_publish=body.is_default_publish,
        is_default_collect=body.is_default_collect,
        ip=client_ip(request),
    )
    session.commit()
    cipher = Cipher.from_keys(keys)
    return [_link_out(link, actor, cipher=cipher) for link in links]


@links_router.get("/{account_id}/channels", response_model=list[AccountChannelOut])
def account_channels(
    account_id: uuid.UUID, actor: Reader, session: ReadSession, keys: KeysDep
) -> list[AccountChannelOut]:
    cipher = Cipher.from_keys(keys)
    return [
        _link_out(link, actor, cipher=cipher) for link in channels.account_links(session, actor, account_id)
    ]


@links_router.patch("/{account_id}/channels/{channel_id}", response_model=AccountChannelOut)
def update_account_channel(
    account_id: uuid.UUID,
    channel_id: uuid.UUID,
    body: AccountChannelUpdateIn,
    actor: Writer,
    request: Request,
    session: WriteSession,
    keys: KeysDep,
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
    return _link_out(link, actor, cipher=Cipher.from_keys(keys))


@links_router.delete("/{account_id}/channels/{channel_id}", status_code=status.HTTP_204_NO_CONTENT)
def unlink_account_channel(
    account_id: uuid.UUID, channel_id: uuid.UUID, actor: Writer, request: Request, session: WriteSession
) -> None:
    channels.unlink(session, actor, account_id, channel_id, ip=client_ip(request))
    session.commit()
