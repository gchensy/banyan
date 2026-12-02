"""Platform accounts and their profiles (docs/04). P1 has manual accounts only; channels link later."""

import uuid
from dataclasses import dataclass

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit
from ..actors import Actor
from ..clock import utcnow
from ..errors import ApiError, not_found
from ..models import Account, AccountChannel
from ..platforms.registry import get_platform
from .scope import get_owned, owned

EDITABLE = ("handle", "display_name", "avatar_url", "profile_url", "positioning", "cadence", "notes")


@dataclass(frozen=True)
class AccountFilter:
    platform: str | None = None
    status: str | None = None
    limit: int = 20
    offset: int = 0


def _check_platform(code: str) -> None:
    if get_platform(code) is None:
        raise ApiError(422, "UNKNOWN_PLATFORM", f"Unknown platform '{code}'", {"platform": code})


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


def _ensure_handle_free(
    session: Session, actor: Actor, platform: str, handle: str | None, exclude: uuid.UUID | None
) -> None:
    if handle is None:
        return
    query = owned(
        select(Account.id).where(
            Account.platform_code == platform, Account.handle == handle, Account.deleted_at.is_(None)
        ),
        Account.owner_id,
        actor,
    )
    if exclude is not None:
        query = query.where(Account.id != exclude)
    if session.scalar(query) is not None:
        raise ApiError(409, "ACCOUNT_EXISTS", f"You already have {platform} account '{handle}'")


def _make_default(session: Session, account: Account) -> None:
    """At most one default per user and platform: clearing the others first keeps the partial unique
    index satisfied at every step."""
    session.execute(
        update(Account)
        .where(
            Account.owner_id == account.owner_id,
            Account.platform_code == account.platform_code,
            Account.id != account.id,
            Account.is_default.is_(True),
        )
        .values(is_default=False)
    )
    session.flush()
    account.is_default = True


def _flush(session: Session) -> None:
    """The checks above are read-then-write; on PostgreSQL two requests can both pass them. The
    partial unique indexes catch the loser, which gets a 409 instead of a 500."""
    try:
        session.flush()
    except IntegrityError as error:
        raise ApiError(
            409, "ACCOUNT_CONFLICT", "Another change to these accounts happened at the same time; try again"
        ) from error


def _profile_url(platform: str, handle: str | None) -> str | None:
    capability = get_platform(platform)
    if capability is None or handle is None:
        return None
    return capability.profile_url_template.format(handle=handle.lstrip("@"))


def list_accounts(session: Session, actor: Actor, flt: AccountFilter) -> tuple[list[Account], int]:
    query = owned(select(Account).where(Account.deleted_at.is_(None)), Account.owner_id, actor)
    if flt.platform is not None:
        query = query.where(Account.platform_code == flt.platform)
    if flt.status is not None:
        query = query.where(Account.status == flt.status)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.order_by(Account.platform_code, Account.created_at, Account.id)
        .limit(flt.limit)
        .offset(flt.offset)
    ).all()
    return list(rows), total


def get_account(session: Session, actor: Actor, account_id: uuid.UUID) -> Account:
    account = get_owned(session, Account, account_id, Account.owner_id, actor, what="Account")
    if account.deleted_at is not None:
        raise not_found("Account")
    return account


def create_account(
    session: Session,
    actor: Actor,
    *,
    platform: str,
    display_name: str,
    ip: str | None = None,
    **fields: str | None,
) -> Account:
    _check_platform(platform)
    handle = _clean(fields.get("handle"))
    _ensure_handle_free(session, actor, platform, handle, None)
    account = Account(
        owner_id=actor.user_id,
        platform_code=platform,
        handle=handle,
        display_name=display_name.strip() or handle or platform,
        avatar_url=_clean(fields.get("avatar_url")),
        profile_url=_clean(fields.get("profile_url")) or _profile_url(platform, handle),
        positioning=(fields.get("positioning") or "").strip(),
        cadence=(fields.get("cadence") or "").strip(),
        notes=_clean(fields.get("notes")),
    )
    has_default = session.scalar(
        select(Account.id).where(
            Account.owner_id == actor.user_id,
            Account.platform_code == platform,
            Account.is_default.is_(True),
            Account.deleted_at.is_(None),
        )
    )
    account.is_default = has_default is None  # the first account on a platform is its default
    session.add(account)
    _flush(session)
    audit.record(
        session,
        actor,
        "account.created",
        target_type="account",
        target_id=account.id,
        ip=ip,
        platform=platform,
    )
    return account


def update_account(
    session: Session,
    actor: Actor,
    account_id: uuid.UUID,
    changes: dict[str, object],
    *,
    ip: str | None = None,
) -> Account:
    account = get_account(session, actor, account_id)
    old_handle = account.handle
    applied: list[str] = []
    for name in EDITABLE:
        if name not in changes:
            continue
        raw = changes[name]
        value: str | None = raw if isinstance(raw, str) or raw is None else str(raw)
        if name in ("positioning", "cadence"):
            value = (value or "").strip()
        elif name == "display_name":
            value = (value or "").strip() or account.display_name
        else:
            value = _clean(value)
        if name == "handle":
            _ensure_handle_free(session, actor, account.platform_code, value, account.id)
        if getattr(account, name) != value:
            setattr(account, name, value)
            applied.append(name)
    if (
        account.handle != old_handle
        and "profile_url" not in changes
        and account.profile_url == _profile_url(account.platform_code, old_handle)
    ):
        # The link was derived from the old handle, so it follows the new one.
        account.profile_url = _profile_url(account.platform_code, account.handle)
        applied.append("profile_url")
    if "status" in changes and changes["status"] != account.status:
        # People may switch an account off and on; expiring/expired come from health checks.
        if changes["status"] not in ("active", "disabled"):
            raise ApiError(422, "INVALID_STATUS", "Only 'active' or 'disabled' can be set by hand")
        account.status = str(changes["status"])
        applied.append("status")
    if changes.get("is_default") is True and not account.is_default:
        _make_default(session, account)
        applied.append("is_default")
    elif changes.get("is_default") is False and account.is_default:
        account.is_default = False
        applied.append("is_default")
    _flush(session)
    if applied:
        audit.record(
            session,
            actor,
            "account.updated",
            target_type="account",
            target_id=account.id,
            ip=ip,
            fields=sorted(applied),
        )
    return account


def delete_account(session: Session, actor: Actor, account_id: uuid.UUID, *, ip: str | None = None) -> None:
    """Soft delete: history and snapshots stay for analytics; channel links (and, later, stored
    credentials) go at once (docs/11 §4)."""
    account = get_account(session, actor, account_id)
    was_default = account.is_default
    account.deleted_at = utcnow()
    account.is_default = False
    session.flush()
    if was_default:
        # Hand the default to the oldest remaining account, active ones first, so publishing
        # without a chosen account keeps working.
        successor = session.scalar(
            owned(
                select(Account).where(
                    Account.platform_code == account.platform_code, Account.deleted_at.is_(None)
                ),
                Account.owner_id,
                actor,
            ).order_by((Account.status == "active").desc(), Account.created_at, Account.id)
        )
        if successor is not None:
            successor.is_default = True
    for link in session.scalars(select(AccountChannel).where(AccountChannel.account_id == account.id)):
        session.delete(link)
    audit.record(session, actor, "account.deleted", target_type="account", target_id=account.id, ip=ip)
