"""Channels (docs/03 §4.B, §8; docs/04 §2 & §4; docs/05 §5.3–§5.4; docs/08 §4.1 & §5).

The built-in manual channel is everyone's and nobody's to change. Extension channels are self-owned
by any member (services/extension.py). MCP and API channels are admin-only, and creating or updating
a ``stdio`` MCP channel is strictly ``HUMAN_ONLY`` with explicit risk acknowledgement.
"""

import json
import math
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from cryptography.fernet import InvalidToken
from sqlalchemy import ColumnElement, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit
from ..actors import Actor
from ..clock import utcnow
from ..crypto import Cipher
from ..db.base import Database
from ..errors import ApiError, forbidden, human_only, not_found
from ..ids import new_id
from ..models import (
    CONTENT_TYPES,
    MANUAL_CHANNEL_ID,
    Account,
    AccountChannel,
    AccountCredential,
    Channel,
    ExtensionTask,
    PublishTarget,
)
from ..platforms.registry import get_platform
from . import accounts as account_service
from .scope import owned

MAX_LINKS = 50  # accounts linked in one request
SUBMITTING_CHANNELS = ("mcp", "api")
_EXTENSION_PRIVATE_KEYS = frozenset({"pairing_code_sha256", "pairing_expires_at", "credential_sha256"})
_MAX_URL_LEN = 1000
_MAX_TIMEOUT_S = 600.0
_MAX_CONCURRENCY = 2
_MAX_TOOL_MAP_ENTRIES = 50
_MAX_ARGS = 100
_MAX_SECRET_ENTRIES = 64
_MAX_SECRET_VALUE_LEN = 8192


class ChannelSecretDecryptError(RuntimeError):
    """Stored channel secrets could not be decrypted with the current BANYAN_ENCRYPTION_KEY."""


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


# --- config & secret helpers ---------------------------------------------------------------------


def sanitize_public_config(kind: str, config_public: Mapping[str, Any]) -> dict[str, Any]:
    """Strip internal extension hashes before returning ``config_public`` in API responses."""
    if kind == "extension":
        return {k: v for k, v in config_public.items() if k not in _EXTENSION_PRIVATE_KEYS}
    return dict(config_public)


def decrypt_channel_secrets(cipher: Cipher | None, config_enc: str | None) -> dict[str, Any]:
    if not config_enc:
        return {}
    if cipher is None:
        raise ChannelSecretDecryptError("Encryption key is not configured to decrypt channel secrets")
    try:
        raw = cipher.decrypt(config_enc)
    except InvalidToken as error:
        raise ChannelSecretDecryptError(
            "Could not decrypt channel secrets; check BANYAN_ENCRYPTION_KEY"
        ) from error
    try:
        parsed = json.loads(raw)
    except ValueError as error:
        raise ChannelSecretDecryptError("Stored channel secrets payload is not valid JSON") from error
    return dict(parsed) if isinstance(parsed, dict) else {}


def secret_key_names(cipher: Cipher | None, config_enc: str | None) -> list[str]:
    """Return sorted masked key names (e.g. ``env.API_TOKEN``, ``headers.Authorization``), never values."""
    if not config_enc or cipher is None:
        return []
    try:
        parsed = decrypt_channel_secrets(cipher, config_enc)
    except ChannelSecretDecryptError:
        return []
    names: list[str] = []
    for key, value in parsed.items():
        if key in ("env", "headers") and isinstance(value, Mapping):
            for nested in value:
                names.append(f"{key}.{nested}")
        else:
            names.append(str(key))
    return sorted(names)


def _clean_http_url_syntax(raw_url: str, *, field_name: str = "url") -> str:
    url = raw_url.strip()
    if not url or len(url) > _MAX_URL_LEN:
        raise ApiError(422, "INVALID_CHANNEL_CONFIG", f"{field_name} must be 1 to {_MAX_URL_LEN} chars")
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in url):
        raise ApiError(422, "INVALID_CHANNEL_CONFIG", f"{field_name} must not contain whitespace")
    parts = urlsplit(url)
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc or not parts.hostname:
        raise ApiError(422, "INVALID_CHANNEL_CONFIG", f"{field_name} must be a valid http(s) URL")
    if parts.username is not None or parts.password is not None:
        raise ApiError(422, "INVALID_CHANNEL_CONFIG", f"{field_name} must not contain embedded credentials")
    return url


