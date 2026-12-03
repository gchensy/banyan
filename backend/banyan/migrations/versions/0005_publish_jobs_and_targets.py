"""publish jobs and their targets

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from banyan.db.types import JSONType, UTCDateTime

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "publish_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("scheduled_at", UTCDateTime(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=200), nullable=True),
        sa.Column("request_sha256", sa.String(length=64), nullable=True),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("completed_at", UTCDateTime(), nullable=True),
        sa.CheckConstraint(
            "status IN ('scheduled', 'active', 'done', 'failed', 'cancelled')",
            name=op.f("ck_publish_jobs_status"),
        ),
        sa.ForeignKeyConstraint(
            ["content_id"],
            ["contents.id"],
            name=op.f("fk_publish_jobs_content_id_contents"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_publish_jobs_created_by_users"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_publish_jobs")),
        sa.UniqueConstraint(
            "created_by", "idempotency_key", name=op.f("uq_publish_jobs_created_by_idempotency_key")
        ),
    )
    with op.batch_alter_table("publish_jobs", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_publish_jobs_content_id"), ["content_id"], unique=False)
        batch_op.create_index(
            "ix_publish_jobs_created_by_created_at", ["created_by", "created_at"], unique=False
        )

    op.create_table(
        "publish_targets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("variant_id", sa.Uuid(), nullable=False),
        sa.Column("variant_version", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("channel_id", sa.Uuid(), nullable=True),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("handle", sa.String(length=200), nullable=True),
        sa.Column("filled_url", sa.String(length=1000), nullable=True),
        sa.Column("post_url", sa.String(length=1000), nullable=True),
        sa.Column("external_id", sa.String(length=200), nullable=True),
        sa.Column("scheduled_at", UTCDateTime(), nullable=True),
        sa.Column("auto_submit", sa.Boolean(), nullable=False),
        sa.Column("payload", JSONType, nullable=True),
        sa.Column("payload_sha256", sa.String(length=64), nullable=True),
        sa.Column("confirmed_by", sa.Uuid(), nullable=True),
        sa.Column("confirmed_at", UTCDateTime(), nullable=True),
        sa.Column("confirmed_via", sa.String(length=8), nullable=True),
        sa.Column("published_at", UTCDateTime(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("logs", JSONType, nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.CheckConstraint(
            "confirmed_via IN ('ui', 'api', 'mcp')", name=op.f("ck_publish_targets_confirmed_via")
        ),
        sa.CheckConstraint(
            "state IN ('pending', 'validating', 'filling', 'ready', 'awaiting_manual', 'submitting', "
            "'unknown', 'success', 'failed', 'cancelled')",
            name=op.f("ck_publish_targets_state"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_publish_targets_account_id_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["channels.id"],
            name=op.f("fk_publish_targets_channel_id_channels"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["confirmed_by"],
            ["users.id"],
            name=op.f("fk_publish_targets_confirmed_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["publish_jobs.id"],
            name=op.f("fk_publish_targets_job_id_publish_jobs"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["variant_id"],
            ["content_variants.id"],
            name=op.f("fk_publish_targets_variant_id_content_variants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_publish_targets")),
        sa.UniqueConstraint(
            "job_id", "variant_id", "account_id", name=op.f("uq_publish_targets_job_id_variant_id_account_id")
        ),
    )
    with op.batch_alter_table("publish_targets", schema=None) as batch_op:
        batch_op.create_index(
            "ix_publish_targets_account_id_payload_sha256", ["account_id", "payload_sha256"], unique=False
        )
        batch_op.create_index(
            "ix_publish_targets_account_id_published_at", ["account_id", "published_at"], unique=False
        )
        batch_op.create_index("ix_publish_targets_state", ["state"], unique=False)
        batch_op.create_index(batch_op.f("ix_publish_targets_variant_id"), ["variant_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("publish_targets", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_publish_targets_variant_id"))
        batch_op.drop_index("ix_publish_targets_state")
        batch_op.drop_index("ix_publish_targets_account_id_published_at")
        batch_op.drop_index("ix_publish_targets_account_id_payload_sha256")

    op.drop_table("publish_targets")
    with op.batch_alter_table("publish_jobs", schema=None) as batch_op:
        batch_op.drop_index("ix_publish_jobs_created_by_created_at")
        batch_op.drop_index(batch_op.f("ix_publish_jobs_content_id"))

    op.drop_table("publish_jobs")
