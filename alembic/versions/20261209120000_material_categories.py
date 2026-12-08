"""Add hierarchical material categories and the optional material category.

Revision ID: 20261209120000
Revises: 20261208120000

Existing materials keep ``category_id = NULL`` (uncategorized). Foreign keys
have no ``ON DELETE``: deleting a referenced category is rejected, never
cascaded. API-key permissions are registered only; no key is granted them.
Downgrade drops the categories and every material's category assignment.
"""

from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20261209120000"
down_revision: str | None = "20261208120000"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PERMISSIONS = (
    ("material-categories-create", "POST /material_categories/add"),
    (
        "material-categories-delete-hard",
        "DELETE /material_categories/{material_category_id}/delete/hard",
    ),
    (
        "material-categories-delete-soft",
        "PATCH /material_categories/{material_category_id}/delete/soft",
    ),
    ("material-categories-edit", "PATCH /material_categories/{material_category_id}/edit"),
    ("material-categories-list", "GET /material_categories/all"),
    ("material-categories-view", "GET /material_categories/{material_category_id}/view"),
)


def upgrade() -> None:
    op.create_table(
        "material_categories",
        sa.Column("material_category_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column(
            "created_at",
            sa.BigInteger(),
            server_default=sa.text("CAST(EXTRACT(EPOCH FROM NOW()) * 1000 AS BIGINT)"),
            nullable=False,
        ),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.user_id", name="fk_material_categories_created_by"),
            nullable=False,
        ),
        sa.Column("deleted", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column(
            "parent_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "material_categories.material_category_id",
                name="fk_material_categories_parent_id",
            ),
            nullable=True,
        ),
    )
    op.create_index("ix_material_categories_parent_id", "material_categories", ["parent_id"])
    op.add_column(
        "materials",
        sa.Column("category_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_materials_category_id",
        "materials",
        "material_categories",
        ["category_id"],
        ["material_category_id"],
    )
    op.create_index("ix_materials_category_id", "materials", ["category_id"])
    for code, description in PERMISSIONS:
        op.execute(
            sa.text(
                "INSERT INTO permission_types (permission_type_id, code, description) "
                "VALUES (:id, :code, :description) ON CONFLICT (code) DO NOTHING"
            ).bindparams(id=uuid4(), code=code, description=description)
        )


def downgrade() -> None:
    for code, _ in PERMISSIONS:
        op.execute(
            sa.text("DELETE FROM permission_types WHERE code = :code").bindparams(code=code)
        )
    op.drop_index("ix_materials_category_id", table_name="materials")
    op.drop_constraint("fk_materials_category_id", "materials", type_="foreignkey")
    op.drop_column("materials", "category_id")
    op.drop_index("ix_material_categories_parent_id", table_name="material_categories")
    op.drop_table("material_categories")
