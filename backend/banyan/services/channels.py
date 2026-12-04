"""Channels (docs/03 §4.B, §8): who sees them, who manages them, and which accounts they serve.

The built-in manual channel is everyone's and nobody's to change. P2 adds the browser extension's
channels, which any member creates for themself (services/extension.py); MCP and API channels are
an admin's to create and arrive with them (P3).
"""

import uuid
from collections.abc import Sequence

from sqlalchemy import ColumnElement, delete, func, or_, select, update
from sqlalchemy.orm import Session

from .. import audit
from ..actors import Actor
from ..errors import ApiError, forbidden, not_found
from ..models import MANUAL_CHANNEL_ID, Account, AccountChannel, Channel, ExtensionTask, PublishTarget
from .scope import owned

MAX_LINKS = 50  # accounts linked in one request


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


def managed_channel(session: Session, actor: Actor, channel_id: uuid.UUID) -> Channel:
    """A channel the actor may change: their own, or any for an admin (who can switch off a member's
    lost browser even though its channel is not shared); never the built-in one."""
    channel = session.get(Channel, channel_id) if actor.is_admin else get_channel(session, actor, channel_id)
    if channel is None:
        raise not_found("Channel")
    if channel.id == MANUAL_CHANNEL_ID or channel.owner_id is None:
        raise forbidden("The built-in manual channel cannot be changed")
    if channel.owner_id != actor.user_id and not actor.is_admin:
        raise forbidden("Only the channel's owner or an admin can change it")
    return channel


def update_channel(
    session: Session,
    actor: Actor,
    channel_id: uuid.UUID,
    *,
    name: str | None = None,
    enabled: bool | None = None,
    ip: str | None = None,
) -> Channel:
    channel = managed_channel(session, actor, channel_id)
    changed: list[str] = []
    if name is not None and not name.strip():
        raise ApiError(422, "VALIDATION_FAILED", "Give the channel a name")
    if name is not None and name.strip() != channel.name:
        channel.name = name.strip()
        changed.append("name")
    if enabled is not None and enabled != channel.enabled:
        channel.enabled = enabled
        changed.append("enabled")
    if changed:
        audit.record(
            session,
            actor,
            "channel.updated",
            target_type="channel",
            target_id=channel.id,
            ip=ip,
            fields=changed,
        )
    return channel


def delete_channel(session: Session, actor: Actor, channel_id: uuid.UUID, *, ip: str | None = None) -> None:
    """Only a channel nothing was ever published through: publish records point at their channel.
    Switching it off (``enabled = false``) is the way to retire one with a history."""
    channel = managed_channel(session, actor, channel_id)
    used = session.scalar(
        select(func.count()).select_from(PublishTarget).where(PublishTarget.channel_id == channel.id)
    )
    if used:
        raise ApiError(
            409,
            "CHANNEL_IN_USE",
            "Publish records use this channel; switch it off instead",
            {"targets": used},
        )
    session.execute(delete(ExtensionTask).where(ExtensionTask.channel_id == channel.id))
    session.execute(delete(AccountChannel).where(AccountChannel.channel_id == channel.id))
    session.delete(channel)
    audit.record(session, actor, "channel.deleted", target_type="channel", target_id=channel.id, ip=ip)


# --- accounts on a channel -----------------------------------------------------------------------


def _own_account(session: Session, actor: Actor, account_id: uuid.UUID) -> Account:
    account = session.scalar(
        owned(
            select(Account).where(Account.id == account_id, Account.deleted_at.is_(None)),
            Account.owner_id,
            actor,
        )
    )
    if account is None:
        raise not_found("Account")
    return account


