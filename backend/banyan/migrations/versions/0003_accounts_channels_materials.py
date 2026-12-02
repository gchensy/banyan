"""accounts, channels (with the built-in manual channel) and materials

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-02
"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

from banyan.db.types import JSONType, UTCDateTime

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Fixed here (not imported from banyan.models) so this migration never changes meaning.
MANUAL_CHANNEL_ID = uuid.UUID("00000000-0000-7000-8000-000000000001")


def upgrade() -> None:
    op.create_table(
        "accounts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("platform_code", sa.String(length=32), nullable=False),
        sa.Column("handle", sa.String(length=120), nullable=True),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column("avatar_url", sa.String(length=500), nullable=True),
        sa.Column("profile_url", sa.String(length=500), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("positioning", sa.Text(), nullable=False),
        sa.Column("cadence", sa.String(length=200), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("last_verified_at", UTCDateTime(), nullable=True),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.Column("deleted_at", UTCDateTime(), nullable=True),
        sa.CheckConstraint(
            "status IN ('active', 'expiring', 'expired', 'disabled')", name=op.f("ck_accounts_status")
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f("fk_accounts_owner_id_users"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounts")),
    )
    with op.batch_alter_table("accounts", schema=None) as batch_op:
        batch_op.create_index("ix_accounts_owner_id_created_at", ["owner_id", "created_at"], unique=False)
        batch_op.create_index(
            "uq_accounts_owner_platform_default",
            ["owner_id", "platform_code"],
            unique=True,
            sqlite_where=sa.text("is_default AND deleted_at IS NULL"),
            postgresql_where=sa.text("is_default AND deleted_at IS NULL"),
        )
        batch_op.create_index(
            "uq_accounts_owner_platform_handle",
            ["owner_id", "platform_code", "handle"],
            unique=True,
            sqlite_where=sa.text("deleted_at IS NULL"),
            postgresql_where=sa.text("deleted_at IS NULL"),
        )

    op.create_table(
        "channels",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("is_shared", sa.Boolean(), nullable=False),
        sa.Column("config_public", JSONType, nullable=False),
        sa.Column("config_enc", sa.Text(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("health_status", sa.String(length=16), nullable=False),
        sa.Column("health_checked_at", UTCDateTime(), nullable=True),
        sa.Column("health_error", sa.Text(), nullable=True),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.CheckConstraint(
            "health_status IN ('ok', 'degraded', 'down', 'unknown')", name=op.f("ck_channels_health_status")
        ),
        sa.CheckConstraint("kind IN ('manual', 'extension', 'mcp', 'api')", name=op.f("ck_channels_kind")),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f("fk_channels_owner_id_users"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_channels")),
    )
    # The built-in manual channel: always available, shared, never deleted (docs/03 §4.B).
    channels = sa.table(
        "channels",
        sa.column("id", sa.Uuid()),
        sa.column("owner_id", sa.Uuid()),
        sa.column("name", sa.String()),
        sa.column("kind", sa.String()),
        sa.column("is_shared", sa.Boolean()),
        sa.column("config_public", JSONType),
        sa.column("enabled", sa.Boolean()),
        sa.column("health_status", sa.String()),
        sa.column("created_at", UTCDateTime()),
        sa.column("updated_at", UTCDateTime()),
    )
    now = datetime.now(UTC)
    op.bulk_insert(
        channels,
        [
            {
                "id": MANUAL_CHANNEL_ID,
                "owner_id": None,
                "name": "Manual",
                "kind": "manual",
                "is_shared": True,
                "config_public": {},
                "enabled": True,
                "health_status": "ok",
                "created_at": now,
                "updated_at": now,
            }
        ],
    )
    op.create_table(
        "materials",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("file_path", sa.String(length=300), nullable=True),
        sa.Column("mime", sa.String(length=100), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("duration_s", sa.Integer(), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("tags", JSONType, nullable=False),
        sa.Column("license", sa.String(length=16), nullable=False),
        sa.Column("license_expires_on", sa.Date(), nullable=True),
        sa.Column("source_url", sa.String(length=500), nullable=True),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("deleted_at", UTCDateTime(), nullable=True),
        sa.CheckConstraint(
            "kind IN ('image', 'video', 'audio', 'document', 'template', 'hook', 'tagset', 'note')",
            name=op.f("ck_materials_kind"),
        ),
        sa.CheckConstraint(
            "license IN ('original', 'licensed', 'cc0', 'unknown')", name=op.f("ck_materials_license")
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f("fk_materials_owner_id_users"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_materials")),
    )
    with op.batch_alter_table("materials", schema=None) as batch_op:
        batch_op.create_index("ix_materials_owner_id_created_at", ["owner_id", "created_at"], unique=False)
        batch_op.create_index(
            "uq_materials_owner_sha256",
            ["owner_id", "sha256"],
            unique=True,
            sqlite_where=sa.text("deleted_at IS NULL"),
            postgresql_where=sa.text("deleted_at IS NULL"),
        )

    op.create_table(
        "account_channels",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("channel_id", sa.Uuid(), nullable=False),
        sa.Column("remote_account_id", sa.String(length=200), nullable=True),
        sa.Column("capabilities", JSONType, nullable=False),
        sa.Column("is_default_publish", sa.Boolean(), nullable=False),
        sa.Column("is_default_collect", sa.Boolean(), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_account_channels_account_id_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["channels.id"],
            name=op.f("fk_account_channels_channel_id_channels"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_account_channels")),
        sa.UniqueConstraint(
            "channel_id", "remote_account_id", name=op.f("uq_account_channels_channel_id_remote_account_id")
        ),
    )
    with op.batch_alter_table("account_channels", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_account_channels_account_id"), ["account_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("account_channels", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_account_channels_account_id"))

    op.drop_table("account_channels")
    with op.batch_alter_table("materials", schema=None) as batch_op:
        batch_op.drop_index(
            "uq_materials_owner_sha256",
            sqlite_where=sa.text("deleted_at IS NULL"),
            postgresql_where=sa.text("deleted_at IS NULL"),
        )
        batch_op.drop_index("ix_materials_owner_id_created_at")

    op.drop_table("materials")
    op.drop_table("channels")
    with op.batch_alter_table("accounts", schema=None) as batch_op:
        batch_op.drop_index(
            "uq_accounts_owner_platform_handle",
            sqlite_where=sa.text("deleted_at IS NULL"),
            postgresql_where=sa.text("deleted_at IS NULL"),
        )
        batch_op.drop_index(
            "uq_accounts_owner_platform_default",
            sqlite_where=sa.text("is_default AND deleted_at IS NULL"),
            postgresql_where=sa.text("is_default AND deleted_at IS NULL"),
        )
        batch_op.drop_index("ix_accounts_owner_id_created_at")

    op.drop_table("accounts")
