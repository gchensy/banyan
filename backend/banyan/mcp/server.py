"""Core Banyan MCP Server engine (docs/08 §3–§4, §8).

Transport-agnostic JSON-RPC 2.0 / MCP (2025-03-26 / 2024-11-05) dispatcher used by both
``banyan mcp`` (stdio) and ``/mcp`` (Streamable HTTP).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from .. import __version__
from ..actors import Actor
from ..config import Settings
from ..db.base import Database
from ..errors import ApiError
from ..keys import Keys
from ..ratelimit import TokenRateLimiter
from ..services import agent_runs, identity
from .prompts import PROMPT_SPECS, get_prompt
from .protocol import (
    DENIED_ERROR_CODES,
    ERR_FORBIDDEN,
    ERR_INTERNAL,
    ERR_INVALID_PARAMS,
    ERR_INVALID_REQUEST,
    ERR_METHOD_NOT_FOUND,
    ERR_RATE_LIMITED,
    ERR_RESOURCE_NOT_FOUND,
    JSONRPC_VERSION,
    TransportKind,
    jsonrpc_error,
    jsonrpc_result,
    negotiate_protocol_version,
    summarize_result,
    tool_error,
    tool_success,
)
from .resources import RESOURCE_TEMPLATES, STATIC_RESOURCES, read_resource
from .tools import TOOL_SPECS, TOOLS_BY_NAME, ToolContext

logger = logging.getLogger("banyan.mcp")

SERVER_INSTRUCTIONS = (
    "Banyan self-hosted social media manager MCP server. "
    "Always read banyan://platforms/capabilities (or call get_platform_capabilities) before calling "
    "write_variant, validate every written variant with validate_variant, and respect human-in-the-loop "
    "publishing gates (default stops at prepare_publish; high-risk platforms always require the UI)."
)


class McpServer:
    """Banyan MCP protocol engine: auth, scope checks, rate limits, agent_runs tracing, and dispatch."""

    def __init__(
        self,
        *,
        db: Database,
        settings: Settings,
        keys: Keys,
        rate_limiter: TokenRateLimiter,
    ) -> None:
        self.db = db
        self.settings = settings
        self.keys = keys
        self.rate_limiter = rate_limiter

    async def authenticate_token(self, raw_token: str) -> Actor | None:
        """Verify an API token via ``services/identity.py`` and return an ``Actor(via='mcp')``."""
        cleaned = raw_token.strip()
        if not cleaned:
            return None
        return await asyncio.to_thread(identity.actor_for_token, self.db, cleaned, via="mcp")

    async def _record_run(
        self,
        *,
        tool: str,
        arguments: Mapping[str, Any] | None,
        status: str,
        error_code: str | None,
        result_summary: str,
        duration_ms: int,
        actor: Actor,
        mcp_session_id: str | None,
    ) -> None:
        await asyncio.to_thread(
            agent_runs.record_agent_run,
            self.db,
            tool=tool,
            arguments=arguments,
            status=status,
            error_code=error_code,
            result_summary=result_summary,
            duration_ms=duration_ms,
            actor=actor,
            mcp_session_id=mcp_session_id,
        )

    async def handle_message(
        self,
        message: Any,
        *,
        actor: Actor,
        transport: TransportKind,
        mcp_session_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Process one JSON-RPC 2.0 message. Returns ``None`` for notifications."""
        if not isinstance(message, dict):
            return jsonrpc_error(None, ERR_INVALID_REQUEST, "JSON-RPC message must be an object")

        is_notification = "id" not in message
        req_id = message.get("id")

        if message.get("jsonrpc") != JSONRPC_VERSION or not isinstance(message.get("method"), str):
            if is_notification:
                return None
            return jsonrpc_error(req_id, ERR_INVALID_REQUEST, "Invalid JSON-RPC 2.0 request")

        method: str = message["method"]
        params = message.get("params")
        if params is None:
            params = {}
        elif not isinstance(params, dict):
            if is_notification:
                return None
            return jsonrpc_error(req_id, ERR_INVALID_PARAMS, "JSON-RPC params must be an object")

        # Notifications produce no response per JSON-RPC 2.0 / MCP spec.
        if method.startswith("notifications/"):
            return None
        if is_notification:
            return None

        if method == "initialize":
            version = negotiate_protocol_version(params.get("protocolVersion"))
            return jsonrpc_result(
                req_id,
                {
                    "protocolVersion": version,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                        "prompts": {"listChanged": False},
                    },
                    "serverInfo": {"name": "banyan", "version": __version__},
                    "instructions": SERVER_INSTRUCTIONS,
                },
            )

        if method == "ping":
            return jsonrpc_result(req_id, {})

        if method == "tools/list":
            return jsonrpc_result(req_id, {"tools": [spec.to_mcp_dict() for spec in TOOL_SPECS]})

        if method == "tools/call":
            return await self._handle_tool_call(
                req_id,
                params,
                actor=actor,
                transport=transport,
                mcp_session_id=mcp_session_id,
            )

        if method == "resources/list":
            return jsonrpc_result(req_id, {"resources": list(STATIC_RESOURCES)})

        if method == "resources/templates/list":
            return jsonrpc_result(req_id, {"resourceTemplates": list(RESOURCE_TEMPLATES)})

        if method == "resources/read":
            return await self._handle_resource_read(req_id, params, actor=actor)

        if method == "prompts/list":
            return jsonrpc_result(req_id, {"prompts": list(PROMPT_SPECS)})

        if method == "prompts/get":
            return await self._handle_prompt_get(req_id, params, actor=actor)

        return jsonrpc_error(req_id, ERR_METHOD_NOT_FOUND, f"Method not found: {method}")

    async def _handle_tool_call(
        self,
        req_id: Any,
        params: dict[str, Any],
        *,
        actor: Actor,
        transport: TransportKind,
        mcp_session_id: str | None,
    ) -> dict[str, Any]:
        t0 = time.monotonic()
        tool_name = params.get("name")
        if not isinstance(tool_name, str) or not tool_name.strip():
            return jsonrpc_error(req_id, ERR_INVALID_PARAMS, "tools/call requires a non-empty 'name'")
        tool_name = tool_name.strip()

        raw_args = params.get("arguments")
        if raw_args is None:
            raw_args = {}
        elif not isinstance(raw_args, dict):
            return jsonrpc_error(req_id, ERR_INVALID_PARAMS, "tools/call 'arguments' must be an object")

        def _elapsed_ms() -> int:
            return max(0, int((time.monotonic() - t0) * 1000))

        spec = TOOLS_BY_NAME.get(tool_name)
        if spec is None:
            await self._record_run(
                tool=tool_name,
                arguments=raw_args,
                status="error",
                error_code="UNKNOWN_TOOL",
                result_summary=f"Unknown tool '{tool_name}'",
                duration_ms=_elapsed_ms(),
                actor=actor,
                mcp_session_id=mcp_session_id,
            )
            return jsonrpc_error(
                req_id,
                ERR_INVALID_PARAMS,
                f"Unknown tool '{tool_name}'",
                data={"code": "UNKNOWN_TOOL", "tool": tool_name},
            )

        # 1. Scope check BEFORE rate-limit mutation or any service call.
        if not actor.can(spec.scope):
            message = f"This tool requires the '{spec.scope}' scope"
            await self._record_run(
                tool=spec.name,
                arguments=raw_args,
                status="denied",
                error_code="FORBIDDEN",
                result_summary=f"FORBIDDEN: {message}",
                duration_ms=_elapsed_ms(),
                actor=actor,
                mcp_session_id=mcp_session_id,
            )
            return jsonrpc_result(
                req_id,
                tool_error("FORBIDDEN", message, {"required_scope": spec.scope}),
            )

        # 2. Per-token rate limits (60/min total, 20/min write/publish, 50/day confirm_publish).
        is_confirm = spec.name == "confirm_publish"
        confirm_count = 1
        if is_confirm:
            raw_target_ids = raw_args.get("target_ids")
            if isinstance(raw_target_ids, list) and raw_target_ids:
                confirm_count = max(1, len({str(item).strip().lower() for item in raw_target_ids}))
        try:
            await asyncio.to_thread(
                self.rate_limiter.check_actor,
                actor,
                scope=spec.scope,
                is_confirm=is_confirm,
                confirm_count=confirm_count,
                db=self.db,
            )
        except ApiError as exc:
            await self._record_run(
                tool=spec.name,
                arguments=raw_args,
                status="denied",
                error_code=exc.code,
                result_summary=f"{exc.code}: {exc.message}",
                duration_ms=_elapsed_ms(),
                actor=actor,
                mcp_session_id=mcp_session_id,
            )
            return jsonrpc_result(req_id, tool_error(exc.code, exc.message, exc.details))

        # 3. Validate input schema via Pydantic v2.
        try:
            parsed_args = spec.input_model.model_validate(raw_args)
        except ValidationError as exc:
            details = [
                {
                    "field": ".".join(str(part) for part in err["loc"]),
                    "type": err["type"],
                    "message": err["msg"],
                }
                for err in exc.errors()
            ]
            await self._record_run(
                tool=spec.name,
                arguments=raw_args,
                status="error",
                error_code="VALIDATION_FAILED",
                result_summary="VALIDATION_FAILED: Invalid tool arguments",
                duration_ms=_elapsed_ms(),
                actor=actor,
                mcp_session_id=mcp_session_id,
            )
            return jsonrpc_result(
                req_id,
                tool_error("VALIDATION_FAILED", "Invalid tool arguments", details),
            )

        # 4. Execute tool handler (sync services via to_thread; channel I/O via flows/).
        ctx = ToolContext(
            db=self.db,
            settings=self.settings,
            keys=self.keys,
            actor=actor,
            transport=transport,
            mcp_session_id=mcp_session_id,
        )
        try:
            payload = await spec.handler(ctx, parsed_args)
        except ApiError as exc:
            run_status = "denied" if exc.code in DENIED_ERROR_CODES else "error"
            await self._record_run(
                tool=spec.name,
                arguments=raw_args,
                status=run_status,
                error_code=exc.code,
                result_summary=f"{exc.code}: {exc.message}",
                duration_ms=_elapsed_ms(),
                actor=actor,
                mcp_session_id=mcp_session_id,
            )
            return jsonrpc_result(req_id, tool_error(exc.code, exc.message, exc.details))
        except Exception as exc:  # noqa: BLE001
            logger.exception("MCP tool '%s' raised an unexpected error", spec.name)
            await self._record_run(
                tool=spec.name,
                arguments=raw_args,
                status="error",
                error_code="INTERNAL_ERROR",
                result_summary=f"INTERNAL_ERROR: {type(exc).__name__}",
                duration_ms=_elapsed_ms(),
                actor=actor,
                mcp_session_id=mcp_session_id,
            )
            return jsonrpc_result(req_id, tool_error("INTERNAL_ERROR", "Internal server error"))

        # 5. Record successful execution trace.
        await self._record_run(
            tool=spec.name,
            arguments=raw_args,
            status="ok",
            error_code=None,
            result_summary=summarize_result(payload),
            duration_ms=_elapsed_ms(),
            actor=actor,
            mcp_session_id=mcp_session_id,
        )
        return jsonrpc_result(req_id, tool_success(payload))

    async def _handle_resource_read(
        self,
        req_id: Any,
        params: dict[str, Any],
        *,
        actor: Actor,
    ) -> dict[str, Any]:
        uri = params.get("uri")
        if not isinstance(uri, str) or not uri.strip():
            return jsonrpc_error(req_id, ERR_INVALID_PARAMS, "resources/read requires a non-empty 'uri'")
        if not actor.can("read"):
            return jsonrpc_error(
                req_id,
                ERR_FORBIDDEN,
                "Reading resources requires the 'read' scope",
                data={"code": "FORBIDDEN", "required_scope": "read"},
            )
        try:
            await asyncio.to_thread(self.rate_limiter.check_actor, actor, scope="read")
        except ApiError as exc:
            return jsonrpc_error(
                req_id,
                ERR_RATE_LIMITED,
                exc.message,
                data={"code": exc.code, "details": exc.details},
            )
        try:
            result = await read_resource(self.db, actor, uri)
        except ApiError as exc:
            rpc_code = ERR_RESOURCE_NOT_FOUND if exc.status == 404 else ERR_INVALID_PARAMS
            return jsonrpc_error(
                req_id,
                rpc_code,
                exc.message,
                data={"code": exc.code, "uri": uri, "details": exc.details},
            )
        return jsonrpc_result(req_id, result)

    async def _handle_prompt_get(
        self,
        req_id: Any,
        params: dict[str, Any],
        *,
        actor: Actor,
    ) -> dict[str, Any]:
        name = params.get("name")
        if not isinstance(name, str) or not name.strip():
            return jsonrpc_error(req_id, ERR_INVALID_PARAMS, "prompts/get requires a non-empty 'name'")
        arguments = params.get("arguments")
        if arguments is not None and not isinstance(arguments, dict):
            return jsonrpc_error(req_id, ERR_INVALID_PARAMS, "prompts/get 'arguments' must be an object")
        if not actor.can("read"):
            return jsonrpc_error(
                req_id,
                ERR_FORBIDDEN,
                "Reading prompts requires the 'read' scope",
                data={"code": "FORBIDDEN", "required_scope": "read"},
            )
        try:
            await asyncio.to_thread(self.rate_limiter.check_actor, actor, scope="read")
        except ApiError as exc:
            return jsonrpc_error(
                req_id,
                ERR_RATE_LIMITED,
                exc.message,
                data={"code": exc.code, "details": exc.details},
            )
        try:
            result = await get_prompt(self.db, actor, name.strip(), arguments)
        except ApiError as exc:
            rpc_code = ERR_INVALID_PARAMS if exc.status in (404, 422) else ERR_INTERNAL
            return jsonrpc_error(
                req_id,
                rpc_code,
                exc.message,
                data={"code": exc.code, "details": exc.details},
            )
        return jsonrpc_result(req_id, result)
