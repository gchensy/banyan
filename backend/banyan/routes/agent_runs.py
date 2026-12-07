"""Querying ``agent_runs`` (members see their own; admins see all, docs/03 §4.F, docs/09 §2)."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Query

from ..deps import Reader, ReadSession
from ..schemas.agent_runs import AgentRunOut, AgentRunStatus
from ..schemas.common import Page
from ..services import agent_runs as agent_runs_service

router = APIRouter(prefix="/agent-runs", tags=["agent-runs"])


@router.get("", response_model=Page[AgentRunOut])
def list_agent_runs(
    actor: Reader,
    session: ReadSession,
    owner_id: uuid.UUID | None = None,
    token_id: uuid.UUID | None = None,
    mcp_session_id: str | None = Query(default=None, max_length=128),
    tool: str | None = Query(default=None, max_length=128),
    status: AgentRunStatus | None = None,
    since: datetime | None = Query(
        default=None, description="Inclusive lower bound on created_at (ISO 8601)"
    ),
    until: datetime | None = Query(
        default=None, description="Inclusive upper bound on created_at (ISO 8601)"
    ),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> Page[AgentRunOut]:
    rows, total = agent_runs_service.list_agent_runs(
        session,
        actor,
        owner_id=owner_id,
        token_id=token_id,
        mcp_session_id=mcp_session_id,
        tool=tool,
        status=status,
        since=since,
        until=until,
        limit=limit,
        offset=offset,
    )
    return Page[AgentRunOut](items=[AgentRunOut.model_validate(r) for r in rows], total=total)


@router.get("/{run_id}", response_model=AgentRunOut)
def get_agent_run(run_id: uuid.UUID, actor: Reader, session: ReadSession) -> AgentRunOut:
    row = agent_runs_service.get_agent_run(session, actor, run_id)
    return AgentRunOut.model_validate(row)
