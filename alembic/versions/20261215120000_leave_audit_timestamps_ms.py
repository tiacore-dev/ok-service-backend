"""OK-155: leave audit timestamps written in seconds become milliseconds.

Revision ID: 20261215120000
Revises: 20261214120000

The leave use cases wrote ``created_at`` / ``updated_at`` with ``int(time())``
(Unix seconds) after ``20260804_epoch_milliseconds`` had already moved the
table to milliseconds. Detection is the same as in that migration: a value
below 10^11 is seconds (10^11 ms is March 1973, 10^11 s is year 5138), so no
real millisecond value matches. Only these two audit columns of ``leaves`` are
touched; ``start_date`` / ``end_date`` and other tables are not. Re-running
matches nothing, so the upgrade is idempotent.

Downgrade is a no-op: converted rows cannot be told apart from rows that were
milliseconds already.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261215120000"
down_revision: str | None = "20261214120000"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SECONDS_THRESHOLD = 100_000_000_000


def upgrade() -> None:
    for column in ("created_at", "updated_at"):
        op.get_bind().execute(
            sa.text(
                f'UPDATE leaves SET "{column}" = "{column}" * 1000 '
                f'WHERE "{column}" IS NOT NULL AND "{column}" < :threshold'
            ),
            {"threshold": SECONDS_THRESHOLD},
        )


def downgrade() -> None:
    pass
