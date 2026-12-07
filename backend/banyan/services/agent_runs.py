"""Agent invocation trace recording, sanitization, querying, and retention cleanup
(docs/03 §4.F, §6, docs/08 §3.1, §8, docs/11 §4).

Synchronous, portable SQL only. ``record_agent_run`` uses its own short write transaction so caller
failures/rollbacks never lose traces. ``prune_expired`` runs a read-only ``read_session()``
pre-check first so idle SQLite instances take ZERO write locks.
"""

import hashlib
import math
import re
import uuid
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..actors import Actor
from ..clock import utcnow
from ..db.base import Database
from ..errors import ApiError
from ..models import AGENT_RUN_STATUSES, AgentRun
from .scope import get_owned, owned

REDACTED = "[REDACTED]"
DEFAULT_RETENTION_DAYS = 90
PRUNE_BATCH_SIZE = 1000
MAX_STRING_LEN = 500
MAX_TEXT_FIELD_LEN = 200
MAX_SUMMARY_LEN = 1000
MAX_DEPTH = 10
MAX_COLLECTION_ITEMS = 100

_CAMEL_RE = re.compile(r"([a-z0-9])([A-Z])")
_SPLIT_RE = re.compile(r"[^a-z0-9]+")
_INLINE_BEARER_RE = re.compile(r"(?i)\bbearer\s+[^\s,;'\"`)\]\}]+")
# Matches Banyan API tokens (banyan_…), extension credentials (banyan_ext_…), and webhook secrets
# (whsec_…) of 20+ token chars without falsely flagging short names like @banyan_demo or banyan_test.
_INLINE_SECRET_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:banyan_(?:ext_)?|whsec_)[A-Za-z0-9_-]{20,}(?![A-Za-z0-9_-])"
)

_SAFE_KEY_EXCEPTIONS = frozenset({"token_id"})
_SENSITIVE_SEGMENTS = frozenset(
    {
        "token",
        "tokens",
        "secret",
        "secrets",
        "password",
        "passwd",
        "pwd",
        "authorization",
        "cookie",
        "cookies",
        "credential",
        "credentials",
        "apikey",
        "bearer",
    }
)
_SENSITIVE_SUBSTRINGS = (
    "api_key",
    "secret_enc",
    "config_enc",
    "private_key",
    "access_key",
    "encryption_key",
    "consumer_key",
    "signing_key",
    "client_secret",
    "auth_header",
    "session_key",
    "password",
    "secret",
    "credential",
    "cookie",
    "authorization",
)
# Text/body keys follow docs/03 §4.F & docs/11 §4: never log post bodies or long excerpts verbatim.
_TEXT_BODY_KEYS = frozenset(
    {
        "body",
        "body_md",
        "excerpt",
        "content",
        "raw_body",
        "markdown",
        "html",
        "text",
        "thread",
        "content_base64",
    }
)


