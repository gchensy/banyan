"""Schemas for querying ``agent_runs`` (docs/03 §4.F, docs/09 §2)."""

import uuid
from datetime import datetime
from typing import Any, Literal

from .common import Model

AgentRunStatus = Literal["ok", "error", "denied"]


class AgentRunOut(Model):
    id: uuid.UUID
    token_id: uuid.UUID | None
    owner_id: uuid.UUID | None
    mcp_session_id: str | None
    tool: str
    arguments: dict[str, Any]
    status: AgentRunStatus
    error_code: str | None
    result_summary: str
    duration_ms: int
    created_at: datetime
