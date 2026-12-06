"""External MCP client channel adapter (docs/05 §5.3, docs/08 §5 & §8, docs/11 §5 & §8, docs/13 §5).

Implements ``Publisher``, ``Collector``, ``discover_tools()``, and ``discover_accounts()`` talking
JSON-RPC 2.0 MCP (``initialize`` → ``notifications/initialized`` → ``tools/list`` / ``tools/call``)
over both transports:

- ``stdio``: spawns a user-configured command via ``asyncio.create_subprocess_exec`` (never
  ``shell=True``), strips ``BANYAN_*`` secrets from inherited environment, uses newline-delimited
  JSON-RPC framing, enforces per-call timeout (default 120 s), terminates/kills subprocesses cleanly
  on timeout/error/close, and supports disabling stdio in container runtimes (docs/13 §5).
- ``http`` (Streamable HTTP MCP): uses ``httpx.AsyncClient`` with SSRF validation built on
  ``banyan.webhooks_net`` (public IPs only by default; explicit admin ``allow_private_network`` opt-in
  for local/Docker sidecars per docs/13 §5 while STILL blocking cloud metadata & link-local ranges),
  ``Mcp-Session-Id`` header tracking, JSON & ``text/event-stream`` SSE parsing, 120 s timeout, and
  no blind redirect following.

Safety invariants:
- Per-channel concurrency semaphore capped at ``<= 2`` (docs/08 §8).
- Hard safety check refusing ``publish`` for ``high``-risk platforms such as ``xiaohongshu``
  (docs/05 §5.3, docs/08 §5.4: Xiaohongshu MCP is only for ``check_login``, ``account_profile``, and
  ``post_metrics``).
- Response parse failures log a warning and return/raise a structured error without retrying.
- Transport timeouts/disconnects during ``submit()`` return ``state="unknown"`` (never auto-retry).
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import logging
import math
import os
import time
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote, urlsplit
from weakref import WeakKeyDictionary

import httpx

from .. import __version__, webhooks_net
from ..clock import utcnow
from ..platforms.registry import get_platform
from .base import (
    AccountCollectRequest,
    AccountHealthStatus,
    AccountSnapshotData,
    ChannelHealth,
    DiscoveredAccount,
    DiscoveredTool,
    FillResult,
    PostCollectRequest,
    PostMetricData,
    ReconcileResult,
    SubmitResult,
    TargetSnapshot,
    optional_int,
)

logger = logging.getLogger(__name__)

MCP_PROTOCOL_VERSION = "2025-03-26"
DEFAULT_MCP_TIMEOUT_S = 120.0
MAX_CHANNEL_CONCURRENCY = 2
MAX_TOOLS_PAGES = 20
_STDIO_STREAM_LIMIT = 4 * 1024 * 1024  # 4 MiB per JSON-RPC line
_STDERR_CAPTURE_LIMIT = 8192

# Always blocked even when ``allow_private_network=True`` for local/Docker sidecars:
# cloud metadata (169.254.169.254, AWS IPv6 IMDS fd00:ec2::254), link-local, unspecified,
# multicast, reserved, NAT64, CGNAT.
_ALWAYS_BLOCKED_NETWORKS = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("240.0.0.0/4"),
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("64:ff9b:1::/48"),
    ipaddress.ip_network("fd00:ec2::254/128"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("fec0::/10"),
    ipaddress.ip_network("ff00::/8"),
)

# Private / loopback ranges explicitly allowed ONLY when ``allow_private_network=True`` (sidecars).
_SIDECAR_PRIVATE_NETWORKS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
)

# Per-event-loop semaphore registry keyed by channel_id (avoids cross-loop errors in tests).
_CHANNEL_SEMAPHORES: WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Semaphore]] = (
    WeakKeyDictionary()
)


def _get_channel_semaphore(channel_id: str, limit: int) -> asyncio.Semaphore:
    clamped = max(1, min(limit, MAX_CHANNEL_CONCURRENCY))
    loop = asyncio.get_running_loop()
    per_loop = _CHANNEL_SEMAPHORES.get(loop)
    if per_loop is None:
        per_loop = {}
        _CHANNEL_SEMAPHORES[loop] = per_loop
    sem = per_loop.get(channel_id)
    if sem is None:
        sem = asyncio.Semaphore(clamped)
        per_loop[channel_id] = sem
    return sem


# --- Errors --------------------------------------------------------------------------------------


class McpClientError(Exception):
    """Base structured error for external MCP client operations."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "MCP_ERROR",
        retryable: bool = False,
        raw: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.retryable = retryable
        self.raw = raw or {}


class McpUrlError(McpClientError):
    """MCP HTTP URL failed syntax, SSRF, or redirect policy."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message, code=code, retryable=False)


class McpTransportDisabledError(McpClientError):
    """Requested transport (e.g. stdio inside a Docker container) is disabled."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="MCP_TRANSPORT_DISABLED", retryable=False)


class McpSafetyError(McpClientError):
    """Operation refused by Banyan platform risk policy (e.g. high-risk MCP publish)."""

    def __init__(self, message: str, *, code: str = "HIGH_RISK_MCP_PUBLISH_FORBIDDEN") -> None:
        super().__init__(message, code=code, retryable=False)


class McpToolNotMappedError(McpClientError):
    """Required capability is not present in ``tool_map``."""

    def __init__(self, capability: str) -> None:
        super().__init__(
            f"MCP tool for capability {capability!r} is not configured in tool_map",
            code="MCP_TOOL_NOT_MAPPED",
            retryable=False,
        )
        self.capability = capability


class McpRpcError(McpClientError):
    """MCP server returned a JSON-RPC error or ``isError: true`` tool failure."""

    def __init__(
        self,
        message: str,
        *,
        rpc_code: int | None = None,
        raw: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code="MCP_TOOL_ERROR", retryable=False, raw=raw)
        self.rpc_code = rpc_code


class McpParseError(McpClientError):
    """MCP server response could not be parsed as expected JSON (never retried per docs/08 §5.3)."""

    def __init__(self, message: str, *, raw: dict[str, Any] | None = None) -> None:
        super().__init__(message, code="MCP_PARSE_ERROR", retryable=False, raw=raw)


