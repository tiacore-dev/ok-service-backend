"""OK-161: allowance catalog, specification availability, shift snapshots.

Revision ID: 20261212120000
Revises: 20261211120000

Only new tables: existing shifts, details and payroll amounts are untouched,
and legacy night_shift/extreme_conditions flags keep their meaning. API-key
permissions are registered only; no key is granted them.

Downgrade refuses while any shift has an applied allowance: dropping the
snapshots would silently lose fixed payroll amounts and the record of which
rates priced the work lines. Remove them deliberately first if really needed.
"""

from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20261212120000"
down_revision: str | None = "20261211120000"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PERMISSIONS = (
    ("allowances-create", "POST /allowances/add"),
    ("allowances-edit", "PATCH /allowances/{allowance_id}/edit"),
    ("allowances-list", "GET /allowances/all"),
    ("allowances-view", "GET /allowances/{allowance_id}/view"),
    ("allowances-project-edit", "PATCH /allowances/project/{project_id}/edit"),
)

_NOW_MS = sa.text("CAST(EXTRACT(EPOCH FROM NOW()) * 1000 AS BIGINT)")
_TYPES = "type IN ('percentage', 'fixed')"


def _uuid(name: str, *args, **kwargs) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), *args, **kwargs)


def upgrade() -> None:
    op.create_table(
        "allowances",
        _uuid("allowance_id", primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("type", sa.String(20), nullable=False),
        sa.Column("value", sa.Numeric(18, 6), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_at", sa.BigInteger(), server_default=_NOW_MS, nullable=False),
        _uuid("created_by", sa.ForeignKey("users.user_id"), nullable=False),
        sa.Column("updated_at", sa.BigInteger(), nullable=True),
        _uuid("updated_by", sa.ForeignKey("users.user_id"), nullable=True),
        sa.UniqueConstraint("name", name="uq_allowances_name"),
        sa.CheckConstraint(_TYPES, name="ck_allowances_type"),
    )
    op.create_table(
        "project_allowances",
        _uuid(
            "project_id",
            sa.ForeignKey("projects.project_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        _uuid("allowance_id", sa.ForeignKey("allowances.allowance_id"), primary_key=True),
        sa.Column("created_at", sa.BigInteger(), server_default=_NOW_MS, nullable=False),
        _uuid("created_by", sa.ForeignKey("users.user_id"), nullable=False),
    )
    op.create_index(
        "ix_project_allowances_allowance_id", "project_allowances", ["allowance_id"]
    )
    op.create_table(
        "shift_report_allowances",
        _uuid("shift_report_allowance_id", primary_key=True),
        _uuid(
            "shift_report_id",
            sa.ForeignKey("shift_reports.shift_report_id", ondelete="CASCADE"),
            nullable=False,
        ),
        _uuid("allowance_id", sa.ForeignKey("allowances.allowance_id"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("type", sa.String(20), nullable=False),
        sa.Column("value", sa.Numeric(18, 6), nullable=False),
        sa.Column("amount", sa.Numeric(10, 2), nullable=True),
        sa.Column("created_at", sa.BigInteger(), server_default=_NOW_MS, nullable=False),
        _uuid("created_by", sa.ForeignKey("users.user_id"), nullable=False),
        # Also the shift_report_id index (leading column).
        sa.UniqueConstraint(
            "shift_report_id", "allowance_id", name="uq_shift_report_allowances"
        ),
        sa.CheckConstraint(_TYPES, name="ck_shift_report_allowances_type"),
    )
    op.create_index(
        "ix_shift_report_allowances_allowance_id",
        "shift_report_allowances",
        ["allowance_id"],
    )
    for code, description in PERMISSIONS:
        op.execute(
            sa.text(
                "INSERT INTO permission_types (permission_type_id, code, description) "
                "VALUES (:id, :code, :description) ON CONFLICT (code) DO NOTHING"
            ).bindparams(id=uuid4(), code=code, description=description)
        )


def downgrade() -> None:
    applied = op.get_bind().execute(
        sa.text("SELECT count(*) FROM shift_report_allowances")
    ).scalar()
    if applied:
        raise RuntimeError(
            f"{applied} applied shift allowances exist; downgrade would lose "
            "historical payroll data. Export and remove them explicitly first."
        )
    # Grants of these codes go with them (ON DELETE CASCADE).
    for code, _ in PERMISSIONS:
        op.execute(
            sa.text("DELETE FROM permission_types WHERE code = :code").bindparams(code=code)
        )
    op.drop_table("shift_report_allowances")
    op.drop_table("project_allowances")
    op.drop_table("allowances")
