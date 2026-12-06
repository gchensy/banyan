"""Webhook SSRF protection, HMAC-SHA256 signing, and pinned-IP HTTP delivery (docs/09 §6, docs/11 §8).

Every webhook URL is validated both when saved (before opening a DB write transaction) and immediately
before sending an HTTP request. Validation resolves DNS, rejects any private, loopback, link-local,
metadata, CGNAT, multicast, reserved or IPv4-mapped private address, and connects directly to the
validated IP while preserving the original ``Host`` header and TLS SNI/certificate verification.
Redirects (3xx) are never followed.
"""

import hashlib
import hmac
import http.client
import ipaddress
import json
import socket
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from urllib.parse import quote, urlsplit

from . import __version__
from .clock import utcnow

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
Resolver = Callable[[str, int], list[IPAddress]]
Transport = Callable[["ResolvedUrl", dict[str, str], bytes, float], tuple[int, str]]

MAX_URL_LENGTH = 1000
DEFAULT_TIMEOUT_S = 10.0
MAX_RESPONSE_BYTES = 4096
MAX_ERROR_LENGTH = 500
USER_AGENT = f"Banyan-Webhook/{__version__}"

# Explicit defense-in-depth blocklist on top of stdlib ipaddress flags.
_BLOCKED_NETWORKS = (
    ipaddress.ip_network("0.0.0.0/8"),  # "this network"
    ipaddress.ip_network("10.0.0.0/8"),  # RFC 1918
    ipaddress.ip_network("100.64.0.0/10"),  # CGNAT / shared address space (RFC 6598)
    ipaddress.ip_network("127.0.0.0/8"),  # IPv4 loopback
    ipaddress.ip_network("169.254.0.0/16"),  # link-local & cloud metadata (169.254.169.254)
    ipaddress.ip_network("172.16.0.0/12"),  # RFC 1918
    ipaddress.ip_network("192.168.0.0/16"),  # RFC 1918
    ipaddress.ip_network("224.0.0.0/4"),  # IPv4 multicast
    ipaddress.ip_network("240.0.0.0/4"),  # reserved & broadcast
    ipaddress.ip_network("::/128"),  # IPv6 unspecified
    ipaddress.ip_network("::1/128"),  # IPv6 loopback
    ipaddress.ip_network("64:ff9b::/96"),  # NAT64 well-known prefix
    ipaddress.ip_network("64:ff9b:1::/48"),  # NAT64 local-use prefix
    ipaddress.ip_network("fc00::/7"),  # IPv6 ULA
    ipaddress.ip_network("fe80::/10"),  # IPv6 link-local
    ipaddress.ip_network("fec0::/10"),  # deprecated IPv6 site-local
    ipaddress.ip_network("ff00::/8"),  # IPv6 multicast
)