class McpTimeoutError(McpClientError):
    """MCP call exceeded its strict timeout."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="MCP_TIMEOUT", retryable=False)


class McpTransportError(McpClientError):
    """Underlying stdio or HTTP transport failed or disconnected."""

    def __init__(self, message: str, *, raw: dict[str, Any] | None = None) -> None:
        super().__init__(message, code="MCP_TRANSPORT_ERROR", retryable=False, raw=raw)


# --- SSRF validation for MCP HTTP transport ------------------------------------------------------


def _unwrap_ip(ip: webhooks_net.IPAddress) -> webhooks_net.IPAddress:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _is_allowed_sidecar_ip(ip: webhooks_net.IPAddress) -> bool:
    """Allow public IPs or local/Docker sidecar private IPs, while ALWAYS blocking metadata/link-local."""
    unwrapped = _unwrap_ip(ip)
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.sixtofour is not None and not _is_allowed_sidecar_ip(ip.sixtofour):
            return False
        if ip.teredo is not None:
            server, client = ip.teredo
            if not _is_allowed_sidecar_ip(server) or not _is_allowed_sidecar_ip(client):
                return False
        if ip.is_site_local:
            return False
    if any(unwrapped in net for net in _ALWAYS_BLOCKED_NETWORKS):
        return False
    if unwrapped.is_link_local or unwrapped.is_multicast or unwrapped.is_unspecified:
        return False
    if any(unwrapped in net for net in _SIDECAR_PRIVATE_NETWORKS):
        return True
    if unwrapped.is_reserved:
        return False
    return webhooks_net.is_public_ip(unwrapped)


def validate_mcp_url(
    raw_url: str,
    *,
    allow_private_network: bool = False,
    resolver: webhooks_net.Resolver | None = None,
) -> webhooks_net.ResolvedUrl:
    """Validate an MCP HTTP endpoint against SSRF rules.

    - Default (``allow_private_network=False``): reuses ``banyan.webhooks_net.validate_url`` strictly
      (public globally-routable IPs only; blocks localhost, RFC 1918, link-local, metadata, etc.).
    - Explicit admin sidecar opt-in (``allow_private_network=True``, docs/13 §3.3 & §5, docs/11 §8):
      allows loopback and RFC 1918 / IPv6 ULA addresses for local or Docker sidecars, while STILL
      enforcing scheme/syntax/credential restrictions and ALWAYS blocking cloud metadata
      (``169.254.0.0/16``), link-local (``fe80::/10``), unspecified, multicast, CGNAT, and reserved IPs.
    """
    if not allow_private_network:
        try:
            return webhooks_net.validate_url(raw_url, resolver=resolver)
        except webhooks_net.WebhookUrlError as error:
            code = "MCP_URL_BLOCKED" if "BLOCKED" in error.code else "INVALID_MCP_URL"
            raise McpUrlError(code, error.message) from error

    url = raw_url.strip()
    if not url or len(url) > webhooks_net.MAX_URL_LENGTH:
        raise McpUrlError(
            "INVALID_MCP_URL", f"MCP URL must be 1 to {webhooks_net.MAX_URL_LENGTH} characters long"
        )
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in url):
        raise McpUrlError("INVALID_MCP_URL", "MCP URL must not contain whitespace or control chars")
    parts = urlsplit(url)
    scheme_raw = parts.scheme.lower()
    if scheme_raw not in ("http", "https"):
        raise McpUrlError("INVALID_MCP_URL", "MCP URL must use http or https")
    scheme: Literal["http", "https"] = "https" if scheme_raw == "https" else "http"
    if parts.username is not None or parts.password is not None:
        raise McpUrlError("INVALID_MCP_URL", "MCP URL must not contain embedded credentials")
    if not parts.netloc or not parts.hostname:
        raise McpUrlError("INVALID_MCP_URL", "MCP URL must include a host")
    try:
        explicit_port = parts.port
    except ValueError as error:
        raise McpUrlError("INVALID_MCP_URL", "MCP URL has an invalid port") from error
    port = explicit_port if explicit_port is not None else (443 if scheme == "https" else 80)
    if not 1 <= port <= 65535:
        raise McpUrlError("INVALID_MCP_URL", "MCP URL port must be between 1 and 65535")

    raw_host = parts.hostname.lower()
    if "%" in raw_host:
        raise McpUrlError("INVALID_MCP_URL", "MCP URL host must not contain a zone identifier")
    host_nodot = raw_host.rstrip(".")
    if not host_nodot:
        raise McpUrlError("INVALID_MCP_URL", "MCP URL must include a host")

    addresses: tuple[webhooks_net.IPAddress, ...]
    literal_ip = webhooks_net._parse_ip_literal(host_nodot)
    if literal_ip is not None:
        if not _is_allowed_sidecar_ip(literal_ip):
            raise McpUrlError(
                "MCP_URL_BLOCKED",
                "MCP URL targets a blocked address (metadata, link-local, multicast, or reserved)",
            )
        ascii_host = str(literal_ip)
        addresses = (literal_ip,)
    else:
        try:
            ascii_host = host_nodot.encode("idna").decode("ascii")
        except UnicodeError as error:
            raise McpUrlError("INVALID_MCP_URL", "MCP URL host is not valid") from error
        resolve_fn = resolver or webhooks_net.RESOLVER
        try:
            resolved = resolve_fn(ascii_host, port)
        except OSError as error:
            raise McpUrlError("MCP_URL_BLOCKED", "MCP host could not be resolved") from error
        if not resolved:
            raise McpUrlError("MCP_URL_BLOCKED", "MCP host did not resolve to any IP address")
        unique: list[webhooks_net.IPAddress] = []
        for ip in resolved:
            if not _is_allowed_sidecar_ip(ip):
                raise McpUrlError(
                    "MCP_URL_BLOCKED",
                    "MCP URL resolves to a blocked address (metadata, link-local, multicast, or reserved)",
                )
            if ip not in unique:
                unique.append(ip)
        addresses = tuple(unique)

    path = quote(parts.path or "/", safe="/:@!$&'()*+,;=-._~%")
    if parts.query:
        path = f"{path}?{quote(parts.query, safe='=&/:@!$()*+,;?-._~%')}"
    host_header = webhooks_net._format_host_header(ascii_host, scheme, port)
    return webhooks_net.ResolvedUrl(
        url=url,
        scheme=scheme,
        hostname=ascii_host,
        port=port,
        path=path,
        host_header=host_header,
        addresses=addresses,
    )


def is_running_in_container() -> bool:
    """Best-effort detection of Docker/OCI container environments (docs/13 §5)."""
    return Path("/.dockerenv").exists() or os.environ.get("BANYAN_DISABLE_STDIO_MCP", "").lower() in (
        "1",
        "true",
        "yes",
    )


# --- Config --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class McpChannelConfig:
    """Configuration for one external MCP channel (maps ``channels.config_public`` + ``config_enc``)."""

    channel_id: str
    transport: Literal["stdio", "http"]
    # stdio fields
    command: str = ""
    args: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict, repr=False)
    cwd: str | None = None
    allow_stdio: bool = True
    # http fields
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict, repr=False)
    allow_private_network: bool = False
    # capability mapping & limits
    tool_map: dict[str, str] = field(default_factory=dict)
    platform: str | None = None
    content_types: tuple[str, ...] = ()
    timeout_s: float = DEFAULT_MCP_TIMEOUT_S
    max_concurrency: int = MAX_CHANNEL_CONCURRENCY
    protocol_version: str = MCP_PROTOCOL_VERSION

    @classmethod
    def from_channel_dicts(
        cls,
        channel_id: str,
        config_public: Mapping[str, Any],
        config_secrets: Mapping[str, Any] | None = None,
    ) -> McpChannelConfig:
        secrets_map = config_secrets or {}
        transport_raw = str(config_public.get("transport") or "").strip().lower()
        if transport_raw not in ("stdio", "http"):
            raise ValueError(f"Unsupported MCP transport: {transport_raw!r}")
        transport: Literal["stdio", "http"] = "stdio" if transport_raw == "stdio" else "http"

        raw_args = config_public.get("args") or ()
        args = tuple(str(a) for a in raw_args) if isinstance(raw_args, list | tuple) else ()

        raw_env = secrets_map.get("env")
        env = (
            {str(k): str(v) for k, v in raw_env.items() if isinstance(k, str)}
            if isinstance(raw_env, Mapping)
            else {}
        )

        raw_headers = secrets_map.get("headers")
        headers = (
            {str(k): str(v) for k, v in raw_headers.items() if isinstance(k, str)}
            if isinstance(raw_headers, Mapping)
            else {}
        )
        token = secrets_map.get("token") or secrets_map.get("bearer_token")
        if (
            isinstance(token, str)
            and token.strip()
            and not any(k.lower() == "authorization" for k in headers)
        ):
            headers["Authorization"] = f"Bearer {token.strip()}"

        raw_tool_map = config_public.get("tool_map") or {}
        tool_map = (
            {str(k): str(v) for k, v in raw_tool_map.items() if isinstance(k, str) and isinstance(v, str)}
            if isinstance(raw_tool_map, Mapping)
            else {}
        )

        raw_cts = config_public.get("content_types") or ()
        content_types = tuple(str(ct) for ct in raw_cts) if isinstance(raw_cts, list | tuple) else ()

        timeout_raw = config_public.get("timeout_s", DEFAULT_MCP_TIMEOUT_S)
        timeout_s = (
            float(timeout_raw)
            if isinstance(timeout_raw, int | float)
            and not isinstance(timeout_raw, bool)
            and math.isfinite(timeout_raw)
            and timeout_raw > 0
            else DEFAULT_MCP_TIMEOUT_S
        )

        conc_raw = config_public.get("max_concurrency", MAX_CHANNEL_CONCURRENCY)
        max_conc = (
            conc_raw
            if isinstance(conc_raw, int) and not isinstance(conc_raw, bool) and conc_raw >= 1
            else MAX_CHANNEL_CONCURRENCY
        )

        return cls(
            channel_id=channel_id,
            transport=transport,
            command=str(config_public.get("command") or ""),
            args=args,
            env=env,
            cwd=str(config_public["cwd"]) if config_public.get("cwd") else None,
            allow_stdio=bool(config_public.get("allow_stdio", True)),
            url=str(config_public.get("url") or ""),
            headers=headers,
            allow_private_network=bool(config_public.get("allow_private_network", False)),
            tool_map=tool_map,
            platform=str(config_public["platform"]) if config_public.get("platform") else None,
            content_types=content_types,
            timeout_s=timeout_s,
            max_concurrency=max(1, min(max_conc, MAX_CHANNEL_CONCURRENCY)),
            protocol_version=str(config_public.get("protocol_version") or MCP_PROTOCOL_VERSION),
        )


# --- JSON-RPC / MCP Transport Sessions -----------------------------------------------------------


def _build_safe_subprocess_env(extra_env: Mapping[str, str]) -> dict[str, str]:
    """Inherit host env for PATH/runtime lookup, stripping ``BANYAN_*`` secrets before overlaying config."""
    merged = {k: v for k, v in os.environ.items() if not k.upper().startswith("BANYAN_")}
    for key, value in extra_env.items():
        if "\x00" not in key and "\x00" not in value:
            merged[key] = value
    return merged


class _StdioMcpSession:
    """One JSON-RPC 2.0 MCP session over a child process's stdin/stdout (newline-delimited JSON)."""

    def __init__(self, config: McpChannelConfig, *, terminate_grace_s: float = 2.0) -> None:
        self._config = config
        self._terminate_grace_s = terminate_grace_s
        self._proc: asyncio.subprocess.Process | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._stderr_chunks: list[bytes] = []
        self._stderr_bytes = 0
        self._next_id = 0
        self.last_pid: int | None = None

    async def start(self, deadline: float) -> dict[str, Any]:
        cmd = self._config.command.strip()
        if not cmd or "\x00" in cmd:
            raise McpTransportError("stdio MCP command must be a non-empty executable path")
        for arg in self._config.args:
            if "\x00" in arg:
                raise McpTransportError("stdio MCP arguments must not contain null bytes")

        env = _build_safe_subprocess_env(self._config.env)
        try:
            # Never use shell=True: exec directly with argv list (docs/08 §5.3, docs/11 §5).
            self._proc = await asyncio.create_subprocess_exec(
                cmd,
                *self._config.args,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                cwd=self._config.cwd,
                limit=_STDIO_STREAM_LIMIT,
            )
        except OSError as error:
            raise McpTransportError(f"Failed to start MCP stdio command {cmd!r}: {error}") from error

        self.last_pid = self._proc.pid
        self._stderr_task = asyncio.create_task(self._drain_stderr())

        init_result = await self.request(
            "initialize",
            {
                "protocolVersion": self._config.protocol_version,
                "capabilities": {},
                "clientInfo": {"name": "banyan", "version": __version__},
            },
            deadline=deadline,
        )
        await self.notify("notifications/initialized", deadline=deadline)
        return init_result

    async def _drain_stderr(self) -> None:
        assert self._proc is not None
        stderr = self._proc.stderr
        if stderr is None:
            return
        try:
            while True:
                chunk = await stderr.read(1024)
                if not chunk:
                    break
                if self._stderr_bytes < _STDERR_CAPTURE_LIMIT:
                    take = chunk[: _STDERR_CAPTURE_LIMIT - self._stderr_bytes]
                    self._stderr_chunks.append(take)
                    self._stderr_bytes += len(take)
        except asyncio.CancelledError:
            return
        except OSError:
            return

    def _stderr_preview(self) -> str:
        if not self._stderr_chunks:
            return ""
        return b"".join(self._stderr_chunks).decode("utf-8", errors="replace").strip()[:500]

    def _remaining(self, deadline: float) -> float:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise McpTimeoutError(f"MCP stdio call timed out after {self._config.timeout_s:g}s")
        return remaining

    async def _write_message(self, message: dict[str, Any], deadline: float) -> None:
        assert self._proc is not None and self._proc.stdin is not None
        encoded = (json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            self._proc.stdin.write(encoded)
            await asyncio.wait_for(self._proc.stdin.drain(), timeout=self._remaining(deadline))
        except TimeoutError as error:
            raise McpTimeoutError(f"MCP stdio write timed out after {self._config.timeout_s:g}s") from error
        except (BrokenPipeError, ConnectionResetError, OSError) as error:
            detail = self._stderr_preview()
            suffix = f" (stderr: {detail})" if detail else ""
            raise McpTransportError(f"MCP stdio pipe closed while writing: {error}{suffix}") from error

    async def notify(self, method: str, params: dict[str, Any] | None = None, *, deadline: float) -> None:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        await self._write_message(payload, deadline)

    async def request(
        self, method: str, params: dict[str, Any] | None = None, *, deadline: float
    ) -> dict[str, Any]:
        assert self._proc is not None and self._proc.stdout is not None
        self._next_id += 1
        req_id = self._next_id
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        await self._write_message(payload, deadline)

        while True:
            remaining = self._remaining(deadline)
            try:
                raw_line = await asyncio.wait_for(self._proc.stdout.readline(), timeout=remaining)
            except TimeoutError as error:
                raise McpTimeoutError(
                    f"MCP stdio {method} timed out after {self._config.timeout_s:g}s"
                ) from error
            except ValueError as error:
                raise McpParseError(f"MCP stdio frame exceeded limit: {error}") from error
            except OSError as error:
                raise McpTransportError(f"MCP stdio read error: {error}") from error

            if not raw_line:
                detail = self._stderr_preview()
                suffix = f" (stderr: {detail})" if detail else ""
                raise McpTransportError(f"MCP stdio server closed stdout during {method}{suffix}")

            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError as error:
                logger.warning("MCP stdio %s returned invalid JSON frame", method)
                raise McpParseError(
                    f"Invalid JSON-RPC frame from MCP stdio server during {method}",
                    raw={"raw_line": line[:500]},
                ) from error
            if not isinstance(msg, dict):
                continue
            # Ignore notifications or responses to other request IDs.
            if msg.get("id") != req_id:
                continue
            return _unwrap_jsonrpc_response(msg, method=method)

    async def aclose(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None:
            if proc.stdin is not None:
                with contextlib.suppress(Exception):
                    proc.stdin.close()
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=self._terminate_grace_s)
                except TimeoutError:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
                    with contextlib.suppress(Exception):
                        await proc.wait()
        if self._stderr_task is not None:
            self._stderr_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._stderr_task
            self._stderr_task = None


async def _iter_sse_events(lines: AsyncIterator[str]) -> AsyncIterator[str]:
    """Parse WHATWG ``text/event-stream`` lines into complete event ``data`` payloads."""
    data_lines: list[str] = []
    async for raw_line in lines:
        line = raw_line.rstrip("\r\n")
        if line == "":
            if data_lines:
                yield "\n".join(data_lines)
                data_lines.clear()
            continue
        if line.startswith(":"):
            continue
        field_name, sep, value = line.partition(":")
        if not sep:
            field_name, value = line, ""
        elif value.startswith(" "):
            value = value[1:]
        if field_name == "data":
            data_lines.append(value)
    if data_lines:
        yield "\n".join(data_lines)


def _pinned_request_url(resolved: webhooks_net.ResolvedUrl, ip: webhooks_net.IPAddress) -> str:
    ip_str = str(ip)
    host = f"[{ip_str}]" if ":" in ip_str else ip_str
    return f"{resolved.scheme}://{host}:{resolved.port}{resolved.path}"


class _HttpMcpSession:
    """One JSON-RPC 2.0 Streamable HTTP MCP session (supports JSON & SSE + ``Mcp-Session-Id``)."""

    def __init__(
        self,
        config: McpChannelConfig,
        *,
        client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        resolver: webhooks_net.Resolver | None = None,
    ) -> None:
        self._config = config
        self._external_client = client
        self._transport = transport
        self._resolver = resolver
        self._owned_client: httpx.AsyncClient | None = None
        self._next_id = 0
        self.session_id: str | None = None

    def _client(self) -> httpx.AsyncClient:
        if self._external_client is not None:
            return self._external_client
        if self._owned_client is None:
            self._owned_client = httpx.AsyncClient(
                transport=self._transport,
                timeout=httpx.Timeout(self._config.timeout_s),
                follow_redirects=False,
            )
        return self._owned_client

    def _remaining(self, deadline: float) -> float:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise McpTimeoutError(f"MCP HTTP call timed out after {self._config.timeout_s:g}s")
        return remaining

    def _base_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": self._config.protocol_version,
        }
        for key, value in self._config.headers.items():
            # Never allow user headers to override Host pinning or content negotiation silently.
            if key.lower() != "host":
                headers[key] = value
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        return headers

    def _build_post_targets(
        self, resolved: webhooks_net.ResolvedUrl, headers: dict[str, str]
    ) -> list[tuple[str, dict[str, str], dict[str, Any]]]:
        """Connect directly to validated IPs on live networks (zero DNS rebinding TOCTOU)."""
        if self._external_client is not None or self._transport is not None:
            return [(resolved.url, headers, {})]
        targets: list[tuple[str, dict[str, str], dict[str, Any]]] = []
        for ip in resolved.addresses:
            pinned_url = _pinned_request_url(resolved, ip)
            pinned_headers = {**headers, "Host": resolved.host_header}
            extensions: dict[str, Any] = {}
            if resolved.scheme == "https":
                extensions["sni_hostname"] = resolved.hostname
            targets.append((pinned_url, pinned_headers, extensions))
        return targets

    async def _post_rpc(
        self,
        payload: dict[str, Any],
        *,
        expected_id: int | None,
        method: str,
        deadline: float,
    ) -> dict[str, Any] | None:
        resolved = validate_mcp_url(
            self._config.url,
            allow_private_network=self._config.allow_private_network,
            resolver=self._resolver,
        )
        headers = self._base_headers()
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        client = self._client()
        targets = self._build_post_targets(resolved, headers)

        last_connect_error: httpx.ConnectError | None = None
        for idx, (target_url, req_headers, extensions) in enumerate(targets):
            remaining = self._remaining(deadline)
            try:
                async with asyncio.timeout(remaining):
                    async with client.stream(
                        "POST",
                        target_url,
                        content=body,
                        headers=req_headers,
                        extensions=extensions or None,
                        timeout=httpx.Timeout(remaining),
                        follow_redirects=False,
                    ) as response:
                        new_session_id = response.headers.get("mcp-session-id")
                        if new_session_id and new_session_id.strip():
                            self.session_id = new_session_id.strip()

                        if 300 <= response.status_code < 400:
                            raise McpUrlError(
                                "MCP_REDIRECT_BLOCKED",
                                "Redirects are not followed for MCP HTTP transport "
                                f"(HTTP {response.status_code})",
                            )

                        if expected_id is None:
                            # Notification: 200 / 202 / 204 are all valid.
                            if response.status_code in (200, 202, 204):
                                await response.aread()
                                return None
                            raw_err = (await response.aread()).decode("utf-8", errors="replace").strip()[:300]
                            raise McpTransportError(
                                f"MCP HTTP notification {method} failed "
                                f"(HTTP {response.status_code}): {raw_err}"
                            )

                        if response.status_code >= 500:
                            raw_err = (await response.aread()).decode("utf-8", errors="replace").strip()[:300]
                            raise McpTransportError(
                                f"MCP HTTP server error during {method} "
                                f"(HTTP {response.status_code}): {raw_err}"
                            )
                        if not 200 <= response.status_code < 300:
                            raw_err = (await response.aread()).decode("utf-8", errors="replace").strip()[:300]
                            raise McpRpcError(
                                f"MCP HTTP {method} rejected (HTTP {response.status_code}): {raw_err}",
                                raw={"status_code": response.status_code, "body": raw_err},
                            )

                        content_type = (
                            response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                        )
                        if content_type == "text/event-stream":
                            return await self._read_sse_response(
                                response, expected_id=expected_id, method=method
                            )

                        raw_bytes = await response.aread()
                        if (
                            content_type == "application/json"
                            or content_type.endswith("+json")
                            or not content_type
                        ):
                            try:
                                parsed = json.loads(raw_bytes.decode("utf-8"))
                            except (UnicodeDecodeError, ValueError) as error:
                                logger.warning("MCP HTTP %s returned invalid JSON body", method)
                                raise McpParseError(
                                    f"MCP HTTP {method} returned invalid JSON",
                                    raw={"raw_body": raw_bytes[:500].decode("utf-8", errors="replace")},
                                ) from error
                            if not isinstance(parsed, dict):
                                logger.warning("MCP HTTP %s returned non-object JSON payload", method)
                                raise McpParseError(
                                    f"MCP HTTP {method} returned non-object JSON response",
                                    raw={"data": parsed},
                                )
                            return _unwrap_jsonrpc_response(parsed, method=method)

                        logger.warning(
                            "MCP HTTP %s returned unsupported content-type %r",
                            method,
                            content_type,
                        )
                        raise McpParseError(
                            f"Unsupported MCP HTTP content-type {content_type!r}",
                            raw={"content_type": content_type},
                        )
            except httpx.ConnectError as error:
                last_connect_error = error
                if idx + 1 < len(targets):
                    continue
                raise McpTransportError(f"MCP HTTP connection failed during {method}: {error}") from error
            except (TimeoutError, httpx.TimeoutException) as error:
                raise McpTimeoutError(
                    f"MCP HTTP {method} timed out after {self._config.timeout_s:g}s"
                ) from error
            except httpx.HTTPError as error:
                raise McpTransportError(f"MCP HTTP transport error during {method}: {error}") from error

        assert last_connect_error is not None
        raise McpTransportError(f"MCP HTTP connection failed: {last_connect_error}") from last_connect_error

    async def _read_sse_response(
        self, response: httpx.Response, *, expected_id: int, method: str
    ) -> dict[str, Any]:
        async for event_data in _iter_sse_events(response.aiter_lines()):
            stripped = event_data.strip()
            if not stripped:
                continue
            try:
                msg = json.loads(stripped)
            except ValueError as error:
                logger.warning("MCP HTTP SSE event during %s contained invalid JSON", method)
                raise McpParseError(
                    f"MCP HTTP SSE event contained invalid JSON during {method}",
                    raw={"event_data": stripped[:500]},
                ) from error
            if not isinstance(msg, dict):
                continue
            if msg.get("id") != expected_id:
                continue
            return _unwrap_jsonrpc_response(msg, method=method)
        raise McpTransportError(f"MCP HTTP SSE stream ended before returning a response for {method}")

    async def start(self, deadline: float) -> dict[str, Any]:
        init_result = await self.request(
            "initialize",
            {
                "protocolVersion": self._config.protocol_version,
                "capabilities": {},
                "clientInfo": {"name": "banyan", "version": __version__},
            },
            deadline=deadline,
        )
        await self.notify("notifications/initialized", deadline=deadline)
        return init_result

    async def notify(self, method: str, params: dict[str, Any] | None = None, *, deadline: float) -> None:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        await self._post_rpc(payload, expected_id=None, method=method, deadline=deadline)

    async def request(
        self, method: str, params: dict[str, Any] | None = None, *, deadline: float
    ) -> dict[str, Any]:
        self._next_id += 1
        req_id = self._next_id
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        result = await self._post_rpc(payload, expected_id=req_id, method=method, deadline=deadline)
        assert result is not None
        return result

    async def aclose(self) -> None:
        if self._owned_client is not None:
            await self._owned_client.aclose()
            self._owned_client = None


