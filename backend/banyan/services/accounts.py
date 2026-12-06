"""Platform accounts, profiles, and encrypted credentials (docs/04, docs/11 §1 & §4)."""

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from cryptography.fernet import InvalidToken
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit
from ..actors import Actor
from ..clock import utcnow
from ..crypto import Cipher
from ..db.base import Database
from ..errors import ApiError, not_found
from ..ids import new_id
from ..models import CREDENTIAL_KINDS, Account, AccountChannel, AccountCredential, Channel, Job
from ..platforms.registry import get_platform
from . import webhooks
from .scope import get_owned, owned

EDITABLE = ("handle", "display_name", "avatar_url", "profile_url", "positioning", "cadence", "notes")
_MAX_SECRET_KEYS = 20
_MAX_SECRET_VALUE_LEN = 8192
_FORBIDDEN_META_KEYS = frozenset(
    {
        "bearer_token",
        "oauth2_access_token",
        "api_key",
        "consumer_key",
        "api_secret",
        "consumer_secret",
        "access_token",
        "oauth_token",
        "access_token_secret",
        "oauth_token_secret",
        "secret",
        "token",
        "password",
        "cookie",
    }
)


class CredentialDecryptError(RuntimeError):
    """Stored account credentials could not be decrypted with the current BANYAN_ENCRYPTION_KEY."""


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
    """Soft delete: history and snapshots stay for analytics; stored credentials are immediately
    physically deleted and channel links are removed (docs/11 §4)."""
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
    session.execute(delete(AccountCredential).where(AccountCredential.account_id == account.id))
    session.execute(delete(AccountChannel).where(AccountChannel.account_id == account.id))
    audit.record(session, actor, "account.deleted", target_type="account", target_id=account.id, ip=ip)


# --- encrypted account credentials (docs/03 §4.B, docs/11 §1 & §4) -------------------------------


def _aware_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _clean_secret_payload(platform: str, secret: Mapping[str, str]) -> tuple[dict[str, str], str | None]:
    if not secret or len(secret) > _MAX_SECRET_KEYS:
        raise ApiError(
            422,
            "INVALID_CREDENTIALS",
            f"Provide 1 to {_MAX_SECRET_KEYS} credential fields",
        )
    cleaned: dict[str, str] = {}
    for raw_key, raw_val in secret.items():
        key = raw_key.strip()
        if not key or len(key) > 64 or "\x00" in key:
            raise ApiError(422, "INVALID_CREDENTIALS", "Credential keys must be non-empty strings")
        if not isinstance(raw_val, str) or not raw_val.strip() or "\x00" in raw_val:
            raise ApiError(422, "INVALID_CREDENTIALS", f"Credential field '{key}' must be non-empty")
        val = raw_val.strip()
        if len(val) > _MAX_SECRET_VALUE_LEN:
            raise ApiError(422, "INVALID_CREDENTIALS", f"Credential field '{key}' is too long")
        cleaned[key] = val

    auth_mode: str | None = None
    if platform == "x":
        api_key = cleaned.get("api_key") or cleaned.get("consumer_key")
        api_secret = cleaned.get("api_secret") or cleaned.get("consumer_secret")
        access_token = cleaned.get("access_token") or cleaned.get("oauth_token")
        access_secret = cleaned.get("access_token_secret") or cleaned.get("oauth_token_secret")
        bearer = cleaned.get("bearer_token") or cleaned.get("oauth2_access_token")
        has_any_oauth1 = any(v is not None for v in (api_key, api_secret, access_secret))
        if has_any_oauth1:
            if not (api_key and api_secret and access_token and access_secret):
                raise ApiError(
                    422,
                    "INVALID_CREDENTIALS",
                    "X OAuth 1.0a credentials require api_key, api_secret, access_token, and "
                    "access_token_secret",
                )
            auth_mode = "oauth1a"
        elif bearer or access_token:
            auth_mode = "oauth2"
        else:
            raise ApiError(
                422,
                "INVALID_CREDENTIALS",
                "X credentials require bearer_token / access_token (OAuth 2.0) or OAuth 1.0a keys",
            )
    return cleaned, auth_mode


def _safe_credential_meta(
    raw_meta: Mapping[str, Any] | None, *, secret_keys: list[str], auth_mode: str | None
) -> dict[str, Any]:
    safe: dict[str, Any] = {}
    if raw_meta:
        for key, value in raw_meta.items():
            if not isinstance(key, str) or not key.strip():
                continue
            if key.strip().lower() in _FORBIDDEN_META_KEYS:
                raise ApiError(
                    422,
                    "INVALID_CREDENTIALS",
                    f"Sensitive field '{key}' belongs in secret, not meta",
                )
            safe[key.strip()] = value
    safe["secret_keys"] = sorted(secret_keys)
    if auth_mode is not None:
        safe["auth_mode"] = auth_mode
    return safe


