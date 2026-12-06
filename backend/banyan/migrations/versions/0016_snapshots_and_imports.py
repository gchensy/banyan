"""account_snapshots, metric_imports, and post_metric_snapshots.import_id (docs/03 §4.B & §4.D)

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from banyan.db.types import JSONType, UTCDateTime

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "metric_imports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("platform_code", sa.String(length=32), nullable=True),
        sa.Column("account_id", sa.Uuid(), nullable=True),
        sa.Column("mapping", JSONType, nullable=False),
        sa.Column("rows_total", sa.Integer(), nullable=False),
        sa.Column("rows_created", sa.Integer(), nullable=False),
        sa.Column("rows_updated", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("committed_at", UTCDateTime(), nullable=True),
        sa.Column("rolled_back_at", UTCDateTime(), nullable=True),
        sa.CheckConstraint(
            "kind IN ('account_snapshots', 'post_metrics')", name=op.f("ck_metric_imports_kind")
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'previewed', 'committed', 'failed', 'rolled_back')",
            name=op.f("ck_metric_imports_status"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_metric_imports_account_id_accounts"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_metric_imports_owner_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_metric_imports")),
    )
    with op.batch_alter_table("metric_imports", schema=None) as batch_op:
        batch_op.create_index("ix_metric_imports_account_id", ["account_id"], unique=False)
        batch_op.create_index(
            "ix_metric_imports_owner_id_created_at", ["owner_id", "created_at"], unique=False
        )

    op.create_table(
        "account_snapshots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("captured_on", sa.Date(), nullable=False),
        sa.Column("followers", sa.BigInteger(), nullable=True),
        sa.Column("following", sa.BigInteger(), nullable=True),
        sa.Column("posts_count", sa.BigInteger(), nullable=True),
        sa.Column("likes_total", sa.BigInteger(), nullable=True),
        sa.Column("reads_total", sa.BigInteger(), nullable=True),
        sa.Column("collects_total", sa.BigInteger(), nullable=True),
        sa.Column("source", sa.String(length=8), nullable=False),
        sa.Column("raw", JSONType, nullable=False),
        sa.Column("import_id", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.CheckConstraint(
            "source IN ('api', 'mcp', 'import', 'manual')", name=op.f("ck_account_snapshots_source")
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_account_snapshots_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_account_snapshots_created_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["import_id"],
            ["metric_imports.id"],
            name=op.f("fk_account_snapshots_import_id_metric_imports"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_account_snapshots")),
        sa.UniqueConstraint(
            "account_id",
            "captured_on",
            "source",
            name=op.f("uq_account_snapshots_account_id_captured_on_source"),
        ),
    )
    with op.batch_alter_table("account_snapshots", schema=None) as batch_op:
        batch_op.create_index(
            "ix_account_snapshots_account_id_captured_on", ["account_id", "captured_on"], unique=False
        )
        batch_op.create_index("ix_account_snapshots_import_id", ["import_id"], unique=False)

    with op.batch_alter_table("post_metric_snapshots", schema=None) as batch_op:
        batch_op.add_column(sa.Column("import_id", sa.Uuid(), nullable=True))
        batch_op.create_foreign_key(
            batch_op.f("fk_post_metric_snapshots_import_id_metric_imports"),
            "metric_imports",
            ["import_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index("ix_post_metric_snapshots_import_id", ["import_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("post_metric_snapshots", schema=None) as batch_op:
        batch_op.drop_index("ix_post_metric_snapshots_import_id")
        batch_op.drop_constraint(
            batch_op.f("fk_post_metric_snapshots_import_id_metric_imports"), type_="foreignkey"
        )
        batch_op.drop_column("import_id")

    with op.batch_alter_table("account_snapshots", schema=None) as batch_op:
        batch_op.drop_index("ix_account_snapshots_import_id")
        batch_op.drop_index("ix_account_snapshots_account_id_captured_on")
    op.drop_table("account_snapshots")

    with op.batch_alter_table("metric_imports", schema=None) as batch_op:
        batch_op.drop_index("ix_metric_imports_owner_id_created_at")
        batch_op.drop_index("ix_metric_imports_account_id")
    op.drop_table("metric_imports")