class WebhookUrlError(ValueError):
    """A webhook URL is syntactically invalid or blocked by SSRF policy."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ResolvedUrl:
    """A validated public http(s) URL and the public IP addresses it resolved to."""

    url: str
    scheme: Literal["http", "https"]
    hostname: str
    port: int
    path: str
    host_header: str
    addresses: tuple[IPAddress, ...]


@dataclass(frozen=True)
class DeliveryResult:
    """Outcome of a single outbound webhook HTTP attempt."""

    success: bool
    status_code: int | None
    error: str | None
    duration_ms: int
    retryable: bool


def is_public_ip(ip: IPAddress) -> bool:
    """True only for globally routable unicast addresses (unwrapping IPv4-mapped / tunnel IPv6)."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return is_public_ip(ip.ipv4_mapped)
        if ip.sixtofour is not None and not is_public_ip(ip.sixtofour):
            return False
        if ip.teredo is not None:
            server, client = ip.teredo
            if not is_public_ip(server) or not is_public_ip(client):
                return False
        if ip.is_site_local:
            return False
    if (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False
    return not any(ip in network for network in _BLOCKED_NETWORKS)


def default_resolve(hostname: str, port: int) -> list[IPAddress]:
    """Resolve ``hostname`` via OS DNS and return unique IPv4/IPv6 addresses in resolution order."""
    infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    seen: list[IPAddress] = []
    for _family, _socktype, _proto, _canonname, sockaddr in infos:
        raw = str(sockaddr[0])
        if "%" in raw:
            raw = raw.split("%", 1)[0]
        ip = ipaddress.ip_address(raw)
        if ip not in seen:
            seen.append(ip)
    return seen


def _parse_ip_literal(host: str) -> IPAddress | None:
    """Parse canonical IPv4/IPv6 literals and non-canonical numeric IPv4 forms (decimal, hex, octal)."""
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    try:
        packed = socket.inet_aton(host)
    except OSError:
        return None
    return ipaddress.IPv4Address(packed)


def _format_host_header(hostname: str, scheme: Literal["http", "https"], port: int) -> str:
    host_part = f"[{hostname}]" if ":" in hostname else hostname
    default_port = 443 if scheme == "https" else 80
    return host_part if port == default_port else f"{host_part}:{port}"


def validate_url(raw_url: str, *, resolver: Resolver | None = None) -> ResolvedUrl:
    """Validate scheme, syntax, DNS resolution, and public IP rules (docs/11 §8)."""
    url = raw_url.strip()
    if not url or len(url) > MAX_URL_LENGTH:
        raise WebhookUrlError(
            "INVALID_WEBHOOK_URL", f"Webhook URL must be 1 to {MAX_URL_LENGTH} characters long"
        )
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in url):
        raise WebhookUrlError(
            "INVALID_WEBHOOK_URL", "Webhook URL must not contain whitespace or control chars"
        )
    parts = urlsplit(url)
    scheme_raw = parts.scheme.lower()
    if scheme_raw not in ("http", "https"):
        raise WebhookUrlError("INVALID_WEBHOOK_URL", "Webhook URL must use http or https")
    scheme: Literal["http", "https"] = "https" if scheme_raw == "https" else "http"
    if parts.username is not None or parts.password is not None:
        raise WebhookUrlError("INVALID_WEBHOOK_URL", "Webhook URL must not contain embedded credentials")
    if not parts.netloc or not parts.hostname:
        raise WebhookUrlError("INVALID_WEBHOOK_URL", "Webhook URL must include a host")
    try:
        explicit_port = parts.port
    except ValueError as error:
        raise WebhookUrlError("INVALID_WEBHOOK_URL", "Webhook URL has an invalid port") from error
    port = explicit_port if explicit_port is not None else (443 if scheme == "https" else 80)
    if not 1 <= port <= 65535:
        raise WebhookUrlError("INVALID_WEBHOOK_URL", "Webhook URL port must be between 1 and 65535")

    raw_host = parts.hostname.lower()
    if "%" in raw_host:
        raise WebhookUrlError("INVALID_WEBHOOK_URL", "Webhook URL host must not contain a zone identifier")
    host_nodot = raw_host.rstrip(".")
    if not host_nodot:
        raise WebhookUrlError("INVALID_WEBHOOK_URL", "Webhook URL must include a host")
    if host_nodot == "localhost" or host_nodot.endswith(".localhost"):
        raise WebhookUrlError("WEBHOOK_URL_BLOCKED", "Webhook URL must not target localhost")

    addresses: tuple[IPAddress, ...]
    literal_ip = _parse_ip_literal(host_nodot)
    if literal_ip is not None:
        if not is_public_ip(literal_ip):
            raise WebhookUrlError(
                "WEBHOOK_URL_BLOCKED", "Webhook URL must not target a private, loopback, or reserved address"
            )
        ascii_host = str(literal_ip)
        addresses = (literal_ip,)
    else:
        try:
            ascii_host = host_nodot.encode("idna").decode("ascii")
        except UnicodeError as error:
            raise WebhookUrlError("INVALID_WEBHOOK_URL", "Webhook URL host is not valid") from error
        resolve_fn = resolver or RESOLVER
        try:
            resolved = resolve_fn(ascii_host, port)
        except OSError as error:
            raise WebhookUrlError("WEBHOOK_URL_BLOCKED", "Webhook host could not be resolved") from error
        if not resolved:
            raise WebhookUrlError("WEBHOOK_URL_BLOCKED", "Webhook host did not resolve to any IP address")
        unique: list[IPAddress] = []
        for ip in resolved:
            if not is_public_ip(ip):
                raise WebhookUrlError(
                    "WEBHOOK_URL_BLOCKED",
                    "Webhook URL resolves to a private, loopback, or reserved address",
                )
            if ip not in unique:
                unique.append(ip)
        addresses = tuple(unique)

    path = quote(parts.path or "/", safe="/:@!$&'()*+,;=-._~%")
    if parts.query:
        path = f"{path}?{quote(parts.query, safe='=&/:@!$()*+,;?-._~%')}"
    host_header = _format_host_header(ascii_host, scheme, port)
    return ResolvedUrl(
        url=url,
        scheme=scheme,
        hostname=ascii_host,
        port=port,
        path=path,
        host_header=host_header,
        addresses=addresses,
    )


def canonical_body(payload: dict[str, Any]) -> bytes:
    """Canonical UTF-8 JSON representation signed by ``X-Banyan-Signature``."""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")


def sign_payload(secret: str, timestamp: int | str, body: bytes) -> str:
    """``sha256=<HMAC-SHA256(secret, timestamp + '.' + body)>`` (docs/09 §6)."""
    signing_input = f"{timestamp}.".encode() + body
    mac = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).hexdigest()
    return f"sha256={mac}"


