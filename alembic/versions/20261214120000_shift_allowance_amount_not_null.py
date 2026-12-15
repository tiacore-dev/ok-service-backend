"""OK-161/162: every shift allowance snapshot carries its money.

Revision ID: 20261214120000
Revises: 20261213120000

Percentage and fixed allowances are both shift-level money in
``shift_report_allowances.amount``, so the column becomes NOT NULL.

Assumption: the intermediate model (percentage snapshots with ``amount IS
NULL``, their percentage priced into the work lines) was never used, so no
such rows exist. The upgrade checks this and refuses if any are found: it never
deletes or rewrites them, they need a decision first. Legacy ``night_shift`` /
``extreme_conditions`` shifts live in other tables and are not touched.

Downgrade only drops NOT NULL; no data changes.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261214120000"
down_revision: str | None = "20261213120000"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    rows = op.get_bind().execute(
        sa.text(
            "SELECT type, count(*), count(DISTINCT shift_report_id)"
            " FROM shift_report_allowances WHERE amount IS NULL GROUP BY type ORDER BY type"
        )
    ).all()
    if rows:
        found = ", ".join(f"{t}: {n} snapshots in {s} shifts" for t, n, s in rows)
        raise RuntimeError(
            f"shift_report_allowances has snapshots without amount ({found}). "
            "They come from the unused intermediate allowance model and are not "
            "converted or deleted automatically; resolve them explicitly first."
        )
    op.alter_column("shift_report_allowances", "amount", nullable=False)


def downgrade() -> None:
    op.alter_column("shift_report_allowances", "amount", nullable=True)
