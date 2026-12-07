"""agent_runs table for MCP and agent tool invocation traces (docs/03 §4.F, §6, docs/08 §8)

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from banyan.db.types import JSONType, UTCDateTime

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Deliberately NO foreign keys on token_id / owner_id (docs/03 §6): agent_runs rows are never
    # cascade-deleted when tokens or users change.
    op.create_table(
        "agent_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("token_id", sa.Uuid(), nullable=True),
        sa.Column("owner_id", sa.Uuid(), nullable=True),
        sa.Column("mcp_session_id", sa.String(length=128), nullable=True),
        sa.Column("tool", sa.String(length=128), nullable=False),
        sa.Column("arguments", JSONType, nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("result_summary", sa.Text(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.CheckConstraint("status IN ('ok', 'error', 'denied')", name=op.f("ck_agent_runs_status")),
        sa.CheckConstraint("duration_ms >= 0", name=op.f("ck_agent_runs_duration_ms")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_runs")),
    )
    with op.batch_alter_table("agent_runs", schema=None) as batch_op:
        batch_op.create_index("ix_agent_runs_created_at", ["created_at"], unique=False)
        batch_op.create_index("ix_agent_runs_token_id_created_at", ["token_id", "created_at"], unique=False)
        batch_op.create_index("ix_agent_runs_owner_id_created_at", ["owner_id", "created_at"], unique=False)
        batch_op.create_index("ix_agent_runs_tool_created_at", ["tool", "created_at"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("agent_runs", schema=None) as batch_op:
        batch_op.drop_index("ix_agent_runs_tool_created_at")
        batch_op.drop_index("ix_agent_runs_owner_id_created_at")
        batch_op.drop_index("ix_agent_runs_token_id_created_at")
        batch_op.drop_index("ix_agent_runs_created_at")
    op.drop_table("agent_runs")
