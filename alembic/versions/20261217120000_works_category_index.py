"""OK-174: index on works.category for the catalog category filter.

Revision ID: 20261217120000
Revises: 20261216120000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261217120000"
down_revision: str | None = "20261216120000"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_works_category", "works", ["category"])


def downgrade() -> None:
    op.drop_index("ix_works_category", table_name="works")