def set_credentials(
    session: Session,
    actor: Actor,
    cipher: Cipher,
    account_id: uuid.UUID,
    *,
    kind: str,
    secret: Mapping[str, str],
    meta: Mapping[str, Any] | None = None,
    expires_at: datetime | None = None,
    ip: str | None = None,
) -> Account:
    """Encrypt and store (or replace/rotate) credentials for an account. Never exposes plaintext."""
    if kind not in CREDENTIAL_KINDS:
        raise ApiError(422, "INVALID_CREDENTIALS", f"Unsupported credential kind '{kind}'")
    account = get_account(session, actor, account_id)
    cleaned_secret, auth_mode = _clean_secret_payload(account.platform_code, secret)
    safe_meta = _safe_credential_meta(meta, secret_keys=list(cleaned_secret), auth_mode=auth_mode)
    ciphertext = cipher.encrypt(json.dumps(cleaned_secret, ensure_ascii=False, separators=(",", ":")))
    expires = _aware_utc(expires_at)
    now = utcnow()

    existing_rows = list(
        session.scalars(
            select(AccountCredential)
            .where(AccountCredential.account_id == account.id)
            .order_by(AccountCredential.created_at.desc(), AccountCredential.id.desc())
        )
    )
    rotated = bool(existing_rows)
    if existing_rows:
        primary = existing_rows[0]
        primary.kind = kind
        primary.secret_enc = ciphertext
        primary.meta = safe_meta
        primary.expires_at = expires
        primary.rotated_at = now
        for extra in existing_rows[1:]:
            session.delete(extra)
    else:
        session.add(
            AccountCredential(
                id=new_id(),
                account_id=account.id,
                kind=kind,
                secret_enc=ciphertext,
                meta=safe_meta,
                expires_at=expires,
                created_at=now,
                rotated_at=None,
            )
        )
    session.flush()
    session.refresh(account, ["credentials"])
    audit.record(
        session,
        actor,
        "account.credentials_set",
        target_type="account",
        target_id=account.id,
        ip=ip,
        kind=kind,
        rotated=rotated,
        has_expiry=expires is not None,
    )
    return account


def delete_credentials(
    session: Session,
    actor: Actor,
    account_id: uuid.UUID,
    *,
    ip: str | None = None,
) -> None:
    """Physically delete any stored credentials for an account (docs/11 §4)."""
    account = get_account(session, actor, account_id)
    existed = (
        session.scalar(
            select(AccountCredential.id).where(AccountCredential.account_id == account.id).limit(1)
        )
        is not None
    )
    session.execute(delete(AccountCredential).where(AccountCredential.account_id == account.id))
    session.flush()
    session.expire(account, ["credentials"])
    if existed:
        audit.record(
            session,
            actor,
            "account.credentials_deleted",
            target_type="account",
            target_id=account.id,
            ip=ip,
        )


def decrypt_credentials(session: Session, cipher: Cipher | None, account_id: uuid.UUID) -> dict[str, Any]:
    """Read and decrypt the active credentials JSON for ``account_id`` (empty dict if none)."""
    row = session.scalar(
        select(AccountCredential)
        .where(AccountCredential.account_id == account_id)
        .order_by(AccountCredential.created_at.desc(), AccountCredential.id.desc())
        .limit(1)
    )
    if row is None or not row.secret_enc:
        return {}
    if cipher is None:
        raise CredentialDecryptError("Encryption key is not configured to decrypt account credentials")
    try:
        raw = cipher.decrypt(row.secret_enc)
    except InvalidToken as error:
        raise CredentialDecryptError(
            "Could not decrypt account credentials; check BANYAN_ENCRYPTION_KEY"
        ) from error
    try:
        parsed = json.loads(raw)
    except ValueError as error:
        raise CredentialDecryptError("Stored account credentials payload is not valid JSON") from error
    return dict(parsed) if isinstance(parsed, dict) else {}


# --- account health checks (docs/04 §4) ----------------------------------------------------------


@dataclass(frozen=True)
class AccountHealthTicket:
    """Plain snapshot for checking one account's health outside any database session."""

    account_id: uuid.UUID
    platform: str
    handle: str | None
    status: str
    channel_id: uuid.UUID | None = None
    channel_kind: str | None = None
    channel_config: dict[str, Any] = None  # type: ignore[assignment]
    channel_secrets: dict[str, Any] = None  # type: ignore[assignment]
    credentials: dict[str, Any] = None  # type: ignore[assignment]
    remote_account_id: str | None = None
    link_id: uuid.UUID | None = None
    skipped_reason: str | None = None

    def __post_init__(self) -> None:
        if self.channel_config is None:
            object.__setattr__(self, "channel_config", {})
        if self.channel_secrets is None:
            object.__setattr__(self, "channel_secrets", {})
        if self.credentials is None:
            object.__setattr__(self, "credentials", {})

    def __repr__(self) -> str:
        return (
            f"AccountHealthTicket(account_id={self.account_id!r}, platform={self.platform!r}, "
            f"channel_kind={self.channel_kind!r}, skipped_reason={self.skipped_reason!r})"
        )


