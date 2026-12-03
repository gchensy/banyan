"""extension tasks: prefills waiting for the browser extension (docs/05 §5.2)

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from banyan.db.types import JSONType, UTCDateTime

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "extension_tasks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("channel_id", sa.Uuid(), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("platform_code", sa.String(length=32), nullable=False),
        sa.Column("payload", JSONType, nullable=False),
        sa.Column("unfilled", JSONType, nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("post_url", sa.String(length=1000), nullable=True),
        sa.Column("claimed_at", UTCDateTime(), nullable=True),
        sa.Column("finished_at", UTCDateTime(), nullable=True),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.CheckConstraint(
            "state IN ('queued', 'claimed', 'filled', 'failed', 'published', 'cancelled')",
            name=op.f("ck_extension_tasks_state"),
        ),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["channels.id"],
            name=op.f("fk_extension_tasks_channel_id_channels"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["target_id"],
            ["publish_targets.id"],
            name=op.f("fk_extension_tasks_target_id_publish_targets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_extension_tasks")),
    )
    with op.batch_alter_table("extension_tasks", schema=None) as batch_op:
        batch_op.create_index("ix_extension_tasks_channel_state", ["channel_id", "state"], unique=False)
        batch_op.create_index(batch_op.f("ix_extension_tasks_target_id"), ["target_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("extension_tasks", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_extension_tasks_target_id"))
        batch_op.drop_index("ix_extension_tasks_channel_state")

    op.drop_table("extension_tasks")
