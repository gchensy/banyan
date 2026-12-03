"""contents, platform variants, attached media and the validation word lists

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from banyan.db.types import JSONType, UTCDateTime

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "contents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("summary", sa.String(length=500), nullable=False),
        sa.Column("body_md", sa.Text(), nullable=False),
        sa.Column("content_type", sa.String(length=16), nullable=False),
        sa.Column("topics", JSONType, nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("source_ref", sa.String(length=500), nullable=True),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.Column("published_at", UTCDateTime(), nullable=True),
        sa.Column("deleted_at", UTCDateTime(), nullable=True),
        sa.CheckConstraint(
            "content_type IN ('dynamic', 'article', 'video')", name=op.f("ck_contents_content_type")
        ),
        sa.CheckConstraint("status IN ('draft', 'published', 'archived')", name=op.f("ck_contents_status")),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f("fk_contents_owner_id_users"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_contents")),
    )
    with op.batch_alter_table("contents", schema=None) as batch_op:
        batch_op.create_index("ix_contents_owner_id_created_at", ["owner_id", "created_at"], unique=False)
        batch_op.create_index("ix_contents_owner_id_updated_at", ["owner_id", "updated_at"], unique=False)

    op.create_table(
        "wordlist_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("list", sa.String(length=16), nullable=False),
        sa.Column("term", sa.String(length=100), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.CheckConstraint("list IN ('sensitive', 'commercial')", name=op.f("ck_wordlist_entries_list")),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f("fk_wordlist_entries_owner_id_users"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_wordlist_entries")),
        sa.UniqueConstraint("owner_id", "list", "term", name=op.f("uq_wordlist_entries_owner_id_list_term")),
    )
    op.create_table(
        "content_variants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("platform_code", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("tags", JSONType, nullable=False),
        sa.Column("extra", JSONType, nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("validation", JSONType, nullable=True),
        sa.Column("validation_ok", sa.Boolean(), nullable=False),
        sa.Column("word_count", JSONType, nullable=False),
        sa.Column("agent_modified_at", UTCDateTime(), nullable=True),
        sa.Column("approved_by", sa.Uuid(), nullable=True),
        sa.Column("approved_at", UTCDateTime(), nullable=True),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('empty', 'draft', 'valid', 'approved')", name=op.f("ck_content_variants_status")
        ),
        sa.ForeignKeyConstraint(
            ["approved_by"],
            ["users.id"],
            name=op.f("fk_content_variants_approved_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["content_id"],
            ["contents.id"],
            name=op.f("fk_content_variants_content_id_contents"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_content_variants")),
        sa.UniqueConstraint(
            "content_id", "platform_code", name=op.f("uq_content_variants_content_id_platform_code")
        ),
    )
    with op.batch_alter_table("content_variants", schema=None) as batch_op:
        batch_op.create_index("ix_content_variants_validation_ok", ["validation_ok"], unique=False)

    op.create_table(
        "variant_media",
        sa.Column("variant_id", sa.Uuid(), nullable=False),
        sa.Column("material_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.CheckConstraint("role IN ('cover', 'inline', 'video')", name=op.f("ck_variant_media_role")),
        sa.ForeignKeyConstraint(
            ["material_id"],
            ["materials.id"],
            name=op.f("fk_variant_media_material_id_materials"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["variant_id"],
            ["content_variants.id"],
            name=op.f("fk_variant_media_variant_id_content_variants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("variant_id", "material_id", "position", name=op.f("pk_variant_media")),
    )
    with op.batch_alter_table("variant_media", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_variant_media_material_id"), ["material_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("variant_media", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_variant_media_material_id"))

    op.drop_table("variant_media")
    with op.batch_alter_table("content_variants", schema=None) as batch_op:
        batch_op.drop_index("ix_content_variants_validation_ok")

    op.drop_table("content_variants")
    op.drop_table("wordlist_entries")
    with op.batch_alter_table("contents", schema=None) as batch_op:
        batch_op.drop_index("ix_contents_owner_id_updated_at")
        batch_op.drop_index("ix_contents_owner_id_created_at")

    op.drop_table("contents")