def _unwrap_jsonrpc_response(message: dict[str, Any], *, method: str) -> dict[str, Any]:
    if "error" in message and message["error"] is not None:
        err = message["error"]
        if isinstance(err, dict):
            msg = str(err.get("message") or f"JSON-RPC error during {method}")
            rpc_code = err.get("code") if isinstance(err.get("code"), int) else None
            raise McpRpcError(msg, rpc_code=rpc_code, raw=err)
        raise McpRpcError(str(err), raw={"error": err})
    result = message.get("result")
    if not isinstance(result, dict):
        logger.warning("MCP %s JSON-RPC response missing object result", method)
        raise McpParseError(f"MCP {method} response is missing an object result", raw=message)
    return result


def _parse_tool_call_result(tool_name: str, result: dict[str, Any]) -> dict[str, Any]:
    """Parse an MCP ``tools/call`` result into a JSON dict without ever retrying on parse errors."""
    if result.get("isError") is True:
        error_text = (
            _collect_text_blocks(result.get("content")) or f"MCP tool {tool_name!r} returned an error"
        )
        raise McpRpcError(error_text, raw=result)

    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        return structured
    if isinstance(structured, list):
        return {"items": structured}

    content = result.get("content")
    if isinstance(content, list):
        text = _collect_text_blocks(content)
        if not text:
            logger.warning("MCP tool %s returned empty content", tool_name)
            raise McpParseError(f"MCP tool {tool_name!r} returned empty content", raw=result)
        try:
            parsed = json.loads(text)
        except ValueError as error:
            logger.warning("MCP tool %s returned unparseable non-JSON text", tool_name)
            raise McpParseError(
                f"MCP tool {tool_name!r} returned invalid JSON payload",
                raw={"text": text[:500]},
            ) from error
        if isinstance(parsed, dict):
            return parsed
        if isinstance(parsed, list):
            return {"items": parsed}
        logger.warning("MCP tool %s returned unsupported JSON scalar", tool_name)
        raise McpParseError(
            f"MCP tool {tool_name!r} returned non-object JSON payload",
            raw={"value": parsed},
        )

    logger.warning("MCP tool %s response missing content and structuredContent", tool_name)
    raise McpParseError(f"MCP tool {tool_name!r} response missing content", raw=result)


