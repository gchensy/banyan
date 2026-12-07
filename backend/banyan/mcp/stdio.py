"""stdio transport for ``banyan mcp`` (docs/08 §3.1).

- Token is read EXCLUSIVELY from the ``BANYAN_TOKEN`` environment variable (never argv).
- ``stdout`` carries 100% pure newline-delimited JSON-RPC 2.0 frames; all logging goes to ``stderr``.
- Re-verifies ``BANYAN_TOKEN`` per request so token revocation, expiry, or user disablement takes
  effect immediately even on long-lived stdio sessions.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from typing import Any, TextIO

from ..ids import new_id
from .protocol import (
    ERR_INVALID_REQUEST,
    ERR_PARSE,
    ERR_UNAUTHENTICATED,
    MAX_BATCH_SIZE,
    jsonrpc_error,
)
from .server import McpServer

logger = logging.getLogger("banyan.mcp.stdio")


def configure_stderr_logging() -> None:
    """Route all Python logging strictly to ``sys.stderr`` so ``sys.stdout`` stays pure JSON-RPC."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(stderr_handler)
    root.setLevel(logging.WARNING)


def _write_json_line(out: TextIO, payload: Any) -> None:
    out.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
    out.flush()


async def _dispatch_stdio_item(
    server: McpServer,
    item: Any,
    *,
    actor: Any,
    mcp_session_id: str,
) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return jsonrpc_error(None, ERR_INVALID_REQUEST, "JSON-RPC message must be an object")
    is_notif = "id" not in item
    if actor is None:
        if is_notif:
            return None
        return jsonrpc_error(
            item.get("id"),
            ERR_UNAUTHENTICATED,
            "Invalid, revoked, or expired BANYAN_TOKEN",
            data={"code": "UNAUTHENTICATED"},
        )
    return await server.handle_message(
        item,
        actor=actor,
        transport="stdio",
        mcp_session_id=mcp_session_id,
    )


async def serve_stdio(
    server: McpServer,
    *,
    raw_token: str,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    session_id: str | None = None,
) -> int:
    """Serve newline-delimited JSON-RPC over ``stdin``/``stdout`` until EOF."""
    in_stream = stdin if stdin is not None else sys.stdin
    out_stream = stdout if stdout is not None else sys.stdout
    mcp_session_id = session_id or f"stdio-{new_id()}"

    while True:
        raw_line = await asyncio.to_thread(in_stream.readline)
        if raw_line == "":
            return 0
        line = raw_line.strip()
        if not line:
            continue

        try:
            decoded = json.loads(line)
        except json.JSONDecodeError as exc:
            _write_json_line(out_stream, jsonrpc_error(None, ERR_PARSE, f"Parse error: {exc.msg}"))
            continue

        actor = await server.authenticate_token(raw_token)

        if isinstance(decoded, list):
            if not decoded:
                _write_json_line(out_stream, jsonrpc_error(None, ERR_INVALID_REQUEST, "Empty batch"))
                continue
            if len(decoded) > MAX_BATCH_SIZE:
                _write_json_line(
                    out_stream,
                    jsonrpc_error(
                        None,
                        ERR_INVALID_REQUEST,
                        f"JSON-RPC batch exceeds maximum size of {MAX_BATCH_SIZE}",
                        data={"code": "BATCH_TOO_LARGE", "max_batch_size": MAX_BATCH_SIZE},
                    ),
                )
                continue
            responses: list[dict[str, Any]] = []
            for entry in decoded:
                resp = await _dispatch_stdio_item(server, entry, actor=actor, mcp_session_id=mcp_session_id)
                if resp is not None:
                    responses.append(resp)
            if responses:
                _write_json_line(out_stream, responses)
            continue

        response = await _dispatch_stdio_item(server, decoded, actor=actor, mcp_session_id=mcp_session_id)
        if response is not None:
            _write_json_line(out_stream, response)
