"""Settings, read from ``BANYAN_*`` environment variables (docs/02 §8)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "[::1]")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BANYAN_", env_file=".env", extra="ignore")

    data_dir: Path = Path("data")
    # Empty means SQLite at $BANYAN_DATA_DIR/banyan.db; a PostgreSQL URL switches dialect.
    database_url: str = ""
    # PostgreSQL connection pool tuning (ignored on SQLite; docs/03 §7, docs/13 §3.3).
    db_pool_size: int = Field(default=5, ge=1, le=200)
    db_max_overflow: int = Field(default=10, ge=0, le=200)
    db_pool_recycle: int = Field(default=1800, ge=-1, le=86400)
    db_pool_timeout: int = Field(default=30, ge=1, le=300)
    db_statement_timeout_ms: int = Field(default=30_000, ge=0)

    host: str = "127.0.0.1"
    port: int = Field(default=8010, ge=1, le=65535)
    # Comma-separated Host header names (any port). Guards against DNS rebinding.
    allowed_hosts: str = ",".join(LOOPBACK_HOSTS)
    # Comma-separated IPs of reverse proxies whose X-Forwarded-For is believed. Empty: none, the
    # socket peer is the client.
    trusted_proxies: str = ""
    # The static export (web/out). Unset: the copy bundled into the package, if any (banyan/webui.py).
    web_dir: Path | None = None

    # Both keys are optional: when unset they are generated on first start and kept in
    # $BANYAN_DATA_DIR/secrets.env (see banyan/keys.py and docs/02 §8).
    secret_key: str | None = Field(default=None, repr=False)
    encryption_key: str | None = Field(default=None, repr=False)
    # Optional comma-separated previous Fernet key(s) for MultiFernet decryption during rotation.
    encryption_key_previous: str | None = Field(default=None, repr=False)
    cookie_secure: bool = False
    session_days: int = Field(default=30, ge=1, le=365)

    signup_mode: Literal["approval", "open", "closed"] = "approval"
    run_worker: bool = True
    timezone: str = "Asia/Shanghai"
    mcp_http_enabled: bool = True
    # Per-token MCP rate limits and agent_runs retention (docs/08 §8).
    mcp_rate_limit_per_min: int = Field(default=60, ge=1, le=100_000)
    mcp_write_limit_per_min: int = Field(default=20, ge=1, le=100_000)
    mcp_confirm_daily_limit: int = Field(default=50, ge=1, le=100_000)
    agent_runs_retention_days: int = Field(default=90, ge=1, le=3650)
    # Explicitly allow spawning stdio MCP subprocesses even when container detection triggers (docs/13 §5).
    allow_stdio_mcp_in_container: bool = False
    max_upload_mb: int = Field(default=200, ge=1)
    # Desktop mode: the sidecar of the Electron shell (banyan/desktop.py, docs/13 §4.1). The secret is
    # new on every launch and required; it is kept out of the repr so it cannot end up in a log.
    desktop: bool = False
    desktop_secret: str | None = Field(default=None, repr=False)

    @field_validator("web_dir", mode="before")
    @classmethod
    def _empty_web_dir_is_unset(cls, value: object) -> object:
        # An empty BANYAN_WEB_DIR (`BANYAN_WEB_DIR=` in an env file) means unset, not the current directory.
        return None if value == "" else value

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError(f"BANYAN_TIMEZONE is not a known IANA time zone: {value}") from error
        return value

    @model_validator(mode="after")
    def _desktop_is_single_user(self) -> "Settings":
        # One person on their own computer (docs/03 §8): nobody else can sign up.
        if self.desktop:
            self.signup_mode = "closed"
        return self

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{(self.data_dir / 'banyan.db').resolve()}"

    @property
    def trusted_proxy_ips(self) -> frozenset[str]:
        return frozenset(p.strip() for p in self.trusted_proxies.split(",") if p.strip())

    @property
    def allowed_host_names(self) -> frozenset[str]:
        return frozenset(h.strip().lower() for h in self.allowed_hosts.split(",") if h.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