def _decrypt_json(cipher: Cipher | None, ciphertext: str | None, *, what: str) -> dict[str, Any]:
    if not ciphertext:
        return {}
    if cipher is None:
        raise CredentialDecryptError(f"Encryption key is not configured to decrypt {what}")
    try:
        raw = cipher.decrypt(ciphertext)
    except InvalidToken as error:
        raise CredentialDecryptError(f"Could not decrypt {what}; check BANYAN_ENCRYPTION_KEY") from error
    try:
        parsed = json.loads(raw)
    except ValueError as error:
        raise CredentialDecryptError(f"Stored {what} payload is not valid JSON") from error
    return dict(parsed) if isinstance(parsed, dict) else {}


def _filter_capabilities_for_platform(platform: str, capabilities: list[str]) -> list[str]:
    capability = get_platform(platform)
    high_risk = capability is None or capability.risk_level == "high"
    out: list[str] = []
    for cap in capabilities:
        if high_risk and (cap == "publish" or cap.startswith("publish:")):
            continue
        if cap not in out:
            out.append(cap)
    return out


def needs_health_check_enqueue(db: Database, idempotency_key: str) -> bool:
    """Read-only check: skip write lock if this 6h bucket already exists or no candidates exist."""
    with db.read_session() as session:
        existing = session.scalar(select(Job.id).where(Job.idempotency_key == idempotency_key).limit(1))
        if existing is not None:
            return False
        linked = session.scalar(
            select(Account.id)
            .join(AccountChannel, AccountChannel.account_id == Account.id)
            .join(Channel, Channel.id == AccountChannel.channel_id)
            .where(
                Account.deleted_at.is_(None),
                Account.status != "disabled",
                Channel.enabled.is_(True),
                Channel.kind.in_(("api", "mcp")),
            )
            .limit(1)
        )
        if linked is not None:
            return True
        with_creds = session.scalar(
            select(Account.id)
            .join(AccountCredential, AccountCredential.account_id == Account.id)
            .where(Account.deleted_at.is_(None), Account.status != "disabled")
            .limit(1)
        )
        return with_creds is not None


def has_health_check_candidates(db: Database) -> bool:
    """Fast read-only check so idle instances with only manual/extension accounts take no write lock."""
    with db.read_session() as session:
        linked = session.scalar(
            select(Account.id)
            .join(AccountChannel, AccountChannel.account_id == Account.id)
            .join(Channel, Channel.id == AccountChannel.channel_id)
            .where(
                Account.deleted_at.is_(None),
                Account.status != "disabled",
                Channel.enabled.is_(True),
                Channel.kind.in_(("api", "mcp")),
            )
            .limit(1)
        )
        if linked is not None:
            return True
        with_creds = session.scalar(
            select(Account.id)
            .join(AccountCredential, AccountCredential.account_id == Account.id)
            .where(Account.deleted_at.is_(None), Account.status != "disabled")
            .limit(1)
        )
        return with_creds is not None


def health_check_candidate_ids(db: Database) -> list[uuid.UUID]:
    """Return non-deleted, non-disabled accounts linked to enabled api/mcp channels or credentials."""
    with db.read_session() as session:
        linked_ids = list(
            session.scalars(
                select(Account.id)
                .join(AccountChannel, AccountChannel.account_id == Account.id)
                .join(Channel, Channel.id == AccountChannel.channel_id)
                .where(
                    Account.deleted_at.is_(None),
                    Account.status != "disabled",
                    Channel.enabled.is_(True),
                    Channel.kind.in_(("api", "mcp")),
                )
                .order_by(Account.created_at, Account.id)
            )
        )
        cred_ids = list(
            session.scalars(
                select(Account.id)
                .join(AccountCredential, AccountCredential.account_id == Account.id)
                .where(Account.deleted_at.is_(None), Account.status != "disabled")
                .order_by(Account.created_at, Account.id)
            )
        )
    return list(dict.fromkeys([*linked_ids, *cred_ids]))


