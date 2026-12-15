"""OK-162: employee allowance periods and snapshot provenance.

Revision ID: 20261213120000
Revises: 20261212120000

Adds ``employee_allowances`` and ``shift_report_allowances.source``. Existing
snapshots become ``manual`` through the column default; their names, rates and
amounts are untouched and nothing is applied to historical shifts. API-key
permissions are registered only; no key is granted them.

Downgrade refuses while any assignment exists (history of who was entitled to
what) or any snapshot is marked ``automatic`` (its provenance would be lost).
Snapshots themselves and their payroll amounts are never dropped here.
"""

from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20261213120000"
down_revision: str | None = "20261212120000"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PERMISSIONS = (
    ("employee-allowances-create", "POST /employee_allowances/add"),
    ("employee-allowances-view", "GET /employee_allowances/{employee_allowance_id}/view"),
    ("employee-allowances-edit", "PATCH /employee_allowances/{employee_allowance_id}/edit"),
    ("employee-allowances-cancel", "PATCH /employee_allowances/{employee_allowance_id}/cancel"),
    ("employee-allowances-list", "GET /employee_allowances/all"),
)

_NOW_MS = sa.text("CAST(EXTRACT(EPOCH FROM NOW()) * 1000 AS BIGINT)")


def _uuid(name: str, *args, **kwargs) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), *args, **kwargs)


def upgrade() -> None:
    op.create_table(
        "employee_allowances",
        _uuid("employee_allowance_id", primary_key=True),
        _uuid("user_id", sa.ForeignKey("users.user_id"), nullable=False),
        _uuid("allowance_id", sa.ForeignKey("allowances.allowance_id"), nullable=False),
        sa.Column("start_date", sa.BigInteger(), nullable=False),
        sa.Column("end_date", sa.BigInteger(), nullable=False),
        sa.Column("cancelled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("cancelled_at", sa.BigInteger(), nullable=True),
        _uuid("cancelled_by", sa.ForeignKey("users.user_id"), nullable=True),
        sa.Column("created_at", sa.BigInteger(), server_default=_NOW_MS, nullable=False),
        _uuid("created_by", sa.ForeignKey("users.user_id"), nullable=False),
        sa.Column("updated_at", sa.BigInteger(), nullable=True),
        _uuid("updated_by", sa.ForeignKey("users.user_id"), nullable=True),
        sa.CheckConstraint("start_date <= end_date", name="ck_employee_allowances_period"),
    )
    # Shift creation: employee + day; also the user filter of the list.
    op.create_index(
        "ix_employee_allowances_user_period",
        "employee_allowances",
        ["user_id", "start_date", "end_date"],
    )
    op.create_index(
        "ix_employee_allowances_allowance_id", "employee_allowances", ["allowance_id"]
    )
    op.add_column(
        "shift_report_allowances",
        sa.Column("source", sa.String(10), server_default="manual", nullable=False),
    )
    op.create_check_constraint(
        "ck_shift_report_allowances_source",
        "shift_report_allowances",
        "source IN ('manual', 'automatic')",
    )
    for code, description in PERMISSIONS:
        op.execute(
            sa.text(
                "INSERT INTO permission_types (permission_type_id, code, description) "
                "VALUES (:id, :code, :description) ON CONFLICT (code) DO NOTHING"
            ).bindparams(id=uuid4(), code=code, description=description)
        )


def downgrade() -> None:
    bind = op.get_bind()
    assignments = bind.execute(sa.text("SELECT count(*) FROM employee_allowances")).scalar()
    automatic = bind.execute(
        sa.text("SELECT count(*) FROM shift_report_allowances WHERE source = 'automatic'")
    ).scalar()
    if assignments or automatic:
        raise RuntimeError(
            f"{assignments} employee allowance periods and {automatic} automatic "
            "shift allowances exist; downgrade would lose assignment history and "
            "provenance. Export and remove them explicitly first."
        )
    # Grants of these codes go with them (ON DELETE CASCADE).
    for code, _ in PERMISSIONS:
        op.execute(
            sa.text("DELETE FROM permission_types WHERE code = :code").bindparams(code=code)
        )
    op.drop_constraint(
        "ck_shift_report_allowances_source", "shift_report_allowances", type_="check"
    )
    op.drop_column("shift_report_allowances", "source")
    op.drop_table("employee_allowances")