def _collect_text_blocks(content: Any) -> str:
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
            parts.append(block["text"])
    return "\n".join(parts).strip()


# --- Extraction helpers (flexible community MCP schemas) -----------------------------------------


def _first_present(data: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in data and data[key] is not None:
            return data[key]
    return None


def _first_str(data: Mapping[str, Any], *keys: str) -> str | None:
    for key in keys:
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, int) and not isinstance(val, bool):
            return str(val)
    return None


def _first_int(data: Mapping[str, Any], *keys: str) -> int | None:
    for key in keys:
        if key in data:
            parsed = optional_int(data[key])
            if parsed is not None:
                return parsed
    return None


def _parse_iso_datetime(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _interpret_login_status(parsed: Mapping[str, Any]) -> tuple[AccountHealthStatus, str | None]:
    status_raw = _first_str(parsed, "status", "login_status", "state")
    if status_raw:
        lowered = status_raw.lower()
        if lowered in ("ok", "active", "logged_in", "authenticated", "valid", "online"):
            return ("active", None)
        if lowered in ("expiring", "needs_refresh", "warning"):
            return ("expiring", _first_str(parsed, "message", "error", "reason"))
        if lowered in ("expired", "logged_out", "unauthenticated", "invalid", "offline"):
            return ("expired", _first_str(parsed, "message", "error", "reason") or "Login expired")

    bool_val = _first_present(parsed, "logged_in", "is_logged_in", "authenticated", "valid", "ok")
    if isinstance(bool_val, bool):
        if bool_val:
            return ("active", None)
        return ("expired", _first_str(parsed, "message", "error", "reason") or "Not logged in")

    return ("unknown", "Could not determine login status from MCP check_login response")


def _is_high_risk_platform(platform: str) -> bool:
    """Fail-closed high-risk check: unknown platforms and ``risk_level == 'high'`` are blocked."""
    capability = get_platform(platform)
    return capability is None or capability.risk_level == "high"


def _account_capabilities(config: McpChannelConfig, platform: str) -> tuple[str, ...]:
    caps: list[str] = []
    high_risk = _is_high_risk_platform(platform)
    if not high_risk:
        has_generic_publish = bool(config.tool_map.get("publish"))
        types = config.content_types or ("dynamic",)
        for ct in types:
            if config.tool_map.get(f"publish:{ct}") or has_generic_publish:
                caps.append(f"publish:{ct}")
        for key in sorted(config.tool_map):
            if key.startswith("publish:"):
                cap = key
                if cap not in caps:
                    caps.append(cap)
    if config.tool_map.get("account_profile"):
        caps.append("metrics:account")
    if config.tool_map.get("post_metrics"):
        caps.append("metrics:post")
    if config.tool_map.get("check_login"):
        caps.append("account:health")
    return tuple(caps)


def _account_from_payload(
    data: Mapping[str, Any],
    *,
    default_platform: str,
    status: AccountHealthStatus,
    config: McpChannelConfig,
) -> DiscoveredAccount | None:
    nested = data.get("account") or data.get("user") or data.get("profile")
    source: Mapping[str, Any] = nested if isinstance(nested, Mapping) else data
    platform = _first_str(source, "platform", "platform_code") or default_platform
    remote_id = _first_str(
        source, "remote_account_id", "account_id", "user_id", "uid", "mid", "red_id", "id", "handle"
    )
    if not remote_id:
        return None
    handle = _first_str(source, "handle", "username", "red_id", "screen_name")
    display_name = _first_str(source, "display_name", "nickname", "name", "uname") or handle or remote_id
    avatar_url = _first_str(source, "avatar_url", "avatar", "face", "profile_image_url")
    profile_url = _first_str(source, "profile_url", "homepage", "url")
    return DiscoveredAccount(
        platform=platform,
        remote_account_id=remote_id,
        handle=handle,
        display_name=display_name,
        avatar_url=avatar_url,
        profile_url=profile_url,
        status=status,
        capabilities=_account_capabilities(config, platform),
        raw=dict(data),
    )


def _resolve_local_media_paths(target: TargetSnapshot) -> list[dict[str, Any]]:
    """Attach resolved local file paths to media entries and verify readability when paths are given."""
    raw_media = target.payload.get("media")
    if not raw_media or not isinstance(raw_media, list):
        return []
    base_dir = Path(target.data_dir).resolve() if target.data_dir else None
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_media):
        if not isinstance(item, Mapping):
            raise ValueError(f"payload.media[{idx}] must be an object")
        entry = dict(item)
        material_id = str(item.get("material_id") or "")
        raw_path = (
            target.media_paths.get(material_id)
            or (item.get("path") if isinstance(item.get("path"), str) else None)
            or (item.get("file_path") if isinstance(item.get("file_path"), str) else None)
        )
        if raw_path and raw_path.strip():
            candidate = Path(raw_path.strip())
            if base_dir is not None and not candidate.is_absolute():
                candidate = (base_dir / candidate).resolve()
            else:
                candidate = candidate.resolve()
            if base_dir is not None and not candidate.is_relative_to(base_dir):
                raise ValueError(f"Media path escapes data directory for media[{idx}]")
            if not candidate.is_file() or not os.access(candidate, os.R_OK):
                raise ValueError(f"Media file is missing or unreadable: {candidate.name}")
            entry["file_path"] = str(candidate)
        out.append(entry)
    return out