def prepare_health_ticket(
    db: Database,
    account_id: uuid.UUID,
    *,
    actor: Actor | None = None,
    cipher: Cipher | None = None,
) -> AccountHealthTicket | None:
    """Read account, credentials, and linked api/mcp channel config in a short read-only session."""
    with db.read_session() as session:
        account: Account | None
        if actor is not None:
            account = get_account(session, actor, account_id)
        else:
            account = session.get(Account, account_id)
            if account is None or account.deleted_at is not None:
                return None

        if account.status == "disabled":
            return AccountHealthTicket(
                account_id=account.id,
                platform=account.platform_code,
                handle=account.handle,
                status=account.status,
                skipped_reason="account_disabled",
            )

        links = list(
            session.scalars(
                select(AccountChannel)
                .join(Channel, Channel.id == AccountChannel.channel_id)
                .where(
                    AccountChannel.account_id == account.id,
                    Channel.enabled.is_(True),
                    Channel.kind.in_(("api", "mcp")),
                )
                .order_by(
                    (Channel.kind == "api").desc(),
                    AccountChannel.is_default_publish.desc(),
                    AccountChannel.is_default_collect.desc(),
                    AccountChannel.created_at,
                )
            )
        )
        creds = decrypt_credentials(session, cipher, account.id)

        if links:
            link = links[0]
            channel = link.channel
            channel_secrets = _decrypt_json(cipher, channel.config_enc, what="channel secrets")
            return AccountHealthTicket(
                account_id=account.id,
                platform=account.platform_code,
                handle=account.handle,
                status=account.status,
                channel_id=channel.id,
                channel_kind=channel.kind,
                channel_config=dict(channel.config_public),
                channel_secrets=channel_secrets,
                credentials=creds,
                remote_account_id=link.remote_account_id,
                link_id=link.id,
            )

        if creds and account.platform_code == "x":
            return AccountHealthTicket(
                account_id=account.id,
                platform=account.platform_code,
                handle=account.handle,
                status=account.status,
                channel_kind="api",
                credentials=creds,
            )

        return AccountHealthTicket(
            account_id=account.id,
            platform=account.platform_code,
            handle=account.handle,
            status=account.status,
            skipped_reason="manual_or_extension_only",
        )


def record_health_result(
    db: Database,
    account_id: uuid.UUID,
    *,
    link_id: uuid.UUID | None,
    channel_id: uuid.UUID | None,
    account_status: str | None,
    channel_health_status: str | None,
    error: str | None,
    capabilities: list[str] | None,
    remote_account_id: str | None = None,
    audit_actor: Actor | None = None,
    audit_ip: str | None = None,
) -> tuple[Account | None, str, list[str]]:
    """Persist account health result in a short write session and emit ``account.expired`` on transition."""
    now = utcnow()
    with db.session() as session:
        account = session.get(Account, account_id)
        if account is None or account.deleted_at is not None:
            return None, "disabled", []
        previous_status = account.status
        if account.status != "disabled":
            if account_status == "active":
                account.status = "active"
                account.last_verified_at = now
            elif account_status in ("expiring", "expired"):
                account.status = account_status

        updated_caps: list[str] = []
        channel: Channel | None = session.get(Channel, channel_id) if channel_id is not None else None
        if channel is not None and channel_health_status in ("ok", "degraded", "down", "unknown"):
            # On an ``api`` channel, 401/403 (``account_status == "expired"``) is a per-account token
            # failure rather than a channel-wide outage: never mark a shared ``api`` channel ``down``
            # because one user's token expired.
            if not (channel.kind == "api" and account_status == "expired"):
                channel.health_status = channel_health_status
                channel.health_checked_at = now
                channel.health_error = error[:500] if error else None

        if link_id is not None:
            link = session.get(AccountChannel, link_id)
            if link is not None:
                if capabilities is not None:
                    updated_caps = _filter_capabilities_for_platform(account.platform_code, capabilities)
                    link.capabilities = updated_caps
                else:
                    updated_caps = list(link.capabilities)
                if remote_account_id and not link.remote_account_id:
                    taken = session.scalar(
                        select(AccountChannel.id).where(
                            AccountChannel.channel_id == link.channel_id,
                            AccountChannel.remote_account_id == remote_account_id,
                        )
                    )
                    if taken is None:
                        link.remote_account_id = remote_account_id

        if previous_status != "expired" and account.status == "expired":
            webhooks.emit_account_event(
                session,
                "account.expired",
                account,
                previous_status=previous_status,
                channel=channel,
                error=error[:500] if error else None,
            )

        if audit_actor is not None or account.status != previous_status:
            audit.record(
                session,
                audit_actor,
                "account.health_checked",
                target_type="account",
                target_id=account.id,
                ip=audit_ip,
                previous_status=previous_status,
                status=account.status,
                channel_id=str(channel_id) if channel_id else None,
                channel_kind=channel.kind if channel else None,
            )
        session.flush()
        session.refresh(account, ["credentials"])
        session.commit()
        return account, previous_status, updated_caps