def _validate_timeout(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ApiError(422, "INVALID_CHANNEL_CONFIG", "timeout_s must be a positive number")
    fval = float(value)
    if not math.isfinite(fval) or fval < 1.0 or fval > _MAX_TIMEOUT_S:
        raise ApiError(
            422, "INVALID_CHANNEL_CONFIG", f"timeout_s must be between 1 and {_MAX_TIMEOUT_S:g} seconds"
        )
    return fval


def validate_mcp_config(raw: Mapping[str, Any], *, validated_http_url: str | None = None) -> dict[str, Any]:
    """Validate and canonicalize ``config_public`` for an MCP channel (docs/05 §5.3, docs/08 §5)."""
    transport = str(raw.get("transport") or "").strip().lower()
    if transport not in ("stdio", "http"):
        raise ApiError(422, "INVALID_CHANNEL_CONFIG", "MCP transport must be 'stdio' or 'http'")

    cleaned: dict[str, Any] = {"transport": transport}
    if transport == "stdio":
        command = raw.get("command")
        if not isinstance(command, str) or not command.strip() or "\x00" in command or len(command) > 1000:
            raise ApiError(422, "INVALID_CHANNEL_CONFIG", "stdio MCP channels require a non-empty 'command'")
        cleaned["command"] = command.strip()

        raw_args = raw.get("args", [])
        if not isinstance(raw_args, list) or len(raw_args) > _MAX_ARGS:
            raise ApiError(422, "INVALID_CHANNEL_CONFIG", f"args must be a list of at most {_MAX_ARGS} items")
        args: list[str] = []
        for item in raw_args:
            if not isinstance(item, str) or "\x00" in item or len(item) > 2000:
                raise ApiError(422, "INVALID_CHANNEL_CONFIG", "Each stdio arg must be a valid string")
            args.append(item)
        cleaned["args"] = args

        cwd = raw.get("cwd")
        if cwd is not None:
            if not isinstance(cwd, str) or not cwd.strip() or "\x00" in cwd or len(cwd) > 1000:
                raise ApiError(422, "INVALID_CHANNEL_CONFIG", "cwd must be a non-empty path string")
            cleaned["cwd"] = cwd.strip()
        cleaned["allow_stdio"] = bool(raw.get("allow_stdio", True))
    else:
        raw_url = validated_http_url if validated_http_url is not None else raw.get("url")
        if not isinstance(raw_url, str) or not raw_url.strip():
            raise ApiError(422, "INVALID_CHANNEL_CONFIG", "http MCP channels require a 'url'")
        cleaned["url"] = _clean_http_url_syntax(raw_url, field_name="url")
        cleaned["allow_private_network"] = bool(raw.get("allow_private_network", False))

    if raw.get("platform") is not None:
        platform = str(raw["platform"]).strip()
        if platform:
            if get_platform(platform) is None:
                raise ApiError(
                    422, "UNKNOWN_PLATFORM", f"Unknown platform '{platform}'", {"platform": platform}
                )
            cleaned["platform"] = platform

    if "tool_map" in raw and raw["tool_map"] is not None:
        raw_tm = raw["tool_map"]
        if not isinstance(raw_tm, Mapping) or len(raw_tm) > _MAX_TOOL_MAP_ENTRIES:
            raise ApiError(
                422, "INVALID_CHANNEL_CONFIG", "tool_map must be a mapping of capability -> tool name"
            )
        tool_map: dict[str, str] = {}
        for k, v in raw_tm.items():
            if not isinstance(k, str) or not k.strip() or not isinstance(v, str) or not v.strip():
                raise ApiError(
                    422, "INVALID_CHANNEL_CONFIG", "tool_map keys and values must be non-empty strings"
                )
            tool_map[k.strip()] = v.strip()
        cleaned["tool_map"] = tool_map
    else:
        cleaned["tool_map"] = {}

    if "content_types" in raw and raw["content_types"] is not None:
        raw_cts = raw["content_types"]
        if not isinstance(raw_cts, list):
            raise ApiError(422, "INVALID_CHANNEL_CONFIG", "content_types must be a list")
        cts: list[str] = []
        for ct in raw_cts:
            if not isinstance(ct, str) or ct not in CONTENT_TYPES:
                raise ApiError(422, "INVALID_CHANNEL_CONFIG", f"Unknown content_type {ct!r}")
            if ct not in cts:
                cts.append(ct)
        cleaned["content_types"] = cts

    if "timeout_s" in raw and raw["timeout_s"] is not None:
        cleaned["timeout_s"] = _validate_timeout(raw["timeout_s"])

    if "max_concurrency" in raw and raw["max_concurrency"] is not None:
        conc = raw["max_concurrency"]
        if isinstance(conc, bool) or not isinstance(conc, int) or not 1 <= conc <= _MAX_CONCURRENCY:
            raise ApiError(
                422,
                "INVALID_CHANNEL_CONFIG",
                f"max_concurrency must be an integer from 1 to {_MAX_CONCURRENCY}",
            )
        cleaned["max_concurrency"] = conc

    if "protocol_version" in raw and raw["protocol_version"] is not None:
        pv = raw["protocol_version"]
        if not isinstance(pv, str) or not pv.strip() or len(pv.strip()) > 40:
            raise ApiError(422, "INVALID_CHANNEL_CONFIG", "protocol_version must be a short string")
        cleaned["protocol_version"] = pv.strip()

    return cleaned


def validate_api_config(
    raw: Mapping[str, Any],
    *,
    validated_api_base_url: str | None = None,
    validated_upload_base_url: str | None = None,
) -> dict[str, Any]:
    """Validate and canonicalize ``config_public`` for an official API channel (X only, docs/05 §5.4)."""
    platform = str(raw.get("platform") or "x").strip() or "x"
    if platform != "x":
        raise ApiError(
            422,
            "UNSUPPORTED_PLATFORM",
            f"Official API channels only support platform 'x', got '{platform}'",
            {"platform": platform},
        )
    cleaned: dict[str, Any] = {"platform": "x"}
    raw_api_url = validated_api_base_url if validated_api_base_url is not None else raw.get("api_base_url")
    if raw_api_url is not None:
        if not isinstance(raw_api_url, str):
            raise ApiError(422, "INVALID_CHANNEL_CONFIG", "api_base_url must be a URL string")
        cleaned["api_base_url"] = _clean_http_url_syntax(raw_api_url, field_name="api_base_url")
    raw_upload_url = (
        validated_upload_base_url if validated_upload_base_url is not None else raw.get("upload_base_url")
    )
    if raw_upload_url is not None:
        if not isinstance(raw_upload_url, str):
            raise ApiError(422, "INVALID_CHANNEL_CONFIG", "upload_base_url must be a URL string")
        cleaned["upload_base_url"] = _clean_http_url_syntax(raw_upload_url, field_name="upload_base_url")
    if "allow_private_network" in raw:
        cleaned["allow_private_network"] = bool(raw.get("allow_private_network", False))
    if raw.get("media_upload_path") is not None:
        path = raw["media_upload_path"]
        if not isinstance(path, str) or not path.strip().startswith("/") or len(path) > 200:
            raise ApiError(422, "INVALID_CHANNEL_CONFIG", "media_upload_path must start with '/'")
        cleaned["media_upload_path"] = path.strip()
    if raw.get("timeout_s") is not None:
        cleaned["timeout_s"] = _validate_timeout(raw["timeout_s"])
    return cleaned


def validate_channel_secrets(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Validate sensitive channel secrets before Fernet encryption (env, headers, token, etc.)."""
    if len(raw) > _MAX_SECRET_ENTRIES:
        raise ApiError(
            422, "INVALID_CHANNEL_SECRETS", f"At most {_MAX_SECRET_ENTRIES} secret entries allowed"
        )
    cleaned: dict[str, Any] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not key.strip() or "\x00" in key or len(key) > 100:
            raise ApiError(422, "INVALID_CHANNEL_SECRETS", "Secret keys must be non-empty strings")
        k = key.strip()
        if k in ("env", "headers"):
            if not isinstance(value, Mapping) or len(value) > _MAX_SECRET_ENTRIES:
                raise ApiError(422, "INVALID_CHANNEL_SECRETS", f"config_secrets.{k} must be a string mapping")
            nested: dict[str, str] = {}
            for nk, nv in value.items():
                if not isinstance(nk, str) or not nk.strip() or "\x00" in nk or len(nk) > 128:
                    raise ApiError(422, "INVALID_CHANNEL_SECRETS", f"Invalid key in config_secrets.{k}")
                if k == "headers" and nk.strip().lower() == "host":
                    raise ApiError(
                        422, "INVALID_CHANNEL_SECRETS", "Cannot override Host header in channel secrets"
                    )
                if not isinstance(nv, str) or "\x00" in nv or len(nv) > _MAX_SECRET_VALUE_LEN:
                    raise ApiError(
                        422, "INVALID_CHANNEL_SECRETS", f"Invalid value for config_secrets.{k}.{nk}"
                    )
                nested[nk.strip()] = nv
            cleaned[k] = nested
        else:
            if (
                not isinstance(value, str)
                or not value.strip()
                or "\x00" in value
                or len(value) > _MAX_SECRET_VALUE_LEN
            ):
                raise ApiError(422, "INVALID_CHANNEL_SECRETS", f"Secret '{k}' must be a non-empty string")
            cleaned[k] = value.strip()
    return cleaned


def derive_capabilities(kind: str, config_public: Mapping[str, Any], platform: str) -> list[str]:
    """Compute effective channel capabilities for an account, enforcing the high-risk publish block."""
    capability = get_platform(platform)
    high_risk = capability is None or capability.risk_level == "high"
    if kind == "api":
        if platform != "x":
            return []
        return ["publish:dynamic", "publish:video", "metrics:account", "metrics:post", "account:health"]
    if kind == "mcp":
        raw_tm = config_public.get("tool_map")
        tool_map = raw_tm if isinstance(raw_tm, Mapping) else {}
        caps: list[str] = []
        if not high_risk:
            has_generic = bool(tool_map.get("publish"))
            raw_cts = config_public.get("content_types")
            types = [str(c) for c in raw_cts] if isinstance(raw_cts, list) and raw_cts else ["dynamic"]
            for ct in types:
                if tool_map.get(f"publish:{ct}") or has_generic:
                    caps.append(f"publish:{ct}")
            for key in sorted(tool_map):
                if isinstance(key, str) and key.startswith("publish:") and key not in caps:
                    caps.append(key)
        if tool_map.get("account_profile"):
            caps.append("metrics:account")
        if tool_map.get("post_metrics"):
            caps.append("metrics:post")
        if tool_map.get("check_login"):
            caps.append("account:health")
        return caps
    return []


# --- create / update / delete --------------------------------------------------------------------


def create_channel(
    session: Session,
    actor: Actor,
    cipher: Cipher,
    *,
    kind: str,
    name: str,
    is_shared: bool = False,
    enabled: bool = True,
    config_public: Mapping[str, Any] | None = None,
    config_secrets: Mapping[str, Any] | None = None,
    acknowledge_stdio_risk: bool = False,
    stdio_allowed: bool = True,
    validated_http_url: str | None = None,
    validated_api_base_url: str | None = None,
    validated_upload_base_url: str | None = None,
    ip: str | None = None,
) -> Channel:
    """Create an admin-managed ``mcp`` or ``api`` channel (docs/08 §4.1 & §5, docs/09 §2)."""
    if kind not in ("mcp", "api"):
        raise ApiError(422, "VALIDATION_FAILED", f"Unsupported channel kind '{kind}'")
    if not actor.is_admin:
        raise forbidden("Only administrators can create MCP or API channels")
    cleaned_name = name.strip()
    if not cleaned_name:
        raise ApiError(422, "VALIDATION_FAILED", "Give the channel a name")

    raw_public = dict(config_public or {})
    if kind == "mcp":
        cleaned_public = validate_mcp_config(raw_public, validated_http_url=validated_http_url)
        if cleaned_public["transport"] == "stdio":
            if not actor.is_human:
                raise human_only()
            if not acknowledge_stdio_risk:
                raise ApiError(
                    422,
                    "STDIO_RISK_ACKNOWLEDGEMENT_REQUIRED",
                    "Creating a stdio MCP channel executes local commands and requires "
                    "acknowledge_stdio_risk=true",
                )
            if not stdio_allowed:
                raise ApiError(
                    422,
                    "MCP_TRANSPORT_DISABLED",
                    "MCP stdio transport is disabled in this container runtime; use an HTTP MCP sidecar",
                )
    else:
        cleaned_public = validate_api_config(
            raw_public,
            validated_api_base_url=validated_api_base_url,
            validated_upload_base_url=validated_upload_base_url,
        )

    config_enc: str | None = None
    if config_secrets:
        cleaned_secrets = validate_channel_secrets(config_secrets)
        if cleaned_secrets:
            config_enc = cipher.encrypt(
                json.dumps(cleaned_secrets, ensure_ascii=False, separators=(",", ":"))
            )

    channel = Channel(
        id=new_id(),
        owner_id=actor.user_id,
        name=cleaned_name,
        kind=kind,
        is_shared=is_shared,
        config_public=cleaned_public,
        config_enc=config_enc,
        enabled=enabled,
        health_status="unknown",
    )
    session.add(channel)
    session.flush()
    meta: dict[str, Any] = {
        "kind": kind,
        "is_shared": is_shared,
        "has_secrets": config_enc is not None,
    }
    if kind == "mcp":
        meta["transport"] = cleaned_public["transport"]
    audit.record(
        session,
        actor,
        "channel.created",
        target_type="channel",
        target_id=channel.id,
        ip=ip,
        **meta,
    )
    return channel


def update_channel(
    session: Session,
    actor: Actor,
    channel_id: uuid.UUID,
    *,
    cipher: Cipher | None = None,
    name: str | None = None,
    enabled: bool | None = None,
    is_shared: bool | None = None,
    config_public: Mapping[str, Any] | None = None,
    has_config_public: bool = False,
    config_secrets: Mapping[str, Any] | None = None,
    has_config_secrets: bool = False,
    acknowledge_stdio_risk: bool = False,
    stdio_allowed: bool = True,
    validated_http_url: str | None = None,
    validated_api_base_url: str | None = None,
    validated_upload_base_url: str | None = None,
    ip: str | None = None,
) -> Channel:
    channel = managed_channel(session, actor, channel_id)
    if channel.kind in ("mcp", "api") and not actor.is_admin:
        raise forbidden("Only administrators can update MCP or API channels")
    if channel.kind == "extension":
        if is_shared is True or has_config_public or has_config_secrets:
            raise ApiError(
                422,
                "VALIDATION_FAILED",
                "Extension channels cannot be shared or configured with config_public/config_secrets",
            )

    if channel.kind == "mcp":
        old_transport = str(channel.config_public.get("transport") or "").strip().lower()
        new_transport = (
            str((config_public or {}).get("transport") or "").strip().lower()
            if has_config_public and config_public is not None
            else old_transport
        )
        touches_stdio = old_transport == "stdio" or new_transport == "stdio"
        if touches_stdio:
            if not actor.is_human:
                raise human_only()
            if has_config_public or has_config_secrets:
                if not acknowledge_stdio_risk:
                    raise ApiError(
                        422,
                        "STDIO_RISK_ACKNOWLEDGEMENT_REQUIRED",
                        "Updating a stdio MCP channel's command or secrets requires "
                        "acknowledge_stdio_risk=true",
                    )
                if new_transport == "stdio" and not stdio_allowed:
                    raise ApiError(
                        422,
                        "MCP_TRANSPORT_DISABLED",
                        "MCP stdio transport is disabled in this container runtime; use an HTTP MCP sidecar",
                    )

    changed: list[str] = []
    if name is not None and not name.strip():
        raise ApiError(422, "VALIDATION_FAILED", "Give the channel a name")
    if name is not None and name.strip() != channel.name:
        channel.name = name.strip()
        changed.append("name")
    if enabled is not None and enabled != channel.enabled:
        channel.enabled = enabled
        changed.append("enabled")
    if is_shared is not None and channel.kind in ("mcp", "api") and is_shared != channel.is_shared:
        channel.is_shared = is_shared
        changed.append("is_shared")
    if has_config_public:
        if config_public is None:
            raise ApiError(422, "INVALID_CHANNEL_CONFIG", "config_public cannot be null")
        if channel.kind == "mcp":
            cleaned_public = validate_mcp_config(config_public, validated_http_url=validated_http_url)
        else:
            cleaned_public = validate_api_config(
                config_public,
                validated_api_base_url=validated_api_base_url,
                validated_upload_base_url=validated_upload_base_url,
            )
        if cleaned_public != channel.config_public:
            channel.config_public = cleaned_public
            changed.append("config_public")
    if has_config_secrets:
        if not config_secrets:
            if channel.config_enc is not None:
                channel.config_enc = None
                changed.append("config_secrets")
        else:
            if cipher is None:
                raise RuntimeError("Encryption cipher is required to save channel secrets")
            cleaned_secrets = validate_channel_secrets(config_secrets)
            channel.config_enc = (
                cipher.encrypt(json.dumps(cleaned_secrets, ensure_ascii=False, separators=(",", ":")))
                if cleaned_secrets
                else None
            )
            changed.append("config_secrets")

    if changed:
        audit.record(
            session,
            actor,
            "channel.updated",
            target_type="channel",
            target_id=channel.id,
            ip=ip,
            fields=sorted(changed),
        )
    return channel


def delete_channel(session: Session, actor: Actor, channel_id: uuid.UUID, *, ip: str | None = None) -> None:
    """Only a channel nothing was ever published through: publish records point at their channel.
    Switching it off (``enabled = false``) is the way to retire one with a history."""
    channel = managed_channel(session, actor, channel_id)
    if channel.kind in ("mcp", "api") and not actor.is_admin:
        raise forbidden("Only administrators can delete MCP or API channels")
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


def _is_high_risk(platform_code: str) -> bool:
    capability = get_platform(platform_code)
    return capability is None or capability.risk_level == "high"


def link_accounts(
    session: Session,
    actor: Actor,
    channel_id: uuid.UUID,
    account_ids: Sequence[uuid.UUID],
    *,
    remote_account_ids: Mapping[uuid.UUID, str] | None = None,
    is_default_publish: bool | None = None,
    is_default_collect: bool | None = None,
    ip: str | None = None,
) -> list[AccountChannel]:
    """Link the caller's own local accounts to an extension, api, or mcp channel (docs/09 §2)."""
    channel = session.get(Channel, channel_id) if actor.is_admin else get_channel(session, actor, channel_id)
    if channel is None:
        raise not_found("Channel")
    if channel.kind == "manual":
        raise ApiError(422, "NOT_EXTENSION", "The built-in manual channel does not take account links")
    if channel.kind == "extension" and channel.owner_id != actor.user_id:
        raise forbidden("Only the channel's owner can link accounts to it")
    if not account_ids or len(account_ids) > MAX_LINKS:
        raise ApiError(422, "VALIDATION_FAILED", f"Give 1 to {MAX_LINKS} accounts")

    remote_map = remote_account_ids or {}
    links: list[AccountChannel] = []
    for account_id in dict.fromkeys(account_ids):
        account = _own_account(session, actor, account_id)
        high_risk = _is_high_risk(account.platform_code)

        if channel.kind == "api" and account.platform_code != "x":
            raise ApiError(
                422,
                "ACCOUNT_PLATFORM_MISMATCH",
                "Official API channels only support platform 'x'",
                {"platform": account.platform_code},
            )
        if channel.kind == "mcp":
            bound_platform = channel.config_public.get("platform")
            if isinstance(bound_platform, str) and bound_platform and bound_platform != account.platform_code:
                raise ApiError(
                    422,
                    "ACCOUNT_PLATFORM_MISMATCH",
                    f"This MCP channel is configured for platform '{bound_platform}'",
                    {"platform": account.platform_code, "channel_platform": bound_platform},
                )
        if channel.kind in SUBMITTING_CHANNELS and high_risk and is_default_publish is True:
            raise ApiError(
                422,
                "CHANNEL_NOT_ALLOWED",
                f"High-risk platform '{account.platform_code}' cannot publish through "
                f"{channel.kind} channels; use manual or browser extension for publishing",
                {"platform": account.platform_code},
            )

        raw_remote = remote_map.get(account.id)
        cleaned_remote = (
            raw_remote.strip()[:200] if isinstance(raw_remote, str) and raw_remote.strip() else None
        )

        link = session.scalar(
            select(AccountChannel).where(
                AccountChannel.account_id == account.id, AccountChannel.channel_id == channel.id
            )
        )
        if link is None:
            has_default_pub = session.scalar(
                select(AccountChannel.id).where(
                    AccountChannel.account_id == account.id, AccountChannel.is_default_publish.is_(True)
                )
            )
            has_default_col = session.scalar(
                select(AccountChannel.id).where(
                    AccountChannel.account_id == account.id, AccountChannel.is_default_collect.is_(True)
                )
            )
            if channel.kind in SUBMITTING_CHANNELS and high_risk:
                default_pub = False
                default_col = (
                    is_default_collect if is_default_collect is not None else (has_default_col is None)
                )
            else:
                default_pub = (
                    is_default_publish if is_default_publish is not None else (has_default_pub is None)
                )
                default_col = is_default_collect if is_default_collect is not None else False

            if default_pub:
                session.execute(
                    update(AccountChannel)
                    .where(AccountChannel.account_id == account.id)
                    .values(is_default_publish=False)
                )
            if default_col:
                session.execute(
                    update(AccountChannel)
                    .where(AccountChannel.account_id == account.id)
                    .values(is_default_collect=False)
                )

            link = AccountChannel(
                account_id=account.id,
                channel_id=channel.id,
                remote_account_id=cleaned_remote,
                capabilities=derive_capabilities(channel.kind, channel.config_public, account.platform_code),
                is_default_publish=default_pub,
                is_default_collect=default_col,
            )
            session.add(link)
            try:
                session.flush()
            except IntegrityError as error:
                raise ApiError(
                    409,
                    "REMOTE_ACCOUNT_ALREADY_LINKED",
                    "That remote account id is already linked on this channel",
                ) from error
            audit.record(
                session,
                actor,
                "account.channel_linked",
                target_type="account",
                target_id=account.id,
                ip=ip,
                channel_id=str(channel.id),
                channel_kind=channel.kind,
            )
        elif cleaned_remote and cleaned_remote != link.remote_account_id:
            link.remote_account_id = cleaned_remote
            try:
                session.flush()
            except IntegrityError as error:
                raise ApiError(
                    409,
                    "REMOTE_ACCOUNT_ALREADY_LINKED",
                    "That remote account id is already linked on this channel",
                ) from error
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
    if is_default_publish is True and link.channel.kind in SUBMITTING_CHANNELS:
        account = session.get(Account, link.account_id)
        if account is not None and _is_high_risk(account.platform_code):
            raise ApiError(
                422,
                "CHANNEL_NOT_ALLOWED",
                f"High-risk platform '{account.platform_code}' cannot publish through "
                f"{link.channel.kind} channels",
                {"platform": account.platform_code},
            )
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


# --- short-transaction health check tickets (called from flows/channels.py) ----------------------


@dataclass(frozen=True)
class ChannelCheckTicket:
    """Plain snapshot for running ``POST /channels/{id}/check`` with zero DB session held during I/O."""

    channel_id: uuid.UUID
    kind: str
    enabled: bool
    health_status: str
    health_error: str | None
    config_public: dict[str, Any] = field(default_factory=dict)
    config_secrets: dict[str, Any] = field(default_factory=dict, repr=False)
    credentials: dict[str, Any] = field(default_factory=dict, repr=False)


def prepare_check_ticket(
    db: Database,
    actor: Actor,
    cipher: Cipher | None,
    channel_id: uuid.UUID,
) -> ChannelCheckTicket:
    """Authorize admin and read channel config/secrets in a short read-only session."""
    if not actor.is_admin:
        raise forbidden("Only administrators can trigger channel health checks")
    with db.read_session() as session:
        channel = session.get(Channel, channel_id)
        if channel is None:
            raise not_found("Channel")
        secrets = decrypt_channel_secrets(cipher, channel.config_enc)
        creds: dict[str, Any] = {}
        if channel.kind == "api":
            # Only use credentials owned by the calling admin; never borrow another user's credential.
            linked_account_id = session.scalar(
                select(Account.id)
                .join(AccountChannel, AccountChannel.account_id == Account.id)
                .join(AccountCredential, AccountCredential.account_id == Account.id)
                .where(
                    AccountChannel.channel_id == channel.id,
                    Account.owner_id == actor.user_id,
                    Account.deleted_at.is_(None),
                )
                .order_by(AccountChannel.created_at)
                .limit(1)
            )
            if linked_account_id is not None:
                creds = account_service.decrypt_credentials(session, cipher, linked_account_id)
            elif secrets:
                creds = dict(secrets)
        return ChannelCheckTicket(
            channel_id=channel.id,
            kind=channel.kind,
            enabled=channel.enabled,
            health_status=channel.health_status,
            health_error=channel.health_error,
            config_public=dict(channel.config_public),
            config_secrets=secrets,
            credentials=creds,
        )


def record_check_result(
    db: Database,
    actor: Actor,
    channel_id: uuid.UUID,
    *,
    health_status: str,
    health_error: str | None,
    remote_capabilities: Mapping[str, list[str]],
    tools_count: int,
    accounts_count: int,
    ip: str | None = None,
) -> Channel:
    """Persist channel health check outcome and refresh linked ``account_channels.capabilities``."""
    now = utcnow()
    with db.session() as session:
        channel = session.get(Channel, channel_id)
        if channel is None:
            raise not_found("Channel")
        channel.health_status = health_status
        channel.health_checked_at = now
        channel.health_error = health_error[:500] if health_error else None

        links = list(session.scalars(select(AccountChannel).where(AccountChannel.channel_id == channel.id)))
        for link in links:
            account = session.get(Account, link.account_id)
            if account is None or account.deleted_at is not None:
                continue
            caps = remote_capabilities.get(link.remote_account_id) if link.remote_account_id else None
            if caps is None and len(remote_capabilities) == 1:
                caps = next(iter(remote_capabilities.values()))
            if caps is None:
                caps = derive_capabilities(channel.kind, channel.config_public, account.platform_code)
            high_risk = _is_high_risk(account.platform_code)
            link.capabilities = [
                c for c in caps if not (high_risk and (c == "publish" or c.startswith("publish:")))
            ]

        audit.record(
            session,
            actor,
            "channel.checked",
            target_type="channel",
            target_id=channel.id,
            ip=ip,
            kind=channel.kind,
            health_status=health_status,
            tools_count=tools_count,
            accounts_count=accounts_count,
        )
        session.commit()
        return channel
