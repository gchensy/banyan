"""account_credentials table (docs/03 §4.B, docs/11 §1 & §4)

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from banyan.db.types import JSONType, UTCDateTime

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "account_credentials",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("secret_enc", sa.Text(), nullable=False),
        sa.Column("meta", JSONType, nullable=False),
        sa.Column("expires_at", UTCDateTime(), nullable=True),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("rotated_at", UTCDateTime(), nullable=True),
        sa.CheckConstraint("kind IN ('api_token', 'oauth')", name=op.f("ck_account_credentials_kind")),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_account_credentials_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_account_credentials")),
    )
    with op.batch_alter_table("account_credentials", schema=None) as batch_op:
        batch_op.create_index("ix_account_credentials_account_id", ["account_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("account_credentials", schema=None) as batch_op:
        batch_op.drop_index("ix_account_credentials_account_id")
    op.drop_table("account_credentials")