# --- External MCP Client Channel Adapter ---------------------------------------------------------


class McpClientChannel:
    """External MCP client adapter implementing ``Publisher`` and ``Collector`` (docs/05 §5.3)."""

    kind = "mcp"

    def __init__(
        self,
        config: McpChannelConfig,
        *,
        stdio_enabled: bool | None = None,
        http_client: httpx.AsyncClient | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
        resolver: webhooks_net.Resolver | None = None,
        terminate_grace_s: float = 2.0,
    ) -> None:
        self.config = config
        self.timeout_s = config.timeout_s
        self._stdio_enabled = (not is_running_in_container()) if stdio_enabled is None else stdio_enabled
        self._http_client = http_client
        self._http_transport = http_transport
        self._resolver = resolver
        self._terminate_grace_s = terminate_grace_s
        self.last_stdio_pid: int | None = None
        self.last_session_id: str | None = None

    def _create_session(self) -> _StdioMcpSession | _HttpMcpSession:
        if self.config.transport == "stdio":
            if not self._stdio_enabled or not self.config.allow_stdio:
                raise McpTransportDisabledError(
                    "MCP stdio transport is disabled in this runtime; use an HTTP MCP sidecar (docs/13 §5)"
                )
            return _StdioMcpSession(self.config, terminate_grace_s=self._terminate_grace_s)
        return _HttpMcpSession(
            self.config,
            client=self._http_client,
            transport=self._http_transport,
            resolver=self._resolver,
        )

    @contextlib.asynccontextmanager
    async def _open_session(self, *, deadline: float) -> AsyncIterator[_StdioMcpSession | _HttpMcpSession]:
        sem = _get_channel_semaphore(self.config.channel_id, self.config.max_concurrency)
        async with sem:
            session = self._create_session()
            try:
                await session.start(deadline)
                if isinstance(session, _StdioMcpSession):
                    self.last_stdio_pid = session.last_pid
                elif isinstance(session, _HttpMcpSession):
                    self.last_session_id = session.session_id
                yield session
            finally:
                if isinstance(session, _StdioMcpSession) and session.last_pid is not None:
                    self.last_stdio_pid = session.last_pid
                elif isinstance(session, _HttpMcpSession) and session.session_id is not None:
                    self.last_session_id = session.session_id
                await session.aclose()

    def _deadline(self) -> float:
        return time.monotonic() + self.timeout_s

    async def _call_tool_in_session(
        self,
        session: _StdioMcpSession | _HttpMcpSession,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        deadline: float,
    ) -> dict[str, Any]:
        raw_result = await session.request(
            "tools/call",
            {"name": tool_name, "arguments": arguments},
            deadline=deadline,
        )
        return _parse_tool_call_result(tool_name, raw_result)

    async def _call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        deadline = self._deadline()
        async with self._open_session(deadline=deadline) as session:
            return await self._call_tool_in_session(session, tool_name, arguments, deadline=deadline)

    def _publish_tool_name(self, content_type: str) -> str | None:
        return self.config.tool_map.get(f"publish:{content_type}") or self.config.tool_map.get("publish")

    # --- Discovery -------------------------------------------------------------------------------

    async def discover_tools(self) -> list[DiscoveredTool]:
        """Connect to the MCP server and return all tools from ``tools/list``."""
        deadline = self._deadline()
        tools: list[DiscoveredTool] = []
        async with self._open_session(deadline=deadline) as session:
            cursor: str | None = None
            for _ in range(MAX_TOOLS_PAGES):
                params: dict[str, Any] = {"cursor": cursor} if cursor else {}
                result = await session.request("tools/list", params, deadline=deadline)
                raw_tools = result.get("tools")
                if not isinstance(raw_tools, list):
                    logger.warning("MCP tools/list response missing 'tools' array")
                    raise McpParseError("MCP tools/list response missing 'tools' list", raw=result)
                for item in raw_tools:
                    if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                        continue
                    schema = item.get("inputSchema")
                    tools.append(
                        DiscoveredTool(
                            name=item["name"],
                            description=str(item.get("description") or ""),
                            input_schema=dict(schema) if isinstance(schema, dict) else {},
                        )
                    )
                next_cursor = result.get("nextCursor")
                if not isinstance(next_cursor, str) or not next_cursor:
                    break
                cursor = next_cursor
        return tools

    async def discover_accounts(self, *, platform: str | None = None) -> list[DiscoveredAccount]:
        """Discover remote accounts via ``list_accounts`` or ``check_login`` + ``account_profile``."""
        default_platform = platform or self.config.platform or "unknown"
        deadline = self._deadline()

        async with self._open_session(deadline=deadline) as session:
            list_tool = self.config.tool_map.get("list_accounts")
            if list_tool:
                parsed = await self._call_tool_in_session(session, list_tool, {}, deadline=deadline)
                items = parsed.get("accounts") or parsed.get("items") or []
                if not isinstance(items, list):
                    raise McpParseError("MCP list_accounts did not return an account list", raw=parsed)
                discovered: list[DiscoveredAccount] = []
                for entry in items:
                    if not isinstance(entry, Mapping):
                        continue
                    status, _ = _interpret_login_status(entry)
                    acct = _account_from_payload(
                        entry,
                        default_platform=default_platform,
                        status=status if status != "unknown" else "active",
                        config=self.config,
                    )
                    if acct is not None:
                        discovered.append(acct)
                return discovered

            login_status: AccountHealthStatus = "unknown"
            login_data: dict[str, Any] = {}
            check_tool = self.config.tool_map.get("check_login")
            if check_tool:
                login_data = await self._call_tool_in_session(session, check_tool, {}, deadline=deadline)
                login_status, _ = _interpret_login_status(login_data)

            profile_data: dict[str, Any] = {}
            profile_tool = self.config.tool_map.get("account_profile")
            if profile_tool and login_status != "expired":
                profile_data = await self._call_tool_in_session(session, profile_tool, {}, deadline=deadline)

            merged = {**login_data, **profile_data}
            if not merged:
                return []
            acct = _account_from_payload(
                merged,
                default_platform=default_platform,
                status=login_status if login_status != "unknown" else "active",
                config=self.config,
            )
            return [acct] if acct is not None else []

    # --- Publisher -------------------------------------------------------------------------------

    async def health(self) -> ChannelHealth:
        """Check MCP server reachability and (when mapped) platform login status."""
        check_tool = self.config.tool_map.get("check_login")
        deadline = self._deadline()
        try:
            async with self._open_session(deadline=deadline) as session:
                if check_tool:
                    parsed = await self._call_tool_in_session(session, check_tool, {}, deadline=deadline)
                    account_status, err = _interpret_login_status(parsed)
                    account = _account_from_payload(
                        parsed,
                        default_platform=self.config.platform or "unknown",
                        status=account_status,
                        config=self.config,
                    )
                    if account_status == "active":
                        return ChannelHealth(
                            status="ok", account_status="active", account=account, raw=parsed
                        )
                    return ChannelHealth(
                        status="degraded",
                        account_status=account_status,
                        error=err,
                        account=account,
                        raw=parsed,
                    )
                result = await session.request("tools/list", {}, deadline=deadline)
                raw_tools = result.get("tools")
                tool_names = (
                    [t["name"] for t in raw_tools if isinstance(t, dict) and isinstance(t.get("name"), str)]
                    if isinstance(raw_tools, list)
                    else []
                )
                return ChannelHealth(status="ok", account_status=None, raw={"tools": tool_names})
        except McpParseError as error:
            return ChannelHealth(
                status="degraded", account_status="unknown", error=error.message, raw=error.raw
            )
        except (McpRpcError, McpClientError) as error:
            return ChannelHealth(status="down", account_status="unknown", error=error.message, raw=error.raw)

    def _check_publish_platform(self, target_platform: str) -> tuple[str, str] | None:
        """Return ``(error_code, message)`` when publishing is blocked by risk or platform policy."""
        if _is_high_risk_platform(target_platform):
            return (
                "HIGH_RISK_MCP_PUBLISH_FORBIDDEN",
                f"MCP publishing is forbidden for high-risk platform '{target_platform}' (docs/05 §5.3)",
            )
        if self.config.platform is not None:
            if _is_high_risk_platform(self.config.platform):
                return (
                    "HIGH_RISK_MCP_PUBLISH_FORBIDDEN",
                    f"MCP channel is bound to high-risk platform '{self.config.platform}' "
                    "and cannot publish (docs/05 §5.3)",
                )
            if self.config.platform != target_platform:
                return (
                    "PLATFORM_MISMATCH",
                    f"MCP channel is configured for platform '{self.config.platform}', "
                    f"not '{target_platform}'",
                )
        return None

    async def fill(self, target: TargetSnapshot) -> FillResult:
        """Validate safety rules, tool mapping, and media paths locally (no remote mutation)."""
        blocked = self._check_publish_platform(target.platform)
        if blocked is not None:
            code, msg = blocked
            raise McpSafetyError(msg, code=code)
        if self.config.content_types and target.content_type not in self.config.content_types:
            raise ValueError(
                f"MCP channel does not allow content_type {target.content_type!r} "
                f"(enabled: {', '.join(self.config.content_types)})"
            )
        tool_name = self._publish_tool_name(target.content_type)
        if not tool_name:
            raise McpToolNotMappedError("publish")

        media_entries = _resolve_local_media_paths(target)
        return FillResult(
            state="ready",
            handle=f"mcp:{self.config.channel_id}:{target.target_id}",
            summary={
                "platform": target.platform,
                "content_type": target.content_type,
                "tool": tool_name,
                "media_count": len(media_entries),
            },
        )

    async def submit(self, target: TargetSnapshot, handle: str | None) -> SubmitResult:
        """Invoke the mapped MCP ``publish`` tool.

        - Refuses ``high``-risk platforms and platform mismatches immediately before touching transport.
        - Maps transport timeouts, disconnects, HTTP 5xx, and unparseable success responses to
          ``state="unknown"`` so callers NEVER auto-retry.
        - Maps explicit MCP tool errors (``isError: true`` / JSON-RPC error) to ``state="failed"``.
        """
        # Hard safety check (docs/05 §5.3, docs/08 §5.4): never publish to high-risk platforms via MCP.
        blocked = self._check_publish_platform(target.platform)
        if blocked is not None:
            code, msg = blocked
            return SubmitResult(state="failed", error=msg, error_code=code)

        if self.config.content_types and target.content_type not in self.config.content_types:
            return SubmitResult(
                state="failed",
                error=f"MCP channel does not allow content_type {target.content_type!r}",
                error_code="CONTENT_TYPE_NOT_ALLOWED",
            )

        tool_name = self._publish_tool_name(target.content_type)
        if not tool_name:
            return SubmitResult(
                state="failed",
                error="MCP publish tool is not configured in tool_map",
                error_code="MCP_TOOL_NOT_MAPPED",
            )

        try:
            media_entries = _resolve_local_media_paths(target)
        except ValueError as error:
            return SubmitResult(state="failed", error=str(error), error_code="VALIDATION_FAILED")

        arguments: dict[str, Any] = {
            "platform": target.platform,
            "content_type": target.content_type,
            "title": str(target.payload.get("title") or ""),
            "body": str(target.payload.get("body") or ""),
            "tags": list(target.payload.get("tags") or []),
            "media": media_entries,
            "extra": dict(target.payload.get("extra") or {}),
        }
        if target.remote_account_id:
            arguments["remote_account_id"] = target.remote_account_id
        if target.account_handle:
            arguments["account_handle"] = target.account_handle

        deadline = self._deadline()
        session_started = False
        try:
            async with self._open_session(deadline=deadline) as session:
                session_started = True
                parsed = await self._call_tool_in_session(session, tool_name, arguments, deadline=deadline)
        except (McpUrlError, McpTransportDisabledError, McpSafetyError) as error:
            # Blocked before any publish call could be sent.
            return SubmitResult(state="failed", error=error.message, error_code=error.code)
        except McpRpcError as error:
            return SubmitResult(state="failed", error=error.message, error_code=error.code, raw=error.raw)
        except McpParseError as error:
            # Server executed and returned something unparseable — never retry (docs/08 §5.3).
            return SubmitResult(
                state="unknown",
                error=error.message,
                error_code=error.code,
                details={"cause": "parse_error"},
                raw=error.raw,
            )
        except McpTimeoutError as error:
            if not session_started:
                return SubmitResult(
                    state="failed",
                    error=error.message,
                    error_code=error.code,
                )
            return SubmitResult(
                state="unknown",
                error=error.message,
                error_code="OUTCOME_UNKNOWN",
                details={"cause": "timeout"},
            )
        except McpTransportError as error:
            if not session_started:
                return SubmitResult(
                    state="failed",
                    error=error.message,
                    error_code=error.code,
                    raw=error.raw,
                )
            return SubmitResult(
                state="unknown",
                error=error.message,
                error_code="OUTCOME_UNKNOWN",
                details={"cause": "transport_disconnect"},
                raw=error.raw,
            )

        post_url = _first_str(parsed, "post_url", "url", "link", "note_url", "video_url", "article_url")
        external_id = _first_str(
            parsed, "external_id", "remote_id", "post_id", "bvid", "aid", "note_id", "article_id", "id"
        )
        status_lower = str(parsed.get("status") or "").strip().lower()
        raw_error = parsed.get("error")
        explicit_failure = (
            parsed.get("ok") is False
            or parsed.get("success") is False
            or status_lower in ("failed", "error", "rejected")
        )
        error_without_post = bool(raw_error) and not post_url and not external_id
        if explicit_failure or error_without_post:
            if isinstance(raw_error, Mapping):
                err_msg = _first_str(raw_error, "message", "detail", "reason") or str(raw_error)
            else:
                err_msg = (
                    _first_str(parsed, "error", "message", "reason") or "MCP publish tool reported failure"
                )
            return SubmitResult(
                state="failed",
                error=err_msg,
                error_code="CHANNEL_REFUSED",
                raw=parsed,
            )

        published_at = _parse_iso_datetime(parsed.get("published_at")) or utcnow()
        return SubmitResult(
            state="success",
            post_url=post_url,
            external_id=external_id,
            published_at=published_at,
            raw=parsed,
        )

    async def reconcile(
        self, target: TargetSnapshot, *, started_at: datetime | None = None
    ) -> ReconcileResult:
        return ReconcileResult(
            state="still_unknown",
            error=(
                "External MCP channels do not support automatic post reconciliation; verify on the platform"
            ),
        )

    async def cancel(self, handle: str) -> None:
        return None

    # --- Collector -------------------------------------------------------------------------------

    async def collect_account(
        self, request: AccountCollectRequest | None = None
    ) -> AccountSnapshotData | None:
        """Fetch account profile metrics via ``tool_map['account_profile']`` (missing stay ``None``)."""
        tool_name = self.config.tool_map.get("account_profile")
        if not tool_name:
            raise McpToolNotMappedError("account_profile")

        arguments: dict[str, Any] = {}
        if request is not None:
            if request.remote_account_id:
                arguments["remote_account_id"] = request.remote_account_id
            if request.account_handle:
                arguments["account_handle"] = request.account_handle
            if request.platform:
                arguments["platform"] = request.platform

        parsed = await self._call_tool(tool_name, arguments)
        metrics_raw = parsed.get("metrics") or parsed.get("stats") or parsed.get("public_metrics")
        source: Mapping[str, Any] = {**parsed, **metrics_raw} if isinstance(metrics_raw, Mapping) else parsed
        return AccountSnapshotData(
            followers=_first_int(source, "followers", "follower_count", "fans", "fans_count"),
            following=_first_int(source, "following", "following_count", "follows", "follow_count"),
            posts_count=_first_int(
                source, "posts_count", "post_count", "notes_count", "video_count", "articles_count"
            ),
            likes_total=_first_int(source, "likes_total", "liked_count", "total_likes", "likes"),
            reads_total=_first_int(source, "reads_total", "views_total", "total_views", "play_count"),
            collects_total=_first_int(
                source, "collects_total", "collected_count", "favorites_total", "saves_total"
            ),
            captured_at=utcnow(),
            source="mcp",
            raw=parsed,
        )

    async def collect_post(self, request: PostCollectRequest | str) -> PostMetricData | None:
        """Fetch post metrics via ``tool_map['post_metrics']`` (missing stay ``None``)."""
        tool_name = self.config.tool_map.get("post_metrics")
        if not tool_name:
            raise McpToolNotMappedError("post_metrics")

        if isinstance(request, str):
            remote_id = request.strip()
            if not remote_id:
                raise ValueError("remote_id is required to collect post metrics")
            arguments: dict[str, Any] = {"post_id": remote_id, "remote_id": remote_id}
        else:
            remote_id = request.remote_id.strip()
            if not remote_id:
                raise ValueError("remote_id is required to collect post metrics")
            arguments = {"post_id": remote_id, "remote_id": remote_id, "platform": request.platform}
            if request.post_url:
                arguments["post_url"] = request.post_url
            if request.remote_account_id:
                arguments["remote_account_id"] = request.remote_account_id

        parsed = await self._call_tool(tool_name, arguments)
        if parsed.get("found") is False or parsed.get("deleted") is True:
            return None
        metrics_raw = parsed.get("metrics") or parsed.get("stats") or parsed.get("stat")
        source: Mapping[str, Any] = {**parsed, **metrics_raw} if isinstance(metrics_raw, Mapping) else parsed
        return PostMetricData(
            views=_first_int(source, "views", "view_count", "view", "play", "reads", "impressions"),
            likes=_first_int(source, "likes", "like_count", "liked_count", "like", "upvotes"),
            comments=_first_int(source, "comments", "comment_count", "reply_count", "reply"),
            shares=_first_int(source, "shares", "share_count", "share", "reposts", "forward_count"),
            saves=_first_int(
                source, "saves", "save_count", "collect_count", "collected_count", "favorite", "bookmarks"
            ),
            captured_at=utcnow(),
            source="mcp",
            raw=parsed,
        )
