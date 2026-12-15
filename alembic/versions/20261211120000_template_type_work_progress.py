"""Тип шаблона work_progress (OK-163) без изменения существующих записей.

Revision ID: 20261211120000
Revises: 20261210120000
"""

from sqlalchemy import text

from alembic import op

revision = "20261211120000"
down_revision = "20261210120000"
branch_labels = None
depends_on = None

PREVIOUS_VALUES = (
    "work_types",
    "shift_report",
    "shift_report_list",
    "payroll",
    "object_report",
)


def upgrade() -> None:
    # ADD VALUE cannot run inside a transaction block on PostgreSQL < 12.
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE template_types ADD VALUE IF NOT EXISTS 'work_progress'")


def downgrade() -> None:
    # PostgreSQL cannot drop an enum value: the type is rebuilt without it.
    # Templates of the new type and their S3 files are never deleted here.
    count = (
        op.get_bind()
        .execute(
            text(
                "SELECT count(*) FROM templates "
                "WHERE template_type::text = 'work_progress'"
            )
        )
        .scalar_one()
    )
    if count:
        raise RuntimeError(
            f"Downgrade refused: {count} template(s) of type work_progress exist. "
            "Delete them through the API (it also removes their S3 files) first."
        )
    values = ", ".join(f"'{value}'" for value in PREVIOUS_VALUES)
    op.execute("ALTER TYPE template_types RENAME TO template_types_old")
    op.execute(f"CREATE TYPE template_types AS ENUM ({values})")
    op.execute(
        "ALTER TABLE templates ALTER COLUMN template_type TYPE template_types "
        "USING template_type::text::template_types"
    )
    op.execute("DROP TYPE template_types_old")