def _aware(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _normalize_key(key: str) -> str:
    return _CAMEL_RE.sub(r"\1_\2", key).lower().replace("-", "_").strip()


def _is_sensitive_key(key: str) -> bool:
    norm = _normalize_key(key)
    if norm in _SAFE_KEY_EXCEPTIONS:
        return False
    segments = [seg for seg in _SPLIT_RE.split(norm) if seg]
    if any(seg in _SENSITIVE_SEGMENTS for seg in segments):
        return True
    return any(sub in norm for sub in _SENSITIVE_SUBSTRINGS)


def _is_text_field(key: str) -> bool:
    return _normalize_key(key) in _TEXT_BODY_KEYS


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _scrub_inline_secrets(value: str) -> str:
    """Scrub embedded Bearer tokens and Banyan/webhook secret tokens from arbitrary strings."""
    stripped = value.strip()
    if stripped[:7].lower() == "bearer " and len(stripped) > 7:
        return REDACTED
    scrubbed = _INLINE_BEARER_RE.sub(f"Bearer {REDACTED}", value)
    return _INLINE_SECRET_TOKEN_RE.sub(REDACTED, scrubbed)


def _sanitize_string(
    value: str,
    *,
    in_text_field: bool,
    max_str_len: int,
    max_text_len: int,
) -> Any:
    scrubbed = _scrub_inline_secrets(value)
    if scrubbed == REDACTED:
        return REDACTED
    if in_text_field and len(value) > max_text_len:
        return {"length": len(value), "sha256": _sha256_text(value)}
    if len(scrubbed) > max_str_len:
        return f"{scrubbed[:max_str_len]}... [truncated, length={len(scrubbed)}]"
    return scrubbed


def _sanitize_value(
    value: Any,
    *,
    depth: int,
    in_text_field: bool,
    max_str_len: int,
    max_text_len: int,
) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, str):
        return _sanitize_string(
            value,
            in_text_field=in_text_field,
            max_str_len=max_str_len,
            max_text_len=max_text_len,
        )
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return _aware(value).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Path):
        return _sanitize_string(
            str(value),
            in_text_field=False,
            max_str_len=max_str_len,
            max_text_len=max_text_len,
        )
    if isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
        return {
            "type": "bytes",
            "length": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
    if depth >= MAX_DEPTH:
        return "[TRUNCATED_DEPTH]"
    if isinstance(value, BaseModel):
        value = value.model_dump()
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        items = list(value.items())
        for raw_key, item_val in items[:MAX_COLLECTION_ITEMS]:
            key = str(raw_key)
            if _is_sensitive_key(key):
                out[key] = REDACTED
            else:
                out[key] = _sanitize_value(
                    item_val,
                    depth=depth + 1,
                    in_text_field=in_text_field or _is_text_field(key),
                    max_str_len=max_str_len,
                    max_text_len=max_text_len,
                )
        if len(items) > MAX_COLLECTION_ITEMS:
            out["__truncated_keys__"] = len(items) - MAX_COLLECTION_ITEMS
        return out
    if isinstance(value, (list, tuple, set, frozenset)):
        seq = list(value)
        sanitized_list = [
            _sanitize_value(
                elem,
                depth=depth + 1,
                in_text_field=in_text_field,
                max_str_len=max_str_len,
                max_text_len=max_text_len,
            )
            for elem in seq[:MAX_COLLECTION_ITEMS]
        ]
        if len(seq) > MAX_COLLECTION_ITEMS:
            sanitized_list.append(f"... [{len(seq) - MAX_COLLECTION_ITEMS} more items]")
        return sanitized_list
    return _sanitize_string(
        str(value),
        in_text_field=in_text_field,
        max_str_len=max_str_len,
        max_text_len=max_text_len,
    )


def sanitize_arguments(
    arguments: Mapping[str, Any] | None,
    *,
    max_str_len: int = MAX_STRING_LEN,
    max_text_len: int = MAX_TEXT_FIELD_LEN,
) -> dict[str, Any]:
    """Recursively redact secrets and bound large text/string values for ``agent_runs.arguments``.

    - Sensitive keys (``token``, ``secret``, ``password``, ``authorization``, ``api_key``,
      ``cookie``, ``credentials``, ``secret_enc``, ``config_enc``, etc.) become ``"[REDACTED]"``.
    - Body/excerpt fields longer than ``max_text_len`` (default 200) become ``{length, sha256}`` so
      post contents never enter execution logs (docs/03 §4.F, docs/11 §4).
    - Other strings longer than ``max_str_len`` (default 500) are truncated cleanly.
    """
    if not arguments:
        return {}
    result = _sanitize_value(
        arguments,
        depth=0,
        in_text_field=False,
        max_str_len=max_str_len,
        max_text_len=max_text_len,
    )
    return result if isinstance(result, dict) else {}


def _sanitize_summary(summary: str) -> str:
    text = _scrub_inline_secrets(summary.strip())
    if len(text) > MAX_SUMMARY_LEN:
        return f"{text[:MAX_SUMMARY_LEN]}... [truncated]"
    return text


def build_agent_run(
    *,
    tool: str,
    arguments: Mapping[str, Any] | None = None,
    status: str,
    result_summary: str = "",
    duration_ms: int = 0,
    actor: Actor | None = None,
    token_id: uuid.UUID | None = None,
    owner_id: uuid.UUID | None = None,
    mcp_session_id: str | None = None,
    error_code: str | None = None,
    created_at: datetime | None = None,
) -> AgentRun:
    """Build a sanitized ``AgentRun`` ORM object without committing."""
    if status not in AGENT_RUN_STATUSES:
        raise ValueError(f"status must be one of {', '.join(AGENT_RUN_STATUSES)}, got {status!r}")
    resolved_token_id = token_id if token_id is not None else (actor.token_id if actor is not None else None)
    resolved_owner_id = owner_id if owner_id is not None else (actor.user_id if actor is not None else None)
    clean_tool = tool.strip()[:128]
    if not clean_tool:
        raise ValueError("tool must be non-empty")
    clean_session = mcp_session_id.strip()[:128] if mcp_session_id and mcp_session_id.strip() else None
    clean_error = error_code.strip()[:64] if error_code and error_code.strip() else None
    return AgentRun(
        token_id=resolved_token_id,
        owner_id=resolved_owner_id,
        mcp_session_id=clean_session,
        tool=clean_tool,
        arguments=sanitize_arguments(arguments),
        status=status,
        error_code=clean_error,
        result_summary=_sanitize_summary(result_summary),
        duration_ms=max(0, int(duration_ms)),
        created_at=_aware(created_at) if created_at is not None else utcnow(),
    )


def record_agent_run(
    db: Database,
    *,
    tool: str,
    arguments: Mapping[str, Any] | None = None,
    status: str,
    result_summary: str = "",
    duration_ms: int = 0,
    actor: Actor | None = None,
    token_id: uuid.UUID | None = None,
    owner_id: uuid.UUID | None = None,
    mcp_session_id: str | None = None,
    error_code: str | None = None,
    created_at: datetime | None = None,
) -> AgentRun:
    """Write one sanitized ``agent_runs`` row in its own short write transaction.

    Isolated from caller transactions so failed or denied tool calls are still recorded reliably.
    """
    run = build_agent_run(
        tool=tool,
        arguments=arguments,
        status=status,
        result_summary=result_summary,
        duration_ms=duration_ms,
        actor=actor,
        token_id=token_id,
        owner_id=owner_id,
        mcp_session_id=mcp_session_id,
        error_code=error_code,
        created_at=created_at,
    )
    with db.session() as session:
        session.add(run)
        session.commit()
    return run


def list_agent_runs(
    session: Session,
    actor: Actor,
    *,
    owner_id: uuid.UUID | None = None,
    token_id: uuid.UUID | None = None,
    mcp_session_id: str | None = None,
    tool: str | None = None,
    status: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[AgentRun], int]:
    """Query ``agent_runs`` with role-based scoping (members see own rows; admins see all)."""
    if status is not None and status not in AGENT_RUN_STATUSES:
        raise ApiError(
            422,
            "INVALID_STATUS",
            f"Status must be one of {', '.join(AGENT_RUN_STATUSES)}",
        )
    since_utc = _aware(since) if since is not None else None
    until_utc = _aware(until) if until is not None else None
    if since_utc is not None and until_utc is not None and since_utc > until_utc:
        raise ApiError(422, "INVALID_RANGE", "until must be on or after since")

    query = select(AgentRun)
    if not actor.is_admin:
        query = owned(query, AgentRun.owner_id, actor)
    if owner_id is not None:
        query = query.where(AgentRun.owner_id == owner_id)
    if token_id is not None:
        query = query.where(AgentRun.token_id == token_id)
    if mcp_session_id is not None and mcp_session_id.strip():
        query = query.where(AgentRun.mcp_session_id == mcp_session_id.strip())
    if tool is not None and tool.strip():
        query = query.where(AgentRun.tool == tool.strip())
    if status is not None:
        query = query.where(AgentRun.status == status)
    if since_utc is not None:
        query = query.where(AgentRun.created_at >= since_utc)
    if until_utc is not None:
        query = query.where(AgentRun.created_at <= until_utc)

    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.order_by(AgentRun.created_at.desc(), AgentRun.id.desc()).limit(limit).offset(offset)
    ).all()
    return list(rows), total


