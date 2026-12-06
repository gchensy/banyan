"""Async flows for MCP/API channel management, discovery, and account health checks
(docs/04 §2 & §4, docs/05 §5.3–§5.4, docs/08 §4.1 & §5).

All external I/O (SSRF DNS lookups, MCP handshakes/discovery, X API health calls) executes with ZERO
database session open; short read/write sessions run via ``asyncio.to_thread``.
"""

import asyncio
import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .. import jobs
from ..actors import Actor
from ..channels import (
    ChannelHealth,
    DiscoveredAccount,
    DiscoveredTool,
    McpChannelConfig,
    McpClientChannel,
    McpClientError,
    McpUrlError,
    XApiChannel,
    mcp_client,
)
from ..clock import utcnow
from ..crypto import Cipher
from ..db.base import Database
from ..db.queue import ClaimedJob
from ..errors import ApiError, forbidden, human_only
from ..models import Account, Channel
from ..services import accounts as account_service
from ..services import channels as channel_service
from ..services import extension as extension_service
from . import runtime

log = logging.getLogger("banyan.flows.channels")
HEALTH_CHECK_INTERVAL_SECONDS = 6 * 3600  # docs/04 §4: every 6 hours


def stdio_mcp_allowed() -> bool:
    """Respect container runtime guard unless explicitly overridden via Settings."""
    if runtime.allow_stdio_mcp_in_container():
        return True
    return not mcp_client.is_running_in_container()


def build_x_api_channel(
    *,
    credentials: Mapping[str, Any] | None = None,
    channel_config: Mapping[str, Any] | None = None,
) -> XApiChannel:
    """Instantiate an ``XApiChannel`` from decrypted credentials and public channel config."""
    cfg = channel_config or {}
    kwargs: dict[str, Any] = {}
    if isinstance(cfg.get("api_base_url"), str) and cfg["api_base_url"].strip():
        kwargs["api_base_url"] = cfg["api_base_url"].strip()
    if isinstance(cfg.get("upload_base_url"), str) and cfg["upload_base_url"].strip():
        kwargs["upload_base_url"] = cfg["upload_base_url"].strip()
    if isinstance(cfg.get("media_upload_path"), str) and cfg["media_upload_path"].strip():
        kwargs["media_upload_path"] = cfg["media_upload_path"].strip()
    timeout_raw = cfg.get("timeout_s")
    if isinstance(timeout_raw, int | float) and not isinstance(timeout_raw, bool) and timeout_raw > 0:
        kwargs["timeout_s"] = float(timeout_raw)
    return XApiChannel(credentials=credentials, **kwargs)


def build_mcp_client_channel(
    *,
    channel_id: str,
    config_public: Mapping[str, Any],
    config_secrets: Mapping[str, Any] | None = None,
) -> McpClientChannel:
    """Instantiate an ``McpClientChannel`` from public config and decrypted channel secrets."""
    cfg = McpChannelConfig.from_channel_dicts(channel_id, config_public, config_secrets)
    return McpClientChannel(cfg, stdio_enabled=stdio_mcp_allowed())


def _validate_mcp_http_url(config_public: Mapping[str, Any]) -> str | None:
    """Run SSRF URL validation (including DNS resolution) outside any database transaction."""
    transport = str(config_public.get("transport") or "").strip().lower()
    if transport != "http":
        return None
    raw_url = config_public.get("url")
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise ApiError(422, "INVALID_CHANNEL_CONFIG", "http MCP channels require a 'url'")
    allow_private = bool(config_public.get("allow_private_network", False))
    try:
        resolved = mcp_client.validate_mcp_url(raw_url, allow_private_network=allow_private)
    except McpUrlError as error:
        raise ApiError(422, error.code, error.message) from error
    return resolved.url


