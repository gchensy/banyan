"""X Official API v2 channel adapter (docs/05 §5.4, docs/04 §4–§5, docs/06 §2).

Implements ``Publisher`` and ``Collector`` for platform ``x`` using async ``httpx``:

- Supports OAuth 2.0 User Access Token (Bearer) and OAuth 1.0a User Context (pure-Python RFC 5849
  HMAC-SHA1 signing, zero extra dependencies).
- ``fill()`` validates payload, weighted tweet lengths, and local media paths without mutating X.
- ``submit()`` uploads images/video (chunked INIT / APPEND / FINALIZE / STATUS for video), posts via
  ``POST /2/tweets`` with thread chaining (``reply.in_reply_to_tweet_id``), stops with partial post
  details if a reply fails mid-thread, and maps uncertain timeouts / 5xx / transport errors to
  ``state="unknown"`` so callers never auto-retry.
- ``reconcile()`` inspects recent tweets (``GET /2/users/{id}/tweets``) with HTML-entity / ``t.co``
  URL normalization and a tight publish time window to confirm ``unknown`` targets without false
  positives.
- ``collect_account()`` and ``collect_post()`` preserve unavailable metrics as ``None`` (never 0)
  and keep the raw upstream JSON payload.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import html
import mimetypes
import os
import secrets
import time
import unicodedata
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qsl, quote, urlsplit

import httpx

from ..clock import utcnow
from ..platforms.registry import get_platform
from ..platforms.rules import x_weighted_length
from .base import (
    AccountCollectRequest,
    AccountSnapshotData,
    ChannelHealth,
    DiscoveredAccount,
    FillResult,
    PostCollectRequest,
    PostMetricData,
    ReconcileResult,
    SubmitResult,
    TargetSnapshot,
    optional_int,
)

DEFAULT_API_BASE_URL = "https://api.x.com"
DEFAULT_MEDIA_UPLOAD_PATH = "/2/media/upload"
DEFAULT_TIMEOUT_S = 120.0
DEFAULT_MEDIA_CHUNK_SIZE = 4 * 1024 * 1024  # 4 MiB per APPEND chunk
DEFAULT_RECONCILE_WINDOW_S = 1800.0  # 30 minutes after submit started
DEFAULT_RECONCILE_SKEW_S = 5.0  # clock-skew allowance before started_at
X_MAX_WEIGHTED_CHARS = 280
X_MAX_IMAGES = 4
_VIDEO_MIMES = frozenset({"video/mp4", "video/quicktime"})
_IMAGE_MIMES = frozenset({"image/jpeg", "image/jpg", "image/png", "image/webp", "image/gif"})


class XApiError(Exception):
    """Structured error raised by X API collector / internal operations."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "X_API_ERROR",
        status_code: int | None = None,
        retryable: bool = False,
        retry_after_s: float | None = None,
        raw: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.retryable = retryable
        self.retry_after_s = retry_after_s
        self.raw = raw or {}


class XValidationError(ValueError):
    """Local pre-submit validation failure in ``fill()``."""


# --- OAuth 1.0a (RFC 5849) & credentials ---------------------------------------------------------


def oauth_percent_encode(value: str) -> str:
    """Percent-encode a string strictly per RFC 5849 §3.6 (RFC 3986 unreserved set only)."""
    return quote(value, safe="-._~")


