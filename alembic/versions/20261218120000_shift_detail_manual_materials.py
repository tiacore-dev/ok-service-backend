"""OK-178: shift_report_details.manual_materials — consumption entered by hand.

Revision ID: 20261218120000
Revises: 20261217120000

Adds ``shift_report_details.manual_materials boolean NOT NULL DEFAULT false``.
Existing details get ``false`` (no table rewrite on PostgreSQL 11+), so their
norm-based consumption keeps syncing on edit exactly as before. Only details
created by ``POST /shift_reports/import`` get ``true``.

Downgrade drops the column: imported details then behave as norm-based again,
and their next edit would regenerate consumption from norms.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261218120000"
down_revision: str | None = "20261217120000"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "shift_report_details",
        sa.Column(
            "manual_materials", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )


def downgrade() -> None:
    op.drop_column("shift_report_details", "manual_materials")
