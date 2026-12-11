"""OK-182: allowances.is_default — selectable on every specification.

Revision ID: 20261216120000
Revises: 20261215120000

Adds ``allowances.is_default boolean NOT NULL DEFAULT false``. Existing rows
get ``false`` from the server default (PostgreSQL 11+ adds it without a table
rewrite), so availability of existing allowances does not change.
``project_allowances`` and shift snapshots are not touched.

Downgrade drops the column; explicit links stay, defaults lose global availability.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261216120000"
down_revision: str | None = "20261215120000"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "allowances",
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("allowances", "is_default")
