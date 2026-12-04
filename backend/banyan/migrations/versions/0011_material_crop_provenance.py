"""material crop provenance columns (source_material_id, crop_meta)

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from banyan.db.types import JSONType

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("materials", schema=None) as batch_op:
        batch_op.add_column(sa.Column("source_material_id", sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column("crop_meta", JSONType, nullable=True))
        batch_op.create_foreign_key(
            batch_op.f("fk_materials_source_material_id_materials"),
            "materials",
            ["source_material_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index("ix_materials_source_material_id", ["source_material_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("materials", schema=None) as batch_op:
        batch_op.drop_index("ix_materials_source_material_id")
        batch_op.drop_constraint(batch_op.f("fk_materials_source_material_id_materials"), type_="foreignkey")
        batch_op.drop_column("crop_meta")
        batch_op.drop_column("source_material_id")
