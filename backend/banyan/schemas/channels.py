"""Channel management, discovery, and health-check schemas (docs/04 §2 & §4, docs/08 §5, docs/09 §2)."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import Field, model_validator

from .common import Model

ChannelKind = Literal["manual", "extension", "mcp", "api"]
CreatableChannelKind = Literal["extension", "mcp", "api"]
HealthStatus = Literal["ok", "degraded", "down", "unknown"]
DiscoveredAccountStatus = Literal["active", "expiring", "expired", "unknown"]


class ChannelOut(Model):
    id: uuid.UUID
    name: str
    kind: ChannelKind
    is_shared: bool
    enabled: bool
    health_status: HealthStatus
    health_checked_at: datetime | None
    health_error: str | None = None
    built_in: bool
    # Whether the caller may rename, switch off, delete, configure or pair it (their own, or an admin).
    manageable: bool = False
    # The browser extension's pairing; empty for every other kind.
    paired_at: datetime | None = None
    extension_version: str | None = None
    # Non-sensitive public config (extension hashes are always stripped).
    config_public: dict[str, Any] = Field(default_factory=dict)
    # Never exposes decrypted secret values; only whether encrypted secrets exist and masked key names.
    has_secrets: bool = False
    secret_keys: list[str] = Field(default_factory=list)


class ChannelCreateIn(Model):
    """Create a browser-extension (any member, human-only), MCP (admin-only), or API (admin-only) channel."""

    kind: CreatableChannelKind
    name: str = Field(min_length=1, max_length=120)
    is_shared: bool = False
    enabled: bool = True
    config_public: dict[str, Any] = Field(default_factory=dict)
    config_secrets: dict[str, Any] | None = None
    acknowledge_stdio_risk: bool = Field(
        default=False,
        description="Required (true) when creating a stdio MCP channel (docs/08 §4.1)",
    )

    @model_validator(mode="after")
    def _validate_mcp_transport_present(self) -> "ChannelCreateIn":
        if self.kind == "mcp":
            transport = self.config_public.get("transport")
            if not isinstance(transport, str) or transport.strip().lower() not in ("stdio", "http"):
                raise ValueError("MCP channels require config_public.transport to be 'stdio' or 'http'")
        return self


class ChannelUpdateIn(Model):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    enabled: bool | None = None
    is_shared: bool | None = None
    config_public: dict[str, Any] | None = None
    config_secrets: dict[str, Any] | None = None
    acknowledge_stdio_risk: bool = Field(
        default=False,
        description="Required (true) when changing stdio MCP command/args/secrets or switching to stdio",
    )


class PairingOut(Model):
    """Shown once: the person types it into the extension within 15 minutes."""

    code: str
    expires_at: datetime


class ChannelCreatedOut(Model):
    channel: ChannelOut
    pairing: PairingOut | None = None


class AccountLinkIn(Model):
    account_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)
    remote_account_ids: dict[uuid.UUID, str] = Field(default_factory=dict)
    is_default_publish: bool | None = None
    is_default_collect: bool | None = None


class AccountChannelOut(Model):
    account_id: uuid.UUID
    channel: ChannelOut
    remote_account_id: str | None = None
    capabilities: list[str] = Field(default_factory=list)
    is_default_publish: bool
    is_default_collect: bool
    created_at: datetime


class AccountChannelUpdateIn(Model):
    is_default_publish: bool | None = None
    is_default_collect: bool | None = None


class DiscoveredToolOut(Model):
    name: str
    description: str = ""
    input_schema: dict[str, Any] = Field(default_factory=dict)


class DiscoveredAccountOut(Model):
    platform: str
    remote_account_id: str
    handle: str | None = None
    display_name: str | None = None
    avatar_url: str | None = None
    profile_url: str | None = None
    status: DiscoveredAccountStatus = "active"
    capabilities: list[str] = Field(default_factory=list)


class ChannelCheckOut(Model):
    channel: ChannelOut
    health_status: HealthStatus
    health_error: str | None = None
    checked_at: datetime
    rate_limited: bool = False
    retry_after_s: float | None = None
    tools: list[DiscoveredToolOut] = Field(default_factory=list)
    remote_accounts: list[DiscoveredAccountOut] = Field(default_factory=list)