def link_accounts(
    session: Session,
    actor: Actor,
    channel_id: uuid.UUID,
    account_ids: Sequence[uuid.UUID],
    *,
    ip: str | None = None,
) -> list[AccountChannel]:
    """Put the caller's own accounts on a browser-extension channel (docs/09 §2). The extension cannot
    list a platform's accounts, so there is no discovery step: the person says which accounts their
    browser is signed in to. An account with no default publish channel yet gets this one. Any platform
    may be linked: where the registry lists no ``extension_fills`` for a content type the extension only
    opens the publish page, and the person fills it from the copy buttons as with the manual channel."""
    channel = get_channel(session, actor, channel_id)
    if channel.kind != "extension":
        raise ApiError(422, "NOT_EXTENSION", "Only a browser-extension channel takes accounts this way")
    if channel.owner_id != actor.user_id:
        raise forbidden("Only the channel's owner can link accounts to it")
    if not account_ids or len(account_ids) > MAX_LINKS:
        raise ApiError(422, "VALIDATION_FAILED", f"Give 1 to {MAX_LINKS} accounts")
    links: list[AccountChannel] = []
    for account_id in dict.fromkeys(account_ids):
        account = _own_account(session, actor, account_id)
        link = session.scalar(
            select(AccountChannel).where(
                AccountChannel.account_id == account.id, AccountChannel.channel_id == channel.id
            )
        )
        if link is None:
            has_default = session.scalar(
                select(AccountChannel.id).where(
                    AccountChannel.account_id == account.id, AccountChannel.is_default_publish.is_(True)
                )
            )
            link = AccountChannel(
                account_id=account.id, channel_id=channel.id, is_default_publish=has_default is None
            )
            session.add(link)
            session.flush()
            audit.record(
                session,
                actor,
                "account.channel_linked",
                target_type="account",
                target_id=account.id,
                ip=ip,
                channel_id=str(channel.id),
            )
        links.append(link)
    return links


def account_links(session: Session, actor: Actor, account_id: uuid.UUID) -> list[AccountChannel]:
    account = _own_account(session, actor, account_id)
    return list(
        session.scalars(
            select(AccountChannel)
            .where(AccountChannel.account_id == account.id)
            .order_by(AccountChannel.created_at, AccountChannel.id)
        )
    )


def _link(session: Session, actor: Actor, account_id: uuid.UUID, channel_id: uuid.UUID) -> AccountChannel:
    account = _own_account(session, actor, account_id)
    link = session.scalar(
        select(AccountChannel).where(
            AccountChannel.account_id == account.id, AccountChannel.channel_id == channel_id
        )
    )
    if link is None:
        raise not_found("Channel link")
    return link


def update_link(
    session: Session,
    actor: Actor,
    account_id: uuid.UUID,
    channel_id: uuid.UUID,
    *,
    is_default_publish: bool | None = None,
    is_default_collect: bool | None = None,
    ip: str | None = None,
) -> AccountChannel:
    """Set or clear the account's default publish / collect channel; one of each per account."""
    link = _link(session, actor, account_id, channel_id)
    for column, value in (
        (AccountChannel.is_default_publish, is_default_publish),
        (AccountChannel.is_default_collect, is_default_collect),
    ):
        if value is None:
            continue
        if value:
            session.execute(
                update(AccountChannel)
                .where(AccountChannel.account_id == link.account_id, AccountChannel.id != link.id)
                .values({column.key: False})
            )
        setattr(link, column.key, value)
    audit.record(
        session,
        actor,
        "account.channel_updated",
        target_type="account",
        target_id=link.account_id,
        ip=ip,
        channel_id=str(channel_id),
    )
    return link


def unlink(
    session: Session, actor: Actor, account_id: uuid.UUID, channel_id: uuid.UUID, *, ip: str | None = None
) -> None:
    """Without a default publish channel the account publishes through the manual channel again."""
    link = _link(session, actor, account_id, channel_id)
    session.delete(link)
    audit.record(
        session,
        actor,
        "account.channel_unlinked",
        target_type="account",
        target_id=link.account_id,
        ip=ip,
        channel_id=str(channel_id),
    )