def _validate_api_urls(config_public: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """Run SSRF URL validation on optional ``api_base_url`` / ``upload_base_url`` outside any DB tx."""
    allow_private = bool(config_public.get("allow_private_network", False))
    validated: list[str | None] = []
    for field_name in ("api_base_url", "upload_base_url"):
        raw_url = config_public.get(field_name)
        if raw_url is None:
            validated.append(None)
            continue
        if not isinstance(raw_url, str) or not raw_url.strip():
            raise ApiError(422, "INVALID_CHANNEL_CONFIG", f"{field_name} must be a URL string")
        try:
            resolved = mcp_client.validate_mcp_url(raw_url, allow_private_network=allow_private)
        except McpUrlError as error:
            code = "API_URL_BLOCKED" if "BLOCKED" in error.code else "INVALID_CHANNEL_CONFIG"
            raise ApiError(422, code, error.message) from error
        validated.append(resolved.url)
    return validated[0], validated[1]


async def create_channel(
    db: Database,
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
    ip: str | None = None,
) -> tuple[Channel, extension_service.Pairing | None]:
    """Create a channel, validating HTTP MCP URLs (SSRF/DNS) before opening a DB write transaction."""
    if kind == "extension":

        def _create_ext() -> tuple[Channel, extension_service.Pairing]:
            with db.session() as session:
                channel, pairing = extension_service.create_channel(session, actor, name=name, ip=ip)
                session.commit()
                return channel, pairing

        channel, pairing = await asyncio.to_thread(_create_ext)
        return channel, pairing

    if not actor.is_admin:
        raise forbidden("Only administrators can create MCP or API channels")

    raw_public = dict(config_public or {})
    validated_url: str | None = None
    validated_api_base: str | None = None
    validated_upload_base: str | None = None
    stdio_ok = stdio_mcp_allowed()
    if kind == "mcp":
        transport = str(raw_public.get("transport") or "").strip().lower()
        if transport == "stdio":
            if not actor.is_human:
                raise human_only()
            if not acknowledge_stdio_risk:
                raise ApiError(
                    422,
                    "STDIO_RISK_ACKNOWLEDGEMENT_REQUIRED",
                    "Creating a stdio MCP channel executes local commands and requires "
                    "acknowledge_stdio_risk=true",
                )
            if not stdio_ok:
                raise ApiError(
                    422,
                    "MCP_TRANSPORT_DISABLED",
                    "MCP stdio transport is disabled in this container runtime; use an HTTP MCP sidecar",
                )
        elif transport == "http":
            validated_url = await asyncio.to_thread(_validate_mcp_http_url, raw_public)
    elif kind == "api":
        validated_api_base, validated_upload_base = await asyncio.to_thread(_validate_api_urls, raw_public)

    def _save() -> Channel:
        with db.session() as session:
            ch = channel_service.create_channel(
                session,
                actor,
                cipher,
                kind=kind,
                name=name,
                is_shared=is_shared,
                enabled=enabled,
                config_public=raw_public,
                config_secrets=config_secrets,
                acknowledge_stdio_risk=acknowledge_stdio_risk,
                stdio_allowed=stdio_ok,
                validated_http_url=validated_url,
                validated_api_base_url=validated_api_base,
                validated_upload_base_url=validated_upload_base,
                ip=ip,
            )
            session.commit()
            return ch

    return await asyncio.to_thread(_save), None


async def update_channel(
    db: Database,
    actor: Actor,
    cipher: Cipher,
    channel_id: uuid.UUID,
    *,
    name: str | None = None,
    enabled: bool | None = None,
    is_shared: bool | None = None,
    config_public: Mapping[str, Any] | None = None,
    has_config_public: bool = False,
    config_secrets: Mapping[str, Any] | None = None,
    has_config_secrets: bool = False,
    acknowledge_stdio_risk: bool = False,
    ip: str | None = None,
) -> Channel:
    """Update a channel; validates new HTTP MCP URLs outside any DB write transaction."""

    def _preflight_read() -> tuple[str, str]:
        with db.read_session() as session:
            ch = channel_service.managed_channel(session, actor, channel_id)
            if ch.kind in ("mcp", "api") and not actor.is_admin:
                raise forbidden("Only administrators can update MCP or API channels")
            old_transport = str(ch.config_public.get("transport") or "").strip().lower()
            return ch.kind, old_transport

    existing_kind, old_transport = await asyncio.to_thread(_preflight_read)
    stdio_ok = stdio_mcp_allowed()
    validated_url: str | None = None
    validated_api_base: str | None = None
    validated_upload_base: str | None = None

    if existing_kind == "mcp":
        new_transport = (
            str((config_public or {}).get("transport") or "").strip().lower()
            if has_config_public and config_public is not None
            else old_transport
        )
        if old_transport == "stdio" or new_transport == "stdio":
            if not actor.is_human:
                raise human_only()
            if (has_config_public or has_config_secrets) and not acknowledge_stdio_risk:
                raise ApiError(
                    422,
                    "STDIO_RISK_ACKNOWLEDGEMENT_REQUIRED",
                    "Updating a stdio MCP channel's command or secrets requires acknowledge_stdio_risk=true",
                )
            if has_config_public and new_transport == "stdio" and not stdio_ok:
                raise ApiError(
                    422,
                    "MCP_TRANSPORT_DISABLED",
                    "MCP stdio transport is disabled in this container runtime; use an HTTP MCP sidecar",
                )
        if has_config_public and config_public is not None and new_transport == "http":
            validated_url = await asyncio.to_thread(_validate_mcp_http_url, config_public)
    elif existing_kind == "api" and has_config_public and config_public is not None:
        validated_api_base, validated_upload_base = await asyncio.to_thread(_validate_api_urls, config_public)

    def _save() -> Channel:
        with db.session() as session:
            ch = channel_service.update_channel(
                session,
                actor,
                channel_id,
                cipher=cipher,
                name=name,
                enabled=enabled,
                is_shared=is_shared,
                config_public=config_public,
                has_config_public=has_config_public,
                config_secrets=config_secrets,
                has_config_secrets=has_config_secrets,
                acknowledge_stdio_risk=acknowledge_stdio_risk,
                stdio_allowed=stdio_ok,
                validated_http_url=validated_url,
                validated_api_base_url=validated_api_base,
                validated_upload_base_url=validated_upload_base,
                ip=ip,
            )
            session.commit()
            return ch

    return await asyncio.to_thread(_save)


# --- channel health check & discovery ------------------------------------------------------------


@dataclass(frozen=True)
class ChannelCheckResult:
    channel: Channel
    health: ChannelHealth
    tools: list[DiscoveredTool]
    remote_accounts: list[DiscoveredAccount]
    checked_at: datetime


async def check_channel(
    db: Database,
    actor: Actor,
    cipher: Cipher,
    channel_id: uuid.UUID,
    *,
    ip: str | None = None,
) -> ChannelCheckResult:
    """Run ``adapter.health()`` + (for MCP) ``discover_tools()`` & ``discover_accounts()`` with ZERO
    database session held during external I/O."""
    try:
        ticket = await asyncio.to_thread(channel_service.prepare_check_ticket, db, actor, cipher, channel_id)
    except (channel_service.ChannelSecretDecryptError, account_service.CredentialDecryptError) as error:
        raise ApiError(500, "ENCRYPTION_KEY_MISMATCH", str(error)) from error

    tools: list[DiscoveredTool] = []
    remote_accounts: list[DiscoveredAccount] = []

    if ticket.kind == "manual":
        health = ChannelHealth(status="ok")
    elif ticket.kind == "extension":
        status_val = ticket.health_status
        health_lit = status_val if status_val in ("ok", "degraded", "down", "unknown") else "unknown"
        health = ChannelHealth(status=health_lit, error=ticket.health_error)  # type: ignore[arg-type]
    elif ticket.kind == "api":
        adapter = build_x_api_channel(
            credentials=ticket.credentials or ticket.config_secrets,
            channel_config=ticket.config_public,
        )
        try:
            health = await adapter.health()
        finally:
            await adapter.aclose()
        if health.account is not None:
            remote_accounts = [health.account]
    elif ticket.kind == "mcp":
        try:
            mcp_adapter = build_mcp_client_channel(
                channel_id=str(ticket.channel_id),
                config_public=ticket.config_public,
                config_secrets=ticket.config_secrets,
            )
        except ValueError as error:
            health = ChannelHealth(status="down", error=str(error))
        else:
            health = await mcp_adapter.health()
            try:
                tools = await mcp_adapter.discover_tools()
            except McpClientError as error:
                if health.status == "ok":
                    health = ChannelHealth(status="degraded", error=error.message, raw=health.raw)
            if health.status != "down":
                try:
                    remote_accounts = await mcp_adapter.discover_accounts()
                except McpClientError as error:
                    log.debug("MCP discover_accounts failed for channel %s: %s", ticket.channel_id, error)
                    if health.account is not None:
                        remote_accounts = [health.account]
            elif health.account is not None:
                remote_accounts = [health.account]
    else:
        health = ChannelHealth(status="unknown", error=f"Unsupported channel kind '{ticket.kind}'")

    remote_caps = {acct.remote_account_id: list(acct.capabilities) for acct in remote_accounts}
    updated = await asyncio.to_thread(
        channel_service.record_check_result,
        db,
        actor,
        ticket.channel_id,
        health_status=health.status,
        health_error=health.error,
        remote_capabilities=remote_caps,
        tools_count=len(tools),
        accounts_count=len(remote_accounts),
        ip=ip,
    )
    checked_at = updated.health_checked_at or utcnow()
    return ChannelCheckResult(
        channel=updated,
        health=health,
        tools=tools,
        remote_accounts=remote_accounts,
        checked_at=checked_at,
    )


# --- account health check & 6h periodic worker job (docs/04 §4) ----------------------------------


@dataclass(frozen=True)
class AccountCheckResult:
    account: Account
    checked: bool
    skipped_reason: str | None
    channel_id: uuid.UUID | None
    channel_kind: str | None
    previous_status: str
    status: str
    health_status: str | None
    error: str | None
    capabilities: list[str]
    checked_at: datetime


async def check_account(
    db: Database,
    account_id: uuid.UUID,
    *,
    actor: Actor | None = None,
    cipher: Cipher | None = None,
    ip: str | None = None,
) -> AccountCheckResult | None:
    """Check an account's health through its ``api`` or ``mcp`` channel with ZERO DB session open.

    Manual and browser-extension-only accounts are skipped cleanly per docs/04 §4.
    """
    try:
        ticket = await asyncio.to_thread(
            account_service.prepare_health_ticket, db, account_id, actor=actor, cipher=cipher
        )
    except account_service.CredentialDecryptError as error:
        if actor is not None:
            raise ApiError(500, "ENCRYPTION_KEY_MISMATCH", str(error)) from error
        raise

    if ticket is None:
        return None

    now = utcnow()
    if ticket.skipped_reason is not None:
        if actor is None:
            return None

        def _reload() -> Account:
            with db.read_session() as session:
                return account_service.get_account(session, actor, account_id)

        acct = await asyncio.to_thread(_reload)
        return AccountCheckResult(
            account=acct,
            checked=False,
            skipped_reason=ticket.skipped_reason,
            channel_id=None,
            channel_kind=None,
            previous_status=acct.status,
            status=acct.status,
            health_status=None,
            error=None,
            capabilities=[],
            checked_at=now,
        )

    health: ChannelHealth
    capabilities: list[str]
    remote_id: str | None = None

    if ticket.channel_kind == "api":
        adapter = build_x_api_channel(
            credentials=ticket.credentials or ticket.channel_secrets,
            channel_config=ticket.channel_config,
        )
        try:
            health = await adapter.health()
        finally:
            await adapter.aclose()
        if health.account is not None:
            capabilities = list(health.account.capabilities)
            remote_id = health.account.remote_account_id
        else:
            capabilities = channel_service.derive_capabilities("api", ticket.channel_config, ticket.platform)
    elif ticket.channel_kind == "mcp":
        assert ticket.channel_id is not None
        try:
            mcp_adapter = build_mcp_client_channel(
                channel_id=str(ticket.channel_id),
                config_public=ticket.channel_config,
                config_secrets=ticket.channel_secrets,
            )
        except ValueError as error:
            health = ChannelHealth(status="down", account_status="unknown", error=str(error))
            capabilities = channel_service.derive_capabilities("mcp", ticket.channel_config, ticket.platform)
        else:
            health = await mcp_adapter.health()
            if health.account is not None:
                capabilities = list(health.account.capabilities)
                remote_id = health.account.remote_account_id
            else:
                capabilities = channel_service.derive_capabilities(
                    "mcp", ticket.channel_config, ticket.platform
                )
    else:
        return None

    updated, previous_status, saved_caps = await asyncio.to_thread(
        account_service.record_health_result,
        db,
        ticket.account_id,
        link_id=ticket.link_id,
        channel_id=ticket.channel_id,
        account_status=health.account_status,
        channel_health_status=health.status,
        error=health.error,
        capabilities=capabilities,
        remote_account_id=remote_id,
        audit_actor=actor,
        audit_ip=ip,
    )
    if updated is None:
        return None
    return AccountCheckResult(
        account=updated,
        checked=True,
        skipped_reason=None,
        channel_id=ticket.channel_id,
        channel_kind=ticket.channel_kind,
        previous_status=previous_status,
        status=updated.status,
        health_status=health.status,
        error=health.error,
        capabilities=saved_caps,
        checked_at=utcnow(),
    )


@jobs.job_type("account.health", max_attempts=2)
async def account_health_job(db: Database, job: ClaimedJob) -> None:
    """Periodic (6h) or single-account health check job (docs/04 §4)."""
    active_cipher = runtime.cipher_optional()
    raw_account_id = job.payload.get("account_id")
    if raw_account_id:
        await check_account(db, uuid.UUID(str(raw_account_id)), cipher=active_cipher)
        return
    account_ids = await asyncio.to_thread(account_service.health_check_candidate_ids, db)
    for account_id in account_ids:
        try:
            await check_account(db, account_id, cipher=active_cipher)
        except Exception:  # noqa: BLE001 - one account failure must not block checking the rest
            log.warning("periodic account.health check failed for account %s", account_id, exc_info=True)


@jobs.tick
def schedule_account_health(db: Database) -> None:
    """Every 6 hours (docs/04 §4): enqueue ``account.health`` when api/mcp accounts exist.

    Checks in a read-only session whether this 6h bucket already exists so idle SQLite instances
    never take a ``BEGIN IMMEDIATE`` write lock every minute (docs/13 §1.1).
    """
    bucket = int(utcnow().timestamp()) // HEALTH_CHECK_INTERVAL_SECONDS
    key = f"account.health:{bucket}"
    if not account_service.needs_health_check_enqueue(db, key):
        return
    with db.session() as session:
        jobs.enqueue(
            session,
            "account.health",
            {},
            idempotency_key=key,
        )
        session.commit()
