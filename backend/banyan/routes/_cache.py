"""Private HTTP caching helpers for user-scoped analytics GET endpoints (docs/09 §7, docs/12 §5).

Every analytics response contains private user data, so Cache-Control is ALWAYS ``private``
(never cached by shared proxies/CDNs), paired with ``Vary: Cookie, Authorization`` and a weak
``ETag`` computed from the canonical payload excluding volatile ``generated_at`` timestamps.
"""

import hashlib
import json
import re
import uuid
from typing import Any, TypeVar

from fastapi import Request, Response, status
from pydantic import BaseModel

ANALYTICS_CACHE_CONTROL = "private, max-age=60, must-revalidate"
ANALYTICS_VARY = "Cookie, Authorization"
_ETAG_TOKEN_RE = re.compile(r'(?:W/)?"(?:[^"\\]|\\.)*"')

TModel = TypeVar("TModel", bound=BaseModel)


def _strip_volatile(value: Any, exclude_keys: frozenset[str]) -> Any:
    if isinstance(value, dict):
        return {k: v for k, v in value.items() if k not in exclude_keys}
    return value


def weak_etag(
    owner_id: uuid.UUID,
    payload: Any,
    *,
    exclude_keys: frozenset[str] = frozenset({"generated_at"}),
) -> str:
    """Compute a deterministic weak ETag scoped to ``owner_id``."""
    data = payload.model_dump(mode="json") if isinstance(payload, BaseModel) else payload
    stable = _strip_volatile(data, exclude_keys)
    canonical = json.dumps(
        {"owner_id": str(owner_id), "payload": stable},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    digest = hashlib.sha256(canonical).hexdigest()[:32]
    return f'W/"{digest}"'


def _weak_opaque(tag: str) -> str:
    stripped = tag.strip()
    if stripped.startswith("W/"):
        return stripped[2:]
    return stripped


def etag_matches(if_none_match: str | None, etag: str) -> bool:
    """RFC 9110 §8.8.3.2 weak comparison for ``If-None-Match`` on GET/HEAD."""
    if not if_none_match:
        return False
    raw = if_none_match.strip()
    if raw == "*":
        return True
    target = _weak_opaque(etag)
    for token in _ETAG_TOKEN_RE.findall(raw):
        if _weak_opaque(token) == target:
            return True
    return False


def analytics_cache_headers(etag: str) -> dict[str, str]:
    return {
        "ETag": etag,
        "Cache-Control": ANALYTICS_CACHE_CONTROL,
        "Vary": ANALYTICS_VARY,
    }


def respond_cached_model(
    request: Request,
    response: Response,
    *,
    owner_id: uuid.UUID,
    model: TModel,
) -> TModel | Response:
    """Attach private ETag cache headers and return 304 Not Modified when ``If-None-Match`` matches."""
    etag = weak_etag(owner_id, model)
    headers = analytics_cache_headers(etag)
    if etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    for key, value in headers.items():
        response.headers[key] = value
    return model


def respond_cached_text(
    request: Request,
    *,
    owner_id: uuid.UUID,
    content: str,
    media_type: str,
    extra_headers: dict[str, str] | None = None,
) -> Response:
    """Return a text/CSV analytics response with private ETag cache headers and 304 handling."""
    etag = weak_etag(owner_id, content, exclude_keys=frozenset())
    headers = analytics_cache_headers(etag)
    if etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    merged = {**(extra_headers or {}), **headers}
    return Response(content, media_type=media_type, headers=merged)
