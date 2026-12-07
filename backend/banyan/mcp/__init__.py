"""Banyan MCP Server package (stdio + Streamable HTTP, 42 tools, 5 resources, 2 prompts)."""

from .prompts import PROMPT_NAMES, PROMPT_SPECS
from .protocol import (
    DEFAULT_PROTOCOL_VERSION,
    SUPPORTED_PROTOCOL_VERSIONS,
    McpSession,
    McpSessionStore,
    TransportKind,
)
from .resources import RESOURCE_TEMPLATES, STATIC_RESOURCES
from .server import McpServer
from .stdio import configure_stderr_logging, serve_stdio
from .tools import TOOL_SPECS, TOOLS_BY_NAME, ToolContext, ToolSpec

__all__ = [
    "DEFAULT_PROTOCOL_VERSION",
    "McpServer",
    "McpSession",
    "McpSessionStore",
    "PROMPT_NAMES",
    "PROMPT_SPECS",
    "RESOURCE_TEMPLATES",
    "STATIC_RESOURCES",
    "SUPPORTED_PROTOCOL_VERSIONS",
    "TOOLS_BY_NAME",
    "TOOL_SPECS",
    "ToolContext",
    "ToolSpec",
    "TransportKind",
    "configure_stderr_logging",
    "serve_stdio",
]
