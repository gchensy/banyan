"""scheduling & calendar indexes on publish_targets.scheduled_at and ideas.scheduled_for

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-04
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("publish_targets", schema=None) as batch_op:
        batch_op.create_index("ix_publish_targets_scheduled_at", ["scheduled_at"], unique=False)
    with op.batch_alter_table("ideas", schema=None) as batch_op:
        batch_op.create_index("ix_ideas_owner_id_scheduled_for", ["owner_id", "scheduled_for"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("ideas", schema=None) as batch_op:
        batch_op.drop_index("ix_ideas_owner_id_scheduled_for")
    with op.batch_alter_table("publish_targets", schema=None) as batch_op:
        batch_op.drop_index("ix_publish_targets_scheduled_at")