def get_agent_run(session: Session, actor: Actor, run_id: uuid.UUID) -> AgentRun:
    """Return one ``agent_runs`` row if owned by ``actor`` or if ``actor`` is an admin."""
    return get_owned(
        session,
        AgentRun,
        run_id,
        AgentRun.owner_id,
        actor,
        what="Agent run",
        admin_sees_all=True,
    )


def prune_expired(
    db: Database,
    *,
    retention_days: int = DEFAULT_RETENTION_DAYS,
    now: datetime | None = None,
    batch_size: int = PRUNE_BATCH_SIZE,
) -> int:
    """Delete ``agent_runs`` older than ``retention_days`` (docs/08 §8).

    Checks in ``db.read_session()`` first so idle SQLite instances take ZERO write locks.
    Deletes in bounded batches with portable SQL so write transactions remain short.
    """
    if retention_days < 1:
        raise ValueError("retention_days must be at least 1")
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    current = _aware(now) if now is not None else utcnow()
    cutoff = current - timedelta(days=retention_days)
    with db.read_session() as read:
        if read.scalar(select(AgentRun.id).where(AgentRun.created_at < cutoff).limit(1)) is None:
            return 0

    deleted = 0
    while True:
        with db.session() as session:
            ids = list(
                session.scalars(
                    select(AgentRun.id)
                    .where(AgentRun.created_at < cutoff)
                    .order_by(AgentRun.created_at.asc(), AgentRun.id.asc())
                    .limit(batch_size)
                ).all()
            )
            if not ids:
                break
            res = session.execute(delete(AgentRun).where(AgentRun.id.in_(ids)))
            session.commit()
            rowcount = getattr(res, "rowcount", None)
            deleted += int(rowcount) if isinstance(rowcount, int) and rowcount >= 0 else len(ids)
            if len(ids) < batch_size:
                break
    return deleted
