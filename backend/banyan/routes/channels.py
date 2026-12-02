"""Channels (docs/09 §2). P1 lists them (only the built-in manual channel exists); creating the
extension, MCP and API channels arrives with those channels in P2 and P3."""

import uuid

from fastapi import APIRouter

from ..deps import Reader, ReadSession
from ..models import MANUAL_CHANNEL_ID, Channel
from ..schemas.library import ChannelOut
from ..services import channels

router = APIRouter(prefix="/channels", tags=["channels"])


def _out(channel: Channel) -> ChannelOut:
    return ChannelOut(
        id=channel.id,
        name=channel.name,
        kind=channel.kind,  # type: ignore[arg-type]
        is_shared=channel.is_shared,
        enabled=channel.enabled,
        health_status=channel.health_status,  # type: ignore[arg-type]
        health_checked_at=channel.health_checked_at,
        built_in=channel.id == MANUAL_CHANNEL_ID,
    )


@router.get("", response_model=list[ChannelOut])
def list_channels(actor: Reader, session: ReadSession) -> list[ChannelOut]:
    return [_out(c) for c in channels.list_channels(session, actor)]


@router.get("/{channel_id}", response_model=ChannelOut)
def get_channel(channel_id: uuid.UUID, actor: Reader, session: ReadSession) -> ChannelOut:
    return _out(channels.get_channel(session, actor, channel_id))