def verify_signature(secret: str, timestamp: int | str, body: bytes, signature: str) -> bool:
    return hmac.compare_digest(sign_payload(secret, timestamp, body), signature)


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """Connects directly to a pre-validated IP address (zero DNS rebinding TOCTOU)."""

    def __init__(self, connect_ip: str, port: int, *, timeout: float) -> None:
        super().__init__(connect_ip, port=port, timeout=timeout)
        self._connect_ip = connect_ip

    def connect(self) -> None:
        self.sock = socket.create_connection((self._connect_ip, self.port), self.timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Connects directly to a pre-validated IP while verifying TLS against the original hostname."""

    def __init__(
        self,
        connect_ip: str,
        port: int,
        *,
        server_hostname: str,
        timeout: float,
        context: ssl.SSLContext | None = None,
    ) -> None:
        ssl_context = context or ssl.create_default_context()
        super().__init__(connect_ip, port=port, timeout=timeout, context=ssl_context)
        self._connect_ip = connect_ip
        self._server_hostname = server_hostname
        self._ssl_context = ssl_context

    def connect(self) -> None:
        raw = socket.create_connection((self._connect_ip, self.port), self.timeout)
        try:
            self.sock = self._ssl_context.wrap_socket(raw, server_hostname=self._server_hostname)
        except Exception:
            raw.close()
            raise


def _send_to_ip(
    resolved: ResolvedUrl,
    ip: IPAddress,
    headers: dict[str, str],
    body: bytes,
    timeout_s: float,
) -> tuple[int, str]:
    conn: http.client.HTTPConnection
    if resolved.scheme == "https":
        conn = _PinnedHTTPSConnection(
            str(ip), resolved.port, server_hostname=resolved.hostname, timeout=timeout_s
        )
    else:
        conn = _PinnedHTTPConnection(str(ip), resolved.port, timeout=timeout_s)
    try:
        conn.putrequest("POST", resolved.path, skip_host=True)
        conn.putheader("Host", resolved.host_header)
        conn.putheader("Content-Length", str(len(body)))
        for name, value in headers.items():
            conn.putheader(name, value)
        conn.endheaders(body)
        response = conn.getresponse()
        raw_snippet = response.read(MAX_RESPONSE_BYTES)
        snippet = raw_snippet.decode("utf-8", errors="replace").strip()
        return response.status, snippet
    finally:
        conn.close()


def _http_transport(
    resolved: ResolvedUrl, headers: dict[str, str], body: bytes, timeout_s: float
) -> tuple[int, str]:
    deadline = time.monotonic() + timeout_s
    last_error: OSError | None = None
    for ip in resolved.addresses:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Webhook delivery timed out")
        try:
            return _send_to_ip(resolved, ip, headers, body, remaining)
        except OSError as error:
            last_error = error
            continue
    assert last_error is not None
    raise last_error


# Module-level seams for tests (monkeypatchable without bypassing SSRF validation or HMAC signing).
RESOLVER: Resolver = default_resolve
TRANSPORT: Transport = _http_transport


def deliver_http(
    url: str,
    *,
    secret: str,
    event: str,
    delivery_id: str,
    payload: dict[str, Any],
    timeout_s: float = DEFAULT_TIMEOUT_S,
    now: datetime | None = None,
    resolver: Resolver | None = None,
    transport: Transport | None = None,
) -> DeliveryResult:
    """Re-validate SSRF rules, sign the JSON body, and POST once without following redirects."""
    started = time.monotonic()

    def elapsed_ms() -> int:
        return max(0, int((time.monotonic() - started) * 1000))

    try:
        resolved = validate_url(url, resolver=resolver)
    except WebhookUrlError as error:
        return DeliveryResult(
            success=False,
            status_code=None,
            error=f"{error.code}: {error.message}"[:MAX_ERROR_LENGTH],
            duration_ms=elapsed_ms(),
            retryable=False,
        )

    body = canonical_body(payload)
    timestamp = str(int((now or utcnow()).timestamp()))
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": USER_AGENT,
        "X-Banyan-Event": event,
        "X-Banyan-Delivery": delivery_id,
        "X-Banyan-Timestamp": timestamp,
        "X-Banyan-Signature": sign_payload(secret, timestamp, body),
    }

    send_fn = transport or TRANSPORT
    try:
        status_code, snippet = send_fn(resolved, headers, body, timeout_s)
    except TimeoutError:
        return DeliveryResult(
            success=False,
            status_code=None,
            error=f"Request timed out after {timeout_s:g}s",
            duration_ms=elapsed_ms(),
            retryable=True,
        )
    except (OSError, http.client.HTTPException) as error:
        return DeliveryResult(
            success=False,
            status_code=None,
            error=f"{type(error).__name__}: {error}"[:MAX_ERROR_LENGTH],
            duration_ms=elapsed_ms(),
            retryable=True,
        )

    duration = elapsed_ms()
    if 200 <= status_code < 300:
        return DeliveryResult(
            success=True, status_code=status_code, error=None, duration_ms=duration, retryable=False
        )
    if 300 <= status_code < 400:
        return DeliveryResult(
            success=False,
            status_code=status_code,
            error=f"Redirects are not followed for webhook deliveries (HTTP {status_code})",
            duration_ms=duration,
            retryable=False,
        )
    detail = f": {snippet}" if snippet else ""
    return DeliveryResult(
        success=False,
        status_code=status_code,
        error=f"HTTP {status_code}{detail}"[:MAX_ERROR_LENGTH],
        duration_ms=duration,
        retryable=True,
    )
