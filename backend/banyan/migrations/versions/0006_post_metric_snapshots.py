"""post metric snapshots

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from banyan.db.types import JSONType, UTCDateTime

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "post_metric_snapshots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("window_kind", sa.String(length=8), nullable=False),
        sa.Column("captured_at", UTCDateTime(), nullable=False),
        sa.Column("views", sa.BigInteger(), nullable=True),
        sa.Column("likes", sa.BigInteger(), nullable=True),
        sa.Column("comments", sa.BigInteger(), nullable=True),
        sa.Column("shares", sa.BigInteger(), nullable=True),
        sa.Column("saves", sa.BigInteger(), nullable=True),
        sa.Column("source", sa.String(length=8), nullable=False),
        sa.Column("raw", JSONType, nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.CheckConstraint(
            "source IN ('api', 'mcp', 'import', 'manual')", name=op.f("ck_post_metric_snapshots_source")
        ),
        sa.CheckConstraint(
            "window_kind IN ('d1', 'd7', 'd30', 'custom')", name=op.f("ck_post_metric_snapshots_window_kind")
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_post_metric_snapshots_created_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["target_id"],
            ["publish_targets.id"],
            name=op.f("fk_post_metric_snapshots_target_id_publish_targets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_post_metric_snapshots")),
    )
    with op.batch_alter_table("post_metric_snapshots", schema=None) as batch_op:
        batch_op.create_index(
            "ix_post_metric_snapshots_target_window_captured",
            ["target_id", "window_kind", "captured_at"],
            unique=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("post_metric_snapshots", schema=None) as batch_op:
        batch_op.drop_index("ix_post_metric_snapshots_target_window_captured")

    op.drop_table("post_metric_snapshots")
