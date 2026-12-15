"""Add the administrative mailing journal (OK-157).

Revision ID: 20261210120000
Revises: 20261209120000

Creates ``notification_mailings`` and a nullable ``notifications.mailing_id``.
Backfill: each historical notification produced by ``POST /notifications/admin/bulk``
is recognised by ``notification_type = 'admin.bulk'`` together with the
``admin-bulk:`` idempotency-key prefix; only that use case writes either value.
Each such notification was exactly one bulk operation, so it becomes one
mailing with ``mailing_id = notification_id``, its own author (``created_by``,
NULL if the author was hard-deleted; nothing is invented), content and time.
All other notifications keep ``mailing_id = NULL``. Read counters are not
stored. API-key permissions are registered only; no key is granted them.
Downgrade drops the journal; notifications, recipients, read timestamps and
push deliveries are untouched.
"""

from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20261210120000"
down_revision: str | None = "20261209120000"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PERMISSIONS = (
    ("notifications-admin-mailings-list", "GET /notifications/admin/mailings"),
    ("notifications-admin-mailings-view", "GET /notifications/admin/mailings/{mailing_id}"),
    (
        "notifications-admin-mailings-recipients",
        "GET /notifications/admin/mailings/{mailing_id}/recipients",
    ),
)

MANUAL_BULK = "notification_type = 'admin.bulk' AND idempotency_key LIKE 'admin-bulk:%'"


def upgrade() -> None:
    op.create_table(
        "notification_mailings",
        sa.Column("mailing_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("notification_type", sa.String(100), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.user_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
    )
    op.create_index(
        "ix_notification_mailings_created_at_id",
        "notification_mailings",
        ["created_at", "mailing_id"],
    )
    op.add_column(
        "notifications",
        sa.Column("mailing_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "notifications_mailing_id_fkey",
        "notifications",
        "notification_mailings",
        ["mailing_id"],
        ["mailing_id"],
    )
    op.create_index(
        "ix_notifications_mailing_id",
        "notifications",
        ["mailing_id"],
        postgresql_where=sa.text("mailing_id IS NOT NULL"),
    )
    op.execute(
        "INSERT INTO notification_mailings"
        " (mailing_id, notification_type, title, text, created_by, created_at)"
        " SELECT notification_id, notification_type, title, text, created_by, created_at"
        f" FROM notifications WHERE {MANUAL_BULK}"
    )
    op.execute(f"UPDATE notifications SET mailing_id = notification_id WHERE {MANUAL_BULK}")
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
    op.drop_index("ix_notifications_mailing_id", table_name="notifications")
    op.drop_constraint("notifications_mailing_id_fkey", "notifications", type_="foreignkey")
    op.drop_column("notifications", "mailing_id")
    op.drop_index("ix_notification_mailings_created_at_id", table_name="notification_mailings")
    op.drop_table("notification_mailings")
