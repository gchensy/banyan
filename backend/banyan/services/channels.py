"""Channels a user can see (docs/03 §4.B, §8). P1 has only the built-in manual channel; creating the
extension, MCP and API channels arrives with them (P2, P3)."""

import uuid

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.orm import Session

from ..actors import Actor
from ..errors import not_found
from ..models import Channel


def _visible(actor: Actor) -> ColumnElement[bool]:
    return or_(Channel.owner_id.is_(None), Channel.owner_id == actor.user_id, Channel.is_shared.is_(True))


def list_channels(session: Session, actor: Actor) -> list[Channel]:
    query = select(Channel).where(_visible(actor)).order_by(Channel.created_at, Channel.id)
    return list(session.scalars(query))


def get_channel(session: Session, actor: Actor, channel_id: uuid.UUID) -> Channel:
    channel = session.scalar(select(Channel).where(Channel.id == channel_id, _visible(actor)))
    if channel is None:
        raise not_found("Channel")
    return channel