def _oauth_base_uri(url: str) -> str:
    """RFC 5849 §3.4.1.2 base string URI: lowercase scheme/host, drop default port, query, fragment."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    hostname = (parts.hostname or "").lower()
    if ":" in hostname and not hostname.startswith("["):
        hostname = f"[{hostname}]"
    port = parts.port
    default_port = 443 if scheme == "https" else (80 if scheme == "http" else None)
    netloc = hostname if port is None or port == default_port else f"{hostname}:{port}"
    path = parts.path or "/"
    return f"{scheme}://{netloc}{path}"


def build_oauth1_header(
    method: str,
    url: str,
    *,
    api_key: str,
    api_secret: str,
    access_token: str,
    access_token_secret: str,
    query_params: Sequence[tuple[str, str]] | Mapping[str, str] | None = None,
    form_params: Sequence[tuple[str, str]] | Mapping[str, str] | None = None,
    nonce: str | None = None,
    timestamp: int | str | None = None,
) -> str:
    """Build an RFC 5849 ``Authorization: OAuth ...`` header signed with HMAC-SHA1.

    ``form_params`` MUST only be supplied for ``application/x-www-form-urlencoded`` bodies; JSON and
    ``multipart/form-data`` bodies are excluded from the signature base string per RFC 5849 §3.4.1.3.
    """
    oauth_nonce = nonce if nonce is not None else secrets.token_hex(16)
    oauth_timestamp = str(int(time.time()) if timestamp is None else timestamp)

    oauth_params: dict[str, str] = {
        "oauth_consumer_key": api_key,
        "oauth_nonce": oauth_nonce,
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp": oauth_timestamp,
        "oauth_version": "1.0",
    }
    if access_token:
        oauth_params["oauth_token"] = access_token

    all_params: list[tuple[str, str]] = list(oauth_params.items())
    parts = urlsplit(url)
    if parts.query:
        all_params.extend(parse_qsl(parts.query, keep_blank_values=True))
    if query_params is not None:
        items = query_params.items() if isinstance(query_params, Mapping) else query_params
        all_params.extend((str(k), str(v)) for k, v in items)
    if form_params is not None:
        items = form_params.items() if isinstance(form_params, Mapping) else form_params
        all_params.extend((str(k), str(v)) for k, v in items)

    # RFC 5849 §3.4.1.3.2: percent-encode first, then sort lexicographically by encoded key, value.
    encoded = sorted((oauth_percent_encode(k), oauth_percent_encode(v)) for k, v in all_params)
    param_string = "&".join(f"{k}={v}" for k, v in encoded)

    base_uri = _oauth_base_uri(url)
    base_string = f"{method.upper()}&{oauth_percent_encode(base_uri)}&{oauth_percent_encode(param_string)}"
    signing_key = f"{oauth_percent_encode(api_secret)}&{oauth_percent_encode(access_token_secret)}"
    digest = hmac.new(signing_key.encode("ascii"), base_string.encode("ascii"), hashlib.sha1).digest()
    signature = base64.b64encode(digest).decode("ascii")

    header_params = {**oauth_params, "oauth_signature": signature}
    rendered = ", ".join(
        f'{oauth_percent_encode(k)}="{oauth_percent_encode(v)}"' for k, v in sorted(header_params.items())
    )
    return f"OAuth {rendered}"


@dataclass(frozen=True)
class XCredentials:
    """Decrypted X API credentials (OAuth 2.0 User Access Token or OAuth 1.0a User Context).

    Secret fields are excluded from ``repr()`` so they never leak into logs or tracebacks.
    """

    bearer_token: str | None = None
    api_key: str | None = None
    api_secret: str | None = None
    access_token: str | None = None
    access_token_secret: str | None = None
    username: str | None = None
    user_id: str | None = None

    def __repr__(self) -> str:
        return (
            f"XCredentials(auth_mode={self.auth_mode!r}, "
            f"username={self.username!r}, user_id={self.user_id!r})"
        )

    @property
    def auth_mode(self) -> Literal["oauth1a", "oauth2", "none"]:
        if self.api_key and self.api_secret and self.access_token and self.access_token_secret:
            return "oauth1a"
        if self.bearer_token or self.access_token:
            return "oauth2"
        return "none"

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any] | None) -> XCredentials:
        if not data:
            return cls()

        def _str(key: str, *aliases: str) -> str | None:
            for candidate in (key, *aliases):
                val = data.get(candidate)
                if isinstance(val, str) and val.strip():
                    return val.strip()
            return None

        return cls(
            bearer_token=_str("bearer_token", "oauth2_access_token"),
            api_key=_str("api_key", "consumer_key"),
            api_secret=_str("api_secret", "consumer_secret"),
            access_token=_str("access_token", "oauth_token"),
            access_token_secret=_str("access_token_secret", "oauth_token_secret"),
            username=_str("username", "handle"),
            user_id=_str("user_id", "remote_account_id"),
        )


# --- helpers -------------------------------------------------------------------------------------


def _aware_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _parse_x_datetime(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return _aware_utc(parsed)


def _retry_after_seconds(headers: httpx.Headers, now_ts: float | None = None) -> float | None:
    retry_after = headers.get("retry-after")
    if retry_after:
        try:
            seconds = float(retry_after.strip())
            if seconds >= 0:
                return seconds
        except ValueError:
            pass
    reset = headers.get("x-rate-limit-reset")
    if reset:
        try:
            reset_ts = float(reset.strip())
            now = time.time() if now_ts is None else now_ts
            return max(0.0, reset_ts - now)
        except ValueError:
            pass
    return None


def _safe_json(response: httpx.Response) -> dict[str, Any]:
    if not response.content:
        return {}
    try:
        parsed = response.json()
    except ValueError:
        return {"raw_text": response.text[:1000]}
    return parsed if isinstance(parsed, dict) else {"data": parsed}


def _extract_x_error(status_code: int, body: dict[str, Any]) -> str:
    detail = body.get("detail")
    title = body.get("title")
    if isinstance(detail, str) and detail.strip():
        return f"X API HTTP {status_code}: {detail.strip()}"
    errors = body.get("errors")
    if isinstance(errors, list) and errors:
        first = errors[0]
        if isinstance(first, dict):
            msg = first.get("message") or first.get("detail")
            if isinstance(msg, str) and msg.strip():
                return f"X API HTTP {status_code}: {msg.strip()}"
    if isinstance(title, str) and title.strip():
        return f"X API HTTP {status_code}: {title.strip()}"
    raw_text = body.get("raw_text")
    if isinstance(raw_text, str) and raw_text.strip():
        return f"X API HTTP {status_code}: {raw_text.strip()[:200]}"
    return f"X API HTTP {status_code}"


def _extract_media_id(body: dict[str, Any]) -> str | None:
    data = body.get("data")
    if isinstance(data, dict):
        mid = data.get("id") or data.get("media_id_string") or data.get("media_id")
        if mid is not None and str(mid).strip():
            return str(mid).strip()
    for key in ("media_id_string", "media_id", "id"):
        val = body.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    return None


def _extract_processing_info(body: dict[str, Any]) -> dict[str, Any] | None:
    data = body.get("data")
    if isinstance(data, dict):
        nested = data.get("processing_info")
        if isinstance(nested, dict):
            return nested
    top = body.get("processing_info")
    if isinstance(top, dict):
        return top
    return None


def _clean_handle(handle: str | None) -> str | None:
    if not handle:
        return None
    cleaned = handle.strip().lstrip("@")
    return cleaned or None


def _tweet_url(username: str | None, tweet_id: str) -> str:
    cleaned = _clean_handle(username)
    if cleaned:
        return f"https://x.com/{cleaned}/status/{tweet_id}"
    return f"https://x.com/i/web/status/{tweet_id}"


def _extract_thread_texts(payload: Mapping[str, Any]) -> list[str]:
    """Return ``[main_body, *thread_replies]`` supporting both top-level ``thread`` and ``extra.thread``."""
    body = str(payload.get("body") or "")
    raw_thread = payload.get("thread")
    if not raw_thread:
        extra = payload.get("extra")
        if isinstance(extra, Mapping):
            raw_thread = extra.get("thread")
    replies: list[str] = []
    if isinstance(raw_thread, list | tuple):
        replies = [str(item) for item in raw_thread]
    return [body, *replies]


def _normalize_x_text(text: str, *, entities: Mapping[str, Any] | None = None) -> str:
    """Normalize tweet text for reconciliation: expand ``t.co`` links, drop media suffixes, unescape HTML."""
    normalized = text
    if isinstance(entities, Mapping):
        urls = entities.get("urls")
        if isinstance(urls, list):
            for entry in urls:
                if not isinstance(entry, Mapping):
                    continue
                short_url = entry.get("url")
                expanded = entry.get("expanded_url")
                if not isinstance(short_url, str) or not short_url:
                    continue
                is_media_link = bool(entry.get("media_key")) or (
                    isinstance(expanded, str)
                    and (
                        "/photo/" in expanded
                        or "/video/" in expanded
                        or expanded.startswith(("https://pic.x.com/", "https://pic.twitter.com/"))
                    )
                )
                if is_media_link:
                    normalized = normalized.replace(short_url, "")
                elif isinstance(expanded, str) and expanded:
                    normalized = normalized.replace(short_url, expanded)
    normalized = html.unescape(normalized)
    normalized = unicodedata.normalize("NFC", normalized)
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in normalized.split("\n")]
    return "\n".join(lines).strip()


def _is_reply_or_retweet(tweet: Mapping[str, Any]) -> bool:
    if tweet.get("in_reply_to_user_id"):
        return True
    refs = tweet.get("referenced_tweets")
    if isinstance(refs, list):
        for ref in refs:
            if isinstance(ref, Mapping) and ref.get("type") in ("replied_to", "retweeted"):
                return True
    return False


def _replied_to_id(tweet: Mapping[str, Any]) -> str | None:
    refs = tweet.get("referenced_tweets")
    if isinstance(refs, list):
        for ref in refs:
            if isinstance(ref, Mapping) and ref.get("type") == "replied_to":
                ref_id = ref.get("id")
                if ref_id is not None and str(ref_id).strip():
                    return str(ref_id).strip()
    return None


@dataclass(frozen=True)
class _ResolvedMedia:
    path: Path
    kind: Literal["image", "video"]
    mime: str


def _resolve_media_items(target: TargetSnapshot) -> list[_ResolvedMedia]:
    """Validate and resolve attached local media files for an X post."""
    raw_media = target.payload.get("media")
    if not raw_media:
        return []
    if not isinstance(raw_media, list):
        raise XValidationError("payload.media must be a list")

    base_dir = Path(target.data_dir).resolve() if target.data_dir else None
    resolved: list[_ResolvedMedia] = []
    for index, item in enumerate(raw_media):
        if not isinstance(item, Mapping):
            raise XValidationError(f"payload.media[{index}] must be an object")
        if item.get("role") == "cover":
            continue

        material_id = str(item.get("material_id") or "")
        raw_path = (
            target.media_paths.get(material_id)
            or (item.get("path") if isinstance(item.get("path"), str) else None)
            or (item.get("file_path") if isinstance(item.get("file_path"), str) else None)
        )
        if not raw_path or not raw_path.strip():
            raise XValidationError(f"Missing local file path for media[{index}]")

        candidate = Path(raw_path.strip())
        if base_dir is not None and not candidate.is_absolute():
            candidate = (base_dir / candidate).resolve()
            if not candidate.is_relative_to(base_dir):
                raise XValidationError(f"Media path escapes data directory for media[{index}]")
        else:
            candidate = candidate.resolve()
            if base_dir is not None and not candidate.is_relative_to(base_dir):
                raise XValidationError(f"Media path escapes data directory for media[{index}]")

        if not candidate.is_file() or not os.access(candidate, os.R_OK):
            raise XValidationError(f"Media file is missing or unreadable: {candidate.name}")

        raw_mime = item.get("mime")
        mime = (
            raw_mime.strip().lower()
            if isinstance(raw_mime, str) and raw_mime.strip()
            else (mimetypes.guess_type(candidate.name)[0] or "").lower()
        )
        raw_kind = str(item.get("kind") or "").lower()
        if raw_kind == "video" or mime in _VIDEO_MIMES:
            kind: Literal["image", "video"] = "video"
            mime = mime or "video/mp4"
        elif raw_kind == "image" or mime in _IMAGE_MIMES or mime.startswith("image/"):
            kind = "image"
            mime = mime or "image/jpeg"
        else:
            raise XValidationError(f"Unsupported media type for X at media[{index}]: {mime or raw_kind}")
        resolved.append(_ResolvedMedia(path=candidate, kind=kind, mime=mime))

    videos = [m for m in resolved if m.kind == "video"]
    images = [m for m in resolved if m.kind == "image"]
    if videos and images:
        raise XValidationError("X does not allow mixing images and video in the same post")
    if len(videos) > 1:
        raise XValidationError("X accepts at most 1 video per post")
    if len(images) > X_MAX_IMAGES:
        raise XValidationError(f"X accepts at most {X_MAX_IMAGES} images per post")
    if any(m.mime == "image/gif" for m in images) and len(images) > 1:
        raise XValidationError("X accepts at most 1 GIF per post")
    return resolved


# --- X Official API v2 Channel Adapter -----------------------------------------------------------


class XApiChannel:
    """Official X API v2 adapter implementing ``Publisher`` and ``Collector`` (docs/05 §5.4)."""

    kind = "api"
    platform = "x"

    def __init__(
        self,
        credentials: XCredentials | Mapping[str, Any] | None = None,
        *,
        api_base_url: str = DEFAULT_API_BASE_URL,
        upload_base_url: str | None = None,
        media_upload_path: str = DEFAULT_MEDIA_UPLOAD_PATH,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        media_chunk_size: int = DEFAULT_MEDIA_CHUNK_SIZE,
        media_poll_interval_cap_s: float = 5.0,
        media_max_status_polls: int = 30,
        reconcile_window_s: float = DEFAULT_RECONCILE_WINDOW_S,
        client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.credentials = (
            credentials if isinstance(credentials, XCredentials) else XCredentials.from_mapping(credentials)
        )
        self.api_base_url = api_base_url.rstrip("/")
        self.upload_base_url = (upload_base_url or api_base_url).rstrip("/")
        self.media_upload_path = "/" + media_upload_path.lstrip("/")
        self.timeout_s = timeout_s
        self.media_chunk_size = max(1, media_chunk_size)
        self.media_poll_interval_cap_s = max(0.0, media_poll_interval_cap_s)
        self.media_max_status_polls = max(1, media_max_status_polls)
        self.reconcile_window_s = max(1.0, reconcile_window_s)
        self._external_client = client
        self._transport = transport
        self._owned_client: httpx.AsyncClient | None = None
        self._sleep = sleep_fn
        self._cached_username: str | None = _clean_handle(self.credentials.username)
        self._cached_user_id: str | None = self.credentials.user_id

    async def __aenter__(self) -> XApiChannel:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owned_client is not None:
            await self._owned_client.aclose()
            self._owned_client = None

    def _client(self) -> httpx.AsyncClient:
        if self._external_client is not None:
            return self._external_client
        if self._owned_client is None:
            self._owned_client = httpx.AsyncClient(
                transport=self._transport,
                timeout=httpx.Timeout(self.timeout_s),
                follow_redirects=False,
            )
        return self._owned_client

    def _effective_credentials(self, override: Mapping[str, Any] | None = None) -> XCredentials:
        if override:
            parsed = XCredentials.from_mapping(override)
            if parsed.auth_mode != "none":
                return parsed
        return self.credentials

    def _auth_header(
        self,
        creds: XCredentials,
        method: str,
        url: str,
        *,
        query_params: Mapping[str, str] | None = None,
        form_params: Mapping[str, str] | None = None,
    ) -> str:
        if creds.auth_mode == "oauth1a":
            assert creds.api_key and creds.api_secret and creds.access_token and creds.access_token_secret
            return build_oauth1_header(
                method,
                url,
                api_key=creds.api_key,
                api_secret=creds.api_secret,
                access_token=creds.access_token,
                access_token_secret=creds.access_token_secret,
                query_params=query_params,
                form_params=form_params,
            )
        if creds.auth_mode == "oauth2":
            token = creds.bearer_token or creds.access_token
            assert token is not None
            return f"Bearer {token}"
        raise XApiError("Missing X API credentials", code="CREDENTIALS_MISSING", retryable=False)

    async def _request(
        self,
        method: str,
        url: str,
        *,
        creds: XCredentials,
        params: Mapping[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
        form_data: Mapping[str, str] | None = None,
        files: Mapping[str, tuple[str, bytes, str]] | None = None,
    ) -> httpx.Response:
        # RFC 5849 §3.4.1.3: only include form body params when sending urlencoded form data (no files).
        signed_form = form_data if (form_data is not None and files is None) else None
        auth = self._auth_header(
            creds,
            method,
            url,
            query_params=params,
            form_params=signed_form,
        )
        headers = {
            "Authorization": auth,
            "Accept": "application/json",
        }
        client = self._client()
        return await client.request(
            method,
            url,
            params=params,
            json=json_body,
            data=form_data,
            files=files,
            headers=headers,
            timeout=self.timeout_s,
            follow_redirects=False,
        )

    # --- Publisher: health / fill / submit / reconcile / cancel ----------------------------------

    async def health(self, *, credentials: Mapping[str, Any] | None = None) -> ChannelHealth:
        """Check token validity via ``GET /2/users/me`` (docs/04 §4)."""
        creds = self._effective_credentials(credentials)
        if creds.auth_mode == "none":
            return ChannelHealth(status="down", account_status="expired", error="Missing X API credentials")

        url = f"{self.api_base_url}/2/users/me"
        params = {"user.fields": "public_metrics,profile_image_url,username,name"}
        try:
            response = await self._request("GET", url, creds=creds, params=params)
        except httpx.TimeoutException as error:
            return ChannelHealth(
                status="down", account_status="unknown", error=f"X API health check timed out: {error}"
            )
        except httpx.HTTPError as error:
            return ChannelHealth(
                status="down", account_status="unknown", error=f"X API network error: {error}"
            )

        body = _safe_json(response)
        if response.status_code == 200:
            data = body.get("data")
            if not isinstance(data, dict) or not data.get("id"):
                return ChannelHealth(
                    status="degraded",
                    account_status="unknown",
                    error="X API /2/users/me returned an unexpected payload",
                    raw=body,
                )
            user_id = str(data["id"])
            username = _clean_handle(data.get("username") if isinstance(data.get("username"), str) else None)
            name = data.get("name") if isinstance(data.get("name"), str) else None
            avatar = data.get("profile_image_url") if isinstance(data.get("profile_image_url"), str) else None
            self._cached_user_id = user_id
            if username:
                self._cached_username = username
            account = DiscoveredAccount(
                platform="x",
                remote_account_id=user_id,
                handle=username,
                display_name=name or username,
                avatar_url=avatar,
                profile_url=f"https://x.com/{username}" if username else None,
                status="active",
                capabilities=("publish:dynamic", "publish:video", "metrics:account", "metrics:post"),
                raw=body,
            )
            return ChannelHealth(status="ok", account_status="active", account=account, raw=body)

        if response.status_code in (401, 403):
            return ChannelHealth(
                status="down",
                account_status="expired",
                error=_extract_x_error(response.status_code, body),
                raw=body,
            )

        if response.status_code == 429:
            retry_after = _retry_after_seconds(response.headers)
            return ChannelHealth(
                status="degraded",
                account_status="unknown",
                rate_limited=True,
                retry_after_s=retry_after,
                error=_extract_x_error(response.status_code, body),
                raw=body,
            )

        return ChannelHealth(
            status="down",
            account_status="unknown",
            error=_extract_x_error(response.status_code, body),
            raw=body,
        )

    def _validate_target(self, target: TargetSnapshot) -> tuple[list[str], list[_ResolvedMedia]]:
        if target.platform != "x":
            raise XValidationError(f"XApiChannel only supports platform 'x', got {target.platform!r}")
        capability = get_platform("x")
        if capability is None or capability.rules(target.content_type) is None:
            raise XValidationError(f"X does not support content_type {target.content_type!r}")

        tweets = _extract_thread_texts(target.payload)
        media_items = _resolve_media_items(target)

        if target.content_type == "video" and not any(m.kind == "video" for m in media_items):
            raise XValidationError("X video posts require 1 video media file")

        if not tweets[0].strip() and not media_items:
            raise XValidationError("Tweet text cannot be empty when no media is attached")

        for idx, text in enumerate(tweets):
            if idx > 0 and not text.strip():
                raise XValidationError(f"Thread reply {idx} cannot be empty")
            weighted = x_weighted_length(text)
            if weighted > X_MAX_WEIGHTED_CHARS:
                label = "Main tweet" if idx == 0 else f"Thread reply {idx}"
                raise XValidationError(
                    f"{label} exceeds X limit ({weighted}/{X_MAX_WEIGHTED_CHARS} weighted chars)"
                )
        return tweets, media_items

    async def fill(self, target: TargetSnapshot) -> FillResult:
        """Validate payload and local media paths without mutating X (docs/05 §5.4)."""
        tweets, media_items = self._validate_target(target)
        summary = {
            "platform": "x",
            "content_type": target.content_type,
            "tweet_count": len(tweets),
            "weighted_lengths": [x_weighted_length(t) for t in tweets],
            "media_count": len(media_items),
            "media_kinds": [m.kind for m in media_items],
        }
        return FillResult(state="ready", handle=f"x:{target.target_id}", summary=summary)

    async def _upload_image(self, creds: XCredentials, item: _ResolvedMedia) -> str:
        url = f"{self.upload_base_url}{self.media_upload_path}"
        category = "tweet_gif" if item.mime == "image/gif" else "tweet_image"
        data = await asyncio.to_thread(item.path.read_bytes)
        if not data:
            raise XApiError(f"Media file is empty: {item.path.name}", code="MEDIA_UPLOAD_FAILED")

        try:
            response = await self._request(
                "POST",
                url,
                creds=creds,
                form_data={"media_category": category, "media_type": item.mime},
                files={"media": (item.path.name, data, item.mime)},
            )
        except httpx.TimeoutException as error:
            raise XApiError(
                f"X media upload timed out: {error}", code="MEDIA_UPLOAD_TIMEOUT", retryable=True
            ) from error
        except httpx.HTTPError as error:
            raise XApiError(
                f"X media upload network error: {error}", code="MEDIA_UPLOAD_FAILED", retryable=True
            ) from error

        body = _safe_json(response)
        if not 200 <= response.status_code < 300:
            code = "AUTH_EXPIRED" if response.status_code in (401, 403) else "MEDIA_UPLOAD_FAILED"
            if response.status_code == 429:
                code = "RATE_LIMITED"
            raise XApiError(
                _extract_x_error(response.status_code, body),
                code=code,
                status_code=response.status_code,
                retryable=response.status_code in (429, 500, 502, 503, 504),
                retry_after_s=_retry_after_seconds(response.headers),
                raw=body,
            )
        media_id = _extract_media_id(body)
        if not media_id:
            raise XApiError(
                "X media upload succeeded without returning a media_id",
                code="MEDIA_UPLOAD_FAILED",
                raw=body,
            )
        return media_id

    async def _upload_video(self, creds: XCredentials, item: _ResolvedMedia) -> str:
        """Chunked INIT / APPEND / FINALIZE (+ STATUS poll) upload for X video."""
        url = f"{self.upload_base_url}{self.media_upload_path}"
        total_bytes = await asyncio.to_thread(lambda: item.path.stat().st_size)
        if total_bytes <= 0:
            raise XApiError(f"Video file is empty: {item.path.name}", code="MEDIA_UPLOAD_FAILED")

        # 1. INIT
        try:
            init_resp = await self._request(
                "POST",
                url,
                creds=creds,
                form_data={
                    "command": "INIT",
                    "total_bytes": str(total_bytes),
                    "media_type": item.mime,
                    "media_category": "tweet_video",
                },
            )
        except httpx.TimeoutException as error:
            raise XApiError(
                f"X video INIT timed out: {error}", code="MEDIA_UPLOAD_TIMEOUT", retryable=True
            ) from error
        except httpx.HTTPError as error:
            raise XApiError(
                f"X video INIT network error: {error}", code="MEDIA_UPLOAD_FAILED", retryable=True
            ) from error

        init_body = _safe_json(init_resp)
        if not 200 <= init_resp.status_code < 300:
            code = "AUTH_EXPIRED" if init_resp.status_code in (401, 403) else "MEDIA_UPLOAD_FAILED"
            raise XApiError(
                _extract_x_error(init_resp.status_code, init_body),
                code=code,
                status_code=init_resp.status_code,
                retryable=init_resp.status_code >= 500 or init_resp.status_code == 429,
                raw=init_body,
            )
        media_id = _extract_media_id(init_body)
        if not media_id:
            raise XApiError(
                "X video INIT did not return a media_id", code="MEDIA_UPLOAD_FAILED", raw=init_body
            )

        # 2. APPEND (chunked — stream one chunk at a time to stay within memory budget)
        def _read_chunk(file_path: Path, start: int, length: int) -> bytes:
            with file_path.open("rb") as fh:
                fh.seek(start)
                return fh.read(length)

        segment_index = 0
        for offset in range(0, total_bytes, self.media_chunk_size):
            chunk = await asyncio.to_thread(_read_chunk, item.path, offset, self.media_chunk_size)
            try:
                append_resp = await self._request(
                    "POST",
                    url,
                    creds=creds,
                    form_data={
                        "command": "APPEND",
                        "media_id": media_id,
                        "segment_index": str(segment_index),
                    },
                    files={"media": (item.path.name, chunk, item.mime)},
                )
            except httpx.TimeoutException as error:
                raise XApiError(
                    f"X video APPEND segment {segment_index} timed out: {error}",
                    code="MEDIA_UPLOAD_TIMEOUT",
                    retryable=True,
                ) from error
            except httpx.HTTPError as error:
                raise XApiError(
                    f"X video APPEND segment {segment_index} failed: {error}",
                    code="MEDIA_UPLOAD_FAILED",
                    retryable=True,
                ) from error

            if not 200 <= append_resp.status_code < 300:
                append_body = _safe_json(append_resp)
                raise XApiError(
                    _extract_x_error(append_resp.status_code, append_body),
                    code="MEDIA_UPLOAD_FAILED",
                    status_code=append_resp.status_code,
                    raw=append_body,
                )
            segment_index += 1

        # 3. FINALIZE
        try:
            finalize_resp = await self._request(
                "POST",
                url,
                creds=creds,
                form_data={"command": "FINALIZE", "media_id": media_id},
            )
        except httpx.TimeoutException as error:
            raise XApiError(
                f"X video FINALIZE timed out: {error}", code="MEDIA_UPLOAD_TIMEOUT", retryable=True
            ) from error
        except httpx.HTTPError as error:
            raise XApiError(
                f"X video FINALIZE network error: {error}", code="MEDIA_UPLOAD_FAILED", retryable=True
            ) from error

        finalize_body = _safe_json(finalize_resp)
        if not 200 <= finalize_resp.status_code < 300:
            raise XApiError(
                _extract_x_error(finalize_resp.status_code, finalize_body),
                code="MEDIA_UPLOAD_FAILED",
                status_code=finalize_resp.status_code,
                raw=finalize_body,
            )

        # 4. STATUS polling if X processes the video asynchronously
        processing_info = _extract_processing_info(finalize_body)
        polls = 0
        while isinstance(processing_info, dict):
            state = processing_info.get("state")
            if state == "succeeded":
                break
            if state == "failed":
                err = processing_info.get("error")
                detail = err.get("message") if isinstance(err, dict) else str(err or "processing failed")
                raise XApiError(
                    f"X video processing failed: {detail}",
                    code="MEDIA_UPLOAD_FAILED",
                    raw=processing_info,
                )
            if state not in ("pending", "in_progress"):
                break
            polls += 1
            if polls > self.media_max_status_polls:
                raise XApiError(
                    "X video processing did not finish within poll limit",
                    code="MEDIA_UPLOAD_TIMEOUT",
                    retryable=True,
                    raw=processing_info,
                )
            wait_s = processing_info.get("check_after_secs", 1)
            delay = min(
                float(wait_s) if isinstance(wait_s, int | float) and wait_s >= 0 else 1.0,
                self.media_poll_interval_cap_s,
            )
            if delay > 0:
                await self._sleep(delay)
            try:
                status_resp = await self._request(
                    "GET",
                    url,
                    creds=creds,
                    params={"command": "STATUS", "media_id": media_id},
                )
            except httpx.HTTPError as error:
                raise XApiError(
                    f"X video STATUS poll failed: {error}", code="MEDIA_UPLOAD_FAILED", retryable=True
                ) from error
            status_body = _safe_json(status_resp)
            if not 200 <= status_resp.status_code < 300:
                raise XApiError(
                    _extract_x_error(status_resp.status_code, status_body),
                    code="MEDIA_UPLOAD_FAILED",
                    status_code=status_resp.status_code,
                    raw=status_body,
                )
            processing_info = _extract_processing_info(status_body)

        return media_id

    async def _post_single_tweet(
        self,
        creds: XCredentials,
        *,
        text: str,
        media_ids: Sequence[str] = (),
        reply_to_id: str | None = None,
    ) -> tuple[Literal["ok", "failed", "unknown"], str | None, str | None, str | None, dict[str, Any]]:
        """Post one tweet.

        Returns ``(outcome, tweet_id, error_code, error_message, raw_body)``.
        Definite 4xx responses return ``"failed"``; timeouts, transport errors, 5xx responses, and
        unparseable 2xx responses return ``"unknown"`` so callers never auto-retry.
        """
        payload: dict[str, Any] = {"text": text}
        if media_ids:
            payload["media"] = {"media_ids": list(media_ids)}
        if reply_to_id:
            payload["reply"] = {"in_reply_to_tweet_id": reply_to_id}

        url = f"{self.api_base_url}/2/tweets"
        try:
            response = await self._request("POST", url, creds=creds, json_body=payload)
        except httpx.TimeoutException as error:
            return ("unknown", None, "OUTCOME_UNKNOWN", f"X API timed out while posting: {error}", {})
        except httpx.HTTPError as error:
            return (
                "unknown",
                None,
                "OUTCOME_UNKNOWN",
                f"X API connection dropped while posting: {error}",
                {},
            )

        body = _safe_json(response)
        if 200 <= response.status_code < 300:
            data = body.get("data")
            tweet_id = str(data["id"]).strip() if isinstance(data, dict) and data.get("id") else None
            if not tweet_id:
                return (
                    "unknown",
                    None,
                    "OUTCOME_UNKNOWN",
                    "X API accepted POST /2/tweets but omitted data.id; check X before retrying",
                    body,
                )
            return ("ok", tweet_id, None, None, body)

        if 400 <= response.status_code < 500:
            error_code = "CHANNEL_REFUSED"
            if response.status_code in (401, 403):
                error_code = "AUTH_EXPIRED"
            elif response.status_code == 429:
                error_code = "RATE_LIMITED"
            return ("failed", None, error_code, _extract_x_error(response.status_code, body), body)

        # 5xx or unexpected status (e.g., 3xx): uncertain whether X created the tweet.
        return (
            "unknown",
            None,
            "OUTCOME_UNKNOWN",
            _extract_x_error(response.status_code, body),
            body,
        )

    async def submit(self, target: TargetSnapshot, handle: str | None) -> SubmitResult:
        """Upload media and publish tweet (or chained thread) via ``POST /2/tweets``."""
        creds = self._effective_credentials(target.credentials)
        if creds.auth_mode == "none":
            return SubmitResult(
                state="failed",
                error="Missing X API credentials",
                error_code="CREDENTIALS_MISSING",
            )

        try:
            tweets, media_items = self._validate_target(target)
        except XValidationError as error:
            return SubmitResult(state="failed", error=str(error), error_code="VALIDATION_FAILED")

        # Upload media before creating any tweet — an upload failure leaves nothing published on X.
        media_ids: list[str] = []
        try:
            for item in media_items:
                if item.kind == "video":
                    media_ids.append(await self._upload_video(creds, item))
                else:
                    media_ids.append(await self._upload_image(creds, item))
        except XApiError as error:
            return SubmitResult(
                state="failed",
                error=error.message,
                error_code=error.code,
                raw=error.raw,
            )

        username = (
            _clean_handle(target.account_handle) or _clean_handle(creds.username) or self._cached_username
        )
        posted_ids: list[str] = []
        posted_urls: list[str] = []
        posted_raws: list[dict[str, Any]] = []
        root_published_at: datetime | None = None

        for idx, text in enumerate(tweets):
            outcome, tweet_id, error_code, error_msg, raw_body = await self._post_single_tweet(
                creds,
                text=text,
                media_ids=media_ids if idx == 0 else (),
                reply_to_id=posted_ids[-1] if posted_ids else None,
            )
            if outcome == "ok" and tweet_id is not None:
                if root_published_at is None:
                    root_published_at = utcnow()
                posted_ids.append(tweet_id)
                posted_urls.append(_tweet_url(username, tweet_id))
                posted_raws.append(raw_body)
                continue

            if idx == 0:
                # Root tweet did not succeed: 4xx is definite failed; timeout/5xx/network drop is unknown.
                if outcome == "failed":
                    return SubmitResult(
                        state="failed",
                        error=error_msg,
                        error_code=error_code or "CHANNEL_REFUSED",
                        raw=raw_body,
                    )
                cause = "timeout" if error_msg and "timed out" in error_msg.lower() else "uncertain"
                return SubmitResult(
                    state="unknown",
                    error=error_msg,
                    error_code=error_code or "OUTCOME_UNKNOWN",
                    details={"cause": cause},
                    raw=raw_body,
                )

            # A thread reply failed mid-way: tweet #1 is ALREADY live on X!
            # Stop immediately and return state="unknown" with partial URLs/IDs so nothing duplicates.
            return SubmitResult(
                state="unknown",
                post_url=posted_urls[0],
                external_id=posted_ids[0],
                published_at=root_published_at,
                error=(
                    f"Thread partially published ({len(posted_ids)}/{len(tweets)}); "
                    f"reply {idx} failed: {error_msg}"
                ),
                error_code="THREAD_PARTIAL",
                partial_urls=tuple(posted_urls),
                details={
                    "cause": "thread_partial",
                    "posted_ids": list(posted_ids),
                    "posted_urls": list(posted_urls),
                    "failed_index": idx,
                    "total": len(tweets),
                    "reply_outcome": outcome,
                    "reply_error_code": error_code,
                    "reply_error": error_msg,
                },
                raw={"posted": posted_raws, "failed_response": raw_body},
            )

        return SubmitResult(
            state="success",
            post_url=posted_urls[0],
            external_id=posted_ids[0],
            published_at=root_published_at or utcnow(),
            partial_urls=tuple(posted_urls),
            details={"posted_ids": list(posted_ids)} if len(posted_ids) > 1 else {},
            raw=posted_raws[0] if len(posted_raws) == 1 else {"tweets": posted_raws},
        )

    async def reconcile(
        self, target: TargetSnapshot, *, started_at: datetime | None = None
    ) -> ReconcileResult:
        """Check recent tweets to confirm whether an ``unknown`` target actually landed on X.

        Requires a ``started_at`` timestamp to bound the search window (preventing matches against
        historical posts), exact normalized text equality (after HTML-unescape and ``t.co``
        expansion), reply/retweet exclusion for the root tweet, full chained reply verification for
        threads, and unique matching to avoid false positives.
        """
        creds = self._effective_credentials(target.credentials)
        if creds.auth_mode == "none":
            return ReconcileResult(state="still_unknown", error="Missing X API credentials")

        effective_started = _aware_utc(started_at or target.started_at)
        if effective_started is None:
            return ReconcileResult(
                state="still_unknown",
                error="started_at is required to reconcile safely without matching historical posts",
            )

        tweets = _extract_thread_texts(target.payload)
        expected_texts = [_normalize_x_text(t) for t in tweets]
        if not expected_texts[0]:
            return ReconcileResult(
                state="still_unknown",
                error="Cannot safely reconcile an empty tweet body without text",
            )

        user_id = target.remote_account_id or creds.user_id or self._cached_user_id
        username = (
            _clean_handle(target.account_handle) or _clean_handle(creds.username) or self._cached_username
        )
        if not user_id:
            health = await self.health(credentials=target.credentials)
            if health.account is None:
                return ReconcileResult(
                    state="still_unknown",
                    error=health.error or "Could not resolve X user id for reconciliation",
                )
            user_id = health.account.remote_account_id
            username = username or health.account.handle

        window_start = effective_started - timedelta(seconds=DEFAULT_RECONCILE_SKEW_S)
        window_end = effective_started + timedelta(seconds=self.reconcile_window_s)
        max_results = max(20, min(100, len(expected_texts) * 3))
        params: dict[str, str] = {
            "max_results": str(max_results),
            "tweet.fields": "created_at,text,entities,referenced_tweets,in_reply_to_user_id",
            "start_time": window_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

        url = f"{self.api_base_url}/2/users/{quote(user_id, safe='')}/tweets"
        try:
            response = await self._request("GET", url, creds=creds, params=params)
        except httpx.HTTPError as error:
            return ReconcileResult(state="still_unknown", error=f"X reconcile request failed: {error}")

        body = _safe_json(response)
        if response.status_code != 200:
            return ReconcileResult(
                state="still_unknown",
                error=_extract_x_error(response.status_code, body),
                raw=body,
            )

        items = body.get("data")
        if not isinstance(items, list):
            # X omits "data" when a timeline slice has zero tweets.
            return ReconcileResult(state="not_found", raw=body)

        window_tweets: list[tuple[str, datetime, str, dict[str, Any]]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            tid = item.get("id")
            raw_text = item.get("text")
            if not tid or not isinstance(raw_text, str):
                continue
            created_at = _parse_x_datetime(item.get("created_at"))
            if created_at is None or created_at < window_start or created_at > window_end:
                continue
            candidate_text = _normalize_x_text(raw_text, entities=item.get("entities"))
            window_tweets.append((str(tid).strip(), created_at, candidate_text, item))

        root_matches = [
            (tid, created_at, item)
            for tid, created_at, candidate_text, item in window_tweets
            if not _is_reply_or_retweet(item) and candidate_text == expected_texts[0]
        ]

        if len(root_matches) > 1:
            return ReconcileResult(
                state="still_unknown",
                error="Multiple tweets matched within the publish window; resolve manually",
                raw={"candidate_ids": [m[0] for m in root_matches]},
            )
        if not root_matches:
            return ReconcileResult(state="not_found", raw=body)

        root_id, root_created_at, root_item = root_matches[0]
        root_url = _tweet_url(username, root_id)

        # Single tweet confirmed uniquely.
        if len(expected_texts) == 1:
            return ReconcileResult(
                state="published",
                external_id=root_id,
                post_url=root_url,
                published_at=root_created_at,
                raw=root_item,
            )

        # Multi-tweet thread: every reply must form a unique replied_to chain in the window;
        # a partially published thread MUST stay still_unknown (never falsely marked published).
        matched_ids = [root_id]
        prev_id = root_id
        for idx, expected_reply in enumerate(expected_texts[1:], start=1):
            if not expected_reply:
                return ReconcileResult(
                    state="still_unknown",
                    external_id=root_id,
                    post_url=root_url,
                    published_at=root_created_at,
                    error=f"Cannot safely verify empty thread reply {idx}; resolve manually",
                    raw={"matched_ids": matched_ids, "expected_count": len(expected_texts)},
                )
            reply_matches = [
                tid
                for tid, _created, candidate_text, item in window_tweets
                if _replied_to_id(item) == prev_id and candidate_text == expected_reply
            ]
            if len(reply_matches) != 1:
                return ReconcileResult(
                    state="still_unknown",
                    external_id=root_id,
                    post_url=root_url,
                    published_at=root_created_at,
                    error=(
                        f"Thread partially matched ({len(matched_ids)}/{len(expected_texts)} tweets "
                        "verified); resolve manually"
                    ),
                    raw={
                        "matched_ids": matched_ids,
                        "expected_count": len(expected_texts),
                        "missing_index": idx,
                    },
                )
            prev_id = reply_matches[0]
            matched_ids.append(prev_id)

        return ReconcileResult(
            state="published",
            external_id=root_id,
            post_url=root_url,
            published_at=root_created_at,
            raw={"root": root_item, "thread_ids": matched_ids},
        )

    async def cancel(self, handle: str) -> None:
        # X API has no remote draft created in fill(); nothing to withdraw.
        return None

    # --- Collector: collect_account / collect_post -----------------------------------------------

    async def collect_account(
        self, request: AccountCollectRequest | None = None
    ) -> AccountSnapshotData | None:
        """Fetch account metrics from ``GET /2/users/me?user.fields=public_metrics``."""
        creds = self._effective_credentials(request.credentials if request else None)
        url = f"{self.api_base_url}/2/users/me"
        try:
            response = await self._request("GET", url, creds=creds, params={"user.fields": "public_metrics"})
        except httpx.TimeoutException as error:
            raise XApiError(
                f"X account metrics timed out: {error}", code="TIMEOUT", retryable=True
            ) from error
        except httpx.HTTPError as error:
            raise XApiError(
                f"X account metrics network error: {error}", code="NETWORK_ERROR", retryable=True
            ) from error

        body = _safe_json(response)
        if response.status_code != 200:
            code = "AUTH_EXPIRED" if response.status_code in (401, 403) else "X_API_ERROR"
            if response.status_code == 429:
                code = "RATE_LIMITED"
            raise XApiError(
                _extract_x_error(response.status_code, body),
                code=code,
                status_code=response.status_code,
                retryable=response.status_code in (429, 500, 502, 503, 504),
                retry_after_s=_retry_after_seconds(response.headers),
                raw=body,
            )

        data = body.get("data")
        if not isinstance(data, dict):
            return None
        metrics = data.get("public_metrics")
        pm = metrics if isinstance(metrics, dict) else {}
        return AccountSnapshotData(
            followers=optional_int(pm.get("followers_count")),
            following=optional_int(pm.get("following_count")),
            posts_count=optional_int(pm.get("tweet_count")),
            likes_total=optional_int(pm.get("like_count")),
            reads_total=None,
            collects_total=None,
            captured_at=utcnow(),
            source="api",
            raw=body,
        )

    async def collect_post(self, request: PostCollectRequest | str) -> PostMetricData | None:
        """Fetch post metrics from ``GET /2/tweets/{remote_id}`` preserving missing values as ``None``."""
        if isinstance(request, str):
            remote_id = request.strip()
            creds = self._effective_credentials(None)
        else:
            remote_id = request.remote_id.strip()
            creds = self._effective_credentials(request.credentials)

        if not remote_id:
            raise ValueError("remote_id is required to collect X post metrics")

        url = f"{self.api_base_url}/2/tweets/{quote(remote_id, safe='')}"
        params = {"tweet.fields": "public_metrics,non_public_metrics,organic_metrics"}
        try:
            response = await self._request("GET", url, creds=creds, params=params)
        except httpx.TimeoutException as error:
            raise XApiError(f"X post metrics timed out: {error}", code="TIMEOUT", retryable=True) from error
        except httpx.HTTPError as error:
            raise XApiError(
                f"X post metrics network error: {error}", code="NETWORK_ERROR", retryable=True
            ) from error

        body = _safe_json(response)
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            code = "AUTH_EXPIRED" if response.status_code in (401, 403) else "X_API_ERROR"
            if response.status_code == 429:
                code = "RATE_LIMITED"
            raise XApiError(
                _extract_x_error(response.status_code, body),
                code=code,
                status_code=response.status_code,
                retryable=response.status_code in (429, 500, 502, 503, 504),
                retry_after_s=_retry_after_seconds(response.headers),
                raw=body,
            )

        data = body.get("data")
        if not isinstance(data, dict):
            return None

        raw_pub = data.get("public_metrics")
        pub: dict[str, Any] = raw_pub if isinstance(raw_pub, dict) else {}
        raw_non_pub = data.get("non_public_metrics")
        non_pub: dict[str, Any] = raw_non_pub if isinstance(raw_non_pub, dict) else {}
        raw_organic = data.get("organic_metrics")
        organic: dict[str, Any] = raw_organic if isinstance(raw_organic, dict) else {}

        def _first_int(*values: Any) -> int | None:
            for val in values:
                parsed = optional_int(val)
                if parsed is not None:
                    return parsed
            return None

        views = _first_int(
            pub.get("impression_count"),
            non_pub.get("impression_count"),
            organic.get("impression_count"),
        )
        likes = _first_int(pub.get("like_count"), organic.get("like_count"))
        comments = _first_int(pub.get("reply_count"), organic.get("reply_count"))
        retweets = _first_int(pub.get("retweet_count"), organic.get("retweet_count"))
        quotes = optional_int(pub.get("quote_count"))
        if retweets is None and quotes is None:
            shares: int | None = None
        else:
            shares = (retweets or 0) + (quotes or 0)
        saves = optional_int(pub.get("bookmark_count"))

        return PostMetricData(
            views=views,
            likes=likes,
            comments=comments,
            shares=shares,
            saves=saves,
            captured_at=utcnow(),
            source="api",
            raw=body,
        )
