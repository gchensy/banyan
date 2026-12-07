"""Streamable HTTP MCP endpoint: ``POST /mcp``, ``GET /mcp``, ``DELETE /mcp`` (docs/08 §3.1, docs/09 §2).

Security invariants:
- Mounted outside ``/api/v1`` at ``/mcp``; ``Origin`` and ``Host`` are enforced for ALL methods
  (including ``GET``) by ``RequestGuardMiddleware``.
- Accepts ONLY ``Authorization: Bearer <token>`` API tokens (NEVER session cookies or anonymous
  loopback access, including in desktop mode).
- Tracks ``Mcp-Session-Id`` bound to ``(token_id, user_id)`` to prevent cross-token session hijacking.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import JSONResponse

from .. import errors
from ..actors import Actor
from ..config import Settings
from ..mcp import DEFAULT_PROTOCOL_VERSION, McpServer, McpSessionStore
from ..mcp.protocol import ERR_INVALID_REQUEST, ERR_PARSE, MAX_BATCH_SIZE, jsonrpc_error

SESSION_HEADER = "Mcp-Session-Id"

router = APIRouter(tags=["mcp"], include_in_schema=False)


def _mcp_server(request: Request) -> McpServer:
    server: McpServer = request.app.state.mcp_server
    return server


def _session_store(request: Request) -> McpSessionStore:
    store: McpSessionStore = request.app.state.mcp_sessions
    return store


def _ensure_enabled(request: Request) -> None:
    settings: Settings = request.app.state.settings
    if not settings.mcp_http_enabled:
        raise errors.ApiError(404, "MCP_HTTP_DISABLED", "MCP Streamable HTTP endpoint is disabled")


async def _authenticate_bearer(request: Request) -> Actor:
    """Authenticate strictly via ``Authorization: Bearer <token>`` (never session cookies)."""
    authorization = request.headers.get("authorization", "")
    if authorization[:7].lower() != "bearer ":
        raise errors.ApiError(
            401,
            "UNAUTHENTICATED",
            "MCP HTTP requires a valid Authorization: Bearer <token> header",
        )
    raw_token = authorization[7:].strip()
    actor = await _mcp_server(request).authenticate_token(raw_token)
    if actor is None:
        raise errors.ApiError(
            401,
            "UNAUTHENTICATED",
            "Invalid, revoked, or expired API token",
        )
    return actor


def _unauthorized_response(exc: errors.ApiError) -> JSONResponse:
    headers = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else {}
    return JSONResponse(
        errors.body(exc.code, exc.message, exc.details),
        status_code=exc.status,
        headers=headers,
    )


def _session_headers(session_id: str | None) -> dict[str, str]:
    headers = {"Cache-Control": "no-store"}
    if session_id is not None:
        headers[SESSION_HEADER] = session_id
    return headers


@router.post("/mcp")
async def mcp_post(request: Request) -> Response:
    """MCP Streamable HTTP JSON-RPC request & notification receiver."""
    _ensure_enabled(request)
    try:
        actor = await _authenticate_bearer(request)
    except errors.ApiError as exc:
        return _unauthorized_response(exc)

    raw_bytes = await request.body()
    if not raw_bytes:
        return JSONResponse(
            jsonrpc_error(None, ERR_PARSE, "Empty JSON-RPC request body"),
            status_code=status.HTTP_400_BAD_REQUEST,
            headers={"Cache-Control": "no-store"},
        )
    try:
        body: Any = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return JSONResponse(
            jsonrpc_error(None, ERR_PARSE, f"Invalid JSON payload: {exc}"),
            status_code=status.HTTP_400_BAD_REQUEST,
            headers={"Cache-Control": "no-store"},
        )

    server = _mcp_server(request)
    store = _session_store(request)
    incoming_sid = request.headers.get("mcp-session-id")

    # Single JSON-RPC message
    if isinstance(body, dict):
        is_initialize = body.get("method") == "initialize" and "id" in body
        effective_sid: str | None = None
        if not is_initialize and incoming_sid is not None:
            sess = store.get(incoming_sid, actor)
            if sess is None:
                return JSONResponse(
                    errors.body(
                        "SESSION_NOT_FOUND",
                        "Unknown or terminated MCP session; send initialize to start a new session",
                    ),
                    status_code=status.HTTP_404_NOT_FOUND,
                    headers={"Cache-Control": "no-store"},
                )
            effective_sid = sess.session_id

        response = await server.handle_message(
            body,
            actor=actor,
            transport="http",
            mcp_session_id=effective_sid,
        )
        if response is None:
            return Response(
                status_code=status.HTTP_202_ACCEPTED,
                headers=_session_headers(effective_sid),
            )
        if is_initialize and "result" in response:
            proto = str(response["result"].get("protocolVersion", DEFAULT_PROTOCOL_VERSION))
            created = store.create(actor, protocol_version=proto)
            effective_sid = created.session_id
        return JSONResponse(
            response,
            status_code=status.HTTP_200_OK,
            headers=_session_headers(effective_sid),
        )

    # JSON-RPC batch array
    if isinstance(body, list):
        if not body:
            return JSONResponse(
                jsonrpc_error(None, ERR_INVALID_REQUEST, "JSON-RPC batch must not be empty"),
                status_code=status.HTTP_400_BAD_REQUEST,
                headers={"Cache-Control": "no-store"},
            )
        if len(body) > MAX_BATCH_SIZE:
            return JSONResponse(
                jsonrpc_error(
                    None,
                    ERR_INVALID_REQUEST,
                    f"JSON-RPC batch exceeds maximum size of {MAX_BATCH_SIZE}",
                    data={"code": "BATCH_TOO_LARGE", "max_batch_size": MAX_BATCH_SIZE},
                ),
                status_code=status.HTTP_400_BAD_REQUEST,
                headers={"Cache-Control": "no-store"},
            )
        effective_sid = None
        if incoming_sid is not None:
            sess = store.get(incoming_sid, actor)
            if sess is None:
                return JSONResponse(
                    errors.body(
                        "SESSION_NOT_FOUND",
                        "Unknown or terminated MCP session; send initialize to start a new session",
                    ),
                    status_code=status.HTTP_404_NOT_FOUND,
                    headers={"Cache-Control": "no-store"},
                )
            effective_sid = sess.session_id

        responses: list[dict[str, Any]] = []
        for entry in body:
            is_init = isinstance(entry, dict) and entry.get("method") == "initialize" and "id" in entry
            resp = await server.handle_message(
                entry,
                actor=actor,
                transport="http",
                mcp_session_id=effective_sid,
            )
            if resp is not None:
                if is_init and "result" in resp and effective_sid is None:
                    proto = str(resp["result"].get("protocolVersion", DEFAULT_PROTOCOL_VERSION))
                    effective_sid = store.create(actor, protocol_version=proto).session_id
                responses.append(resp)

        if not responses:
            return Response(
                status_code=status.HTTP_202_ACCEPTED,
                headers=_session_headers(effective_sid),
            )
        return JSONResponse(
            responses,
            status_code=status.HTTP_200_OK,
            headers=_session_headers(effective_sid),
        )

    return JSONResponse(
        jsonrpc_error(None, ERR_INVALID_REQUEST, "JSON-RPC payload must be an object or non-empty array"),
        status_code=status.HTTP_400_BAD_REQUEST,
        headers={"Cache-Control": "no-store"},
    )


@router.get("/mcp")
async def mcp_get(request: Request) -> Response:
    """Per MCP 2025-03-26 Streamable HTTP spec, return 405 when SSE streaming is not offered."""
    _ensure_enabled(request)
    try:
        actor = await _authenticate_bearer(request)
    except errors.ApiError as exc:
        return _unauthorized_response(exc)

    incoming_sid = request.headers.get("mcp-session-id")
    if incoming_sid is not None and _session_store(request).get(incoming_sid, actor) is None:
        return JSONResponse(
            errors.body("SESSION_NOT_FOUND", "Unknown or terminated MCP session"),
            status_code=status.HTTP_404_NOT_FOUND,
            headers={"Cache-Control": "no-store"},
        )
    return JSONResponse(
        errors.body(
            "METHOD_NOT_ALLOWED",
            "Server-initiated SSE stream is not enabled on GET /mcp; use POST /mcp",
        ),
        status_code=status.HTTP_405_METHOD_NOT_ALLOWED,
        headers={"Allow": "POST, DELETE", "Cache-Control": "no-store"},
    )


@router.delete("/mcp")
async def mcp_delete(request: Request) -> Response:
    """Terminate an active Streamable HTTP MCP session (``Mcp-Session-Id``)."""
    _ensure_enabled(request)
    try:
        actor = await _authenticate_bearer(request)
    except errors.ApiError as exc:
        return _unauthorized_response(exc)

    incoming_sid = request.headers.get("mcp-session-id")
    if not incoming_sid:
        return JSONResponse(
            errors.body("INVALID_REQUEST", "DELETE /mcp requires an Mcp-Session-Id header"),
            status_code=status.HTTP_400_BAD_REQUEST,
            headers={"Cache-Control": "no-store"},
        )
    if not _session_store(request).delete(incoming_sid, actor):
        return JSONResponse(
            errors.body("SESSION_NOT_FOUND", "Unknown or already terminated MCP session"),
            status_code=status.HTTP_404_NOT_FOUND,
            headers={"Cache-Control": "no-store"},
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": "no-store"})
