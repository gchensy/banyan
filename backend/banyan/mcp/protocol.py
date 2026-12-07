"""JSON-RPC 2.0 and MCP (2025-03-26 / 2024-11-05) protocol primitives (docs/08 §3)."""

from __future__ import annotations

import json
import secrets
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from fastapi.encoders import jsonable_encoder

from ..actors import Actor

JSONRPC_VERSION = "2.0"
DEFAULT_PROTOCOL_VERSION = "2025-03-26"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")
# Cap JSON-RPC batch arrays so one request cannot amplify into unbounded work or memory.
MAX_BATCH_SIZE = 50

TransportKind = Literal["stdio", "http"]

# Standard JSON-RPC 2.0 and MCP error codes
ERR_PARSE = -32700
ERR_INVALID_REQUEST = -32600
ERR_METHOD_NOT_FOUND = -32601
ERR_INVALID_PARAMS = -32602
ERR_INTERNAL = -32603
ERR_UNAUTHENTICATED = -32001
ERR_RESOURCE_NOT_FOUND = -32002
ERR_FORBIDDEN = -32003
ERR_RATE_LIMITED = -32029

# Error codes that classify an agent_runs row as "denied" rather than "error".
DENIED_ERROR_CODES = frozenset(
    {
        "FORBIDDEN",
        "CONFIRM_REQUIRED",
        "HIGH_RISK_REQUIRES_UI",
        "HUMAN_ONLY",
        "RATE_LIMITED",
        "UNAUTHENTICATED",
    }
)


def negotiate_protocol_version(requested: Any) -> str:
    """Negotiate MCP protocol version; prefer 2025-03-26 and stay compatible with 2024-11-05."""
    if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS:
        return requested
    return DEFAULT_PROTOCOL_VERSION


def to_json_text(data: Any) -> str:
    """Encode arbitrary Pydantic/UUID/datetime objects to compact UTF-8 JSON text."""
    return json.dumps(jsonable_encoder(data), ensure_ascii=False, separators=(",", ":"))


def jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": JSONRPC_VERSION, "id": req_id, "result": jsonable_encoder(result)}


def jsonrpc_error(
    req_id: Any,
    code: int,
    message: str,
    *,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = jsonable_encoder(data)
    return {"jsonrpc": JSONRPC_VERSION, "id": req_id, "error": err}


def tool_success(payload: Any) -> dict[str, Any]:
    """MCP ``tools/call`` success payload containing structured JSON text."""
    return {
        "content": [{"type": "text", "text": to_json_text(payload)}],
        "isError": False,
    }


def tool_error(code: str, message: str, details: Any = None) -> dict[str, Any]:
    """MCP ``tools/call`` failure payload with Banyan's stable error shape (docs/08 §3.5)."""
    envelope = {"error": {"code": code, "message": message, "details": details}}
    return {
        "content": [{"type": "text", "text": to_json_text(envelope)}],
        "isError": True,
    }


def summarize_result(payload: Any, *, max_len: int = 240) -> str:
    """Produce a concise, secret-free summary string for ``agent_runs.result_summary``."""
    if isinstance(payload, dict):
        if "error" in payload and isinstance(payload["error"], dict):
            err = payload["error"]
            return f"{err.get('code', 'ERROR')}: {err.get('message', '')}"[:max_len]
        parts: list[str] = []
        for key in ("id", "status", "state", "platform_code", "version", "ok", "total", "deduplicated"):
            if key in payload and payload[key] is not None:
                parts.append(f"{key}={payload[key]}")
        if "items" in payload and isinstance(payload["items"], list):
            parts.append(f"items={len(payload['items'])}")
        if "platforms" in payload and isinstance(payload["platforms"], list):
            parts.append(f"platforms={len(payload['platforms'])}")
        if "channels" in payload and isinstance(payload["channels"], list):
            parts.append(f"channels={len(payload['channels'])}")
        if "targets" in payload and isinstance(payload["targets"], list):
            parts.append(f"targets={len(payload['targets'])}")
        if "created" in payload and isinstance(payload["created"], list):
            parts.append(f"created={len(payload['created'])}")
        if "material" in payload and isinstance(payload["material"], dict):
            mat = payload["material"]
            if "id" in mat:
                parts.append(f"material_id={mat['id']}")
            if "kind" in mat:
                parts.append(f"kind={mat['kind']}")
        if parts:
            return ", ".join(parts)[:max_len]
        keys = ", ".join(str(k) for k in list(payload.keys())[:8])
        return f"ok ({keys})"[:max_len]
    return "ok"


@dataclass
class McpSession:
    session_id: str
    token_id: uuid.UUID
    owner_id: uuid.UUID
    protocol_version: str
    created_at: float
    last_seen_at: float


class McpSessionStore:
    """Bounded, thread-safe in-memory session table for Streamable HTTP ``Mcp-Session-Id``."""

    def __init__(self, *, max_sessions: int = 1024, ttl_s: float = 24 * 3600.0) -> None:
        self._max_sessions = max_sessions
        self._ttl_s = ttl_s
        self._sessions: dict[str, McpSession] = {}
        self._lock = threading.Lock()

    def _prune_locked(self, now: float) -> None:
        expired = [sid for sid, sess in self._sessions.items() if now - sess.last_seen_at > self._ttl_s]
        for sid in expired:
            del self._sessions[sid]
        while len(self._sessions) >= self._max_sessions:
            oldest = min(self._sessions.values(), key=lambda s: s.last_seen_at)
            del self._sessions[oldest.session_id]

    def create(self, actor: Actor, *, protocol_version: str) -> McpSession:
        assert actor.token_id is not None
        now = time.monotonic()
        session_id = f"mcp-{secrets.token_urlsafe(24)}"
        session = McpSession(
            session_id=session_id,
            token_id=actor.token_id,
            owner_id=actor.user_id,
            protocol_version=protocol_version,
            created_at=now,
            last_seen_at=now,
        )
        with self._lock:
            self._prune_locked(now)
            self._sessions[session_id] = session
        return session

    def get(self, session_id: str, actor: Actor) -> McpSession | None:
        if actor.token_id is None:
            return None
        now = time.monotonic()
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return None
            if now - session.last_seen_at > self._ttl_s:
                del self._sessions[session_id]
                return None
            if session.token_id != actor.token_id or session.owner_id != actor.user_id:
                return None
            session.last_seen_at = now
            return session

    def delete(self, session_id: str, actor: Actor) -> bool:
        if actor.token_id is None:
            return False
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return False
            if session.token_id != actor.token_id or session.owner_id != actor.user_id:
                return False
            del self._sessions[session_id]
            return True
