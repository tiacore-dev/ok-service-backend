"""Store idempotency keys of shift report create operations.

Revision ID: 20261208120000
Revises: 20261111120000
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "20261208120000"
down_revision = "20261111120000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "shift_report_create_requests",
        sa.Column("idempotency_key", sa.String(length=64), primary_key=True),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "shift_report_ids",
            postgresql.ARRAY(sa.UUID(as_uuid=True)),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.BigInteger(),
            server_default=sa.text("CAST(EXTRACT(EPOCH FROM NOW()) * 1000 AS BIGINT)"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "length(idempotency_key) = 64", name="ck_shift_report_create_requests_key"
        ),
    )


def downgrade() -> None:
    op.drop_table("shift_report_create_requests")
