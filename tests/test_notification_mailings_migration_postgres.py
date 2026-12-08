"""Run against TEST_DATABASE_URL; all DDL happens in a throwaway schema and is rolled back."""

import os
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from dotenv import load_dotenv

ROOT = Path(__file__).parents[1]
MIGRATION_PATH = ROOT / "alembic/versions/20261210120000_notification_mailings.py"


def _load_migration():
    spec = spec_from_file_location("notification_mailings_migration", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def test_migration_follows_ok_164_in_the_single_head_chain():
    script = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    heads = script.get_heads()
    assert len(heads) == 1
    assert "20261210120000" in {r.revision for r in script.walk_revisions("base", heads[0])}
    assert script.get_revision("20261210120000").down_revision == "20261209120000"


def test_upgrade_backfills_only_manual_bulk_and_downgrade_keeps_history():
    load_dotenv(ROOT / ".env")
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required")
    migration = _load_migration()
    engine = sa.create_engine(url)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                schema = f"test_notification_mailings_{uuid4().hex}"
                connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
                connection.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
                # Relevant shape before revision 20261210120000.
                connection.exec_driver_sql("CREATE TABLE users (user_id UUID PRIMARY KEY)")
                connection.exec_driver_sql(
                    "CREATE TABLE notifications (notification_id UUID PRIMARY KEY,"
                    " notification_type VARCHAR(100) NOT NULL, title VARCHAR(255) NOT NULL,"
                    " text TEXT NOT NULL, created_at BIGINT NOT NULL,"
                    " created_by UUID REFERENCES users(user_id) ON DELETE SET NULL,"
                    " idempotency_key VARCHAR(255) UNIQUE)"
                )
                connection.exec_driver_sql(
                    "CREATE TABLE notification_recipients (notification_recipient_id UUID PRIMARY KEY,"
                    " notification_id UUID NOT NULL REFERENCES notifications ON DELETE CASCADE,"
                    " user_id UUID NOT NULL, viewed BOOLEAN NOT NULL, viewed_at BIGINT)"
                )
                connection.exec_driver_sql(
                    "CREATE TABLE permission_types (permission_type_id UUID PRIMARY KEY,"
                    " code VARCHAR NOT NULL UNIQUE, description VARCHAR)"
                )
                # Same FK rules as e1f4b8a9c2d1 and 20261107120000.
                connection.exec_driver_sql("CREATE TABLE api_keys (api_key_id UUID PRIMARY KEY)")
                connection.exec_driver_sql(
                    "CREATE TABLE key_permission_type_relations ("
                    " api_key_id UUID NOT NULL REFERENCES api_keys ON DELETE CASCADE,"
                    " permission_type_id UUID NOT NULL REFERENCES permission_types ON DELETE CASCADE,"
                    " PRIMARY KEY (api_key_id, permission_type_id))"
                )
                connection.exec_driver_sql(
                    "CREATE TABLE push_deliveries (push_delivery_id UUID PRIMARY KEY,"
                    " notification_recipient_id UUID NOT NULL"
                    " REFERENCES notification_recipients ON DELETE CASCADE,"
                    " status VARCHAR NOT NULL, attempts INT NOT NULL)"
                )
                api_key, existing_permission = uuid4(), uuid4()
                connection.execute(sa.text("INSERT INTO api_keys VALUES (:id)"), {"id": api_key})
                connection.execute(
                    sa.text("INSERT INTO permission_types VALUES (:id, 'notifications-admin-bulk', NULL)"),
                    {"id": existing_permission},
                )
                connection.execute(
                    sa.text("INSERT INTO key_permission_type_relations VALUES (:key, :perm)"),
                    {"key": api_key, "perm": existing_permission},
                )
                author = uuid4()
                connection.execute(sa.text("INSERT INTO users VALUES (:id)"), {"id": author})
                manual, orphaned, automatic, lookalike = uuid4(), uuid4(), uuid4(), uuid4()
                rows = [
                    (manual, "admin.bulk", author, "admin-bulk:aaa"),
                    (orphaned, "admin.bulk", None, "admin-bulk:bbb"),  # author hard-deleted
                    (automatic, "shift.completed", None, "shift.completed:1"),
                    (lookalike, "admin.bulk", author, "manual:not-from-bulk"),
                ]
                for index, (nid, kind, by, key) in enumerate(rows):
                    connection.execute(
                        sa.text("INSERT INTO notifications VALUES (:id, :kind, :title, 'Text', :at, :by, :key)"),
                        {"id": nid, "kind": kind, "title": f"T{index}", "at": 1000 + index, "by": by, "key": key},
                    )
                    connection.execute(
                        sa.text("INSERT INTO notification_recipients VALUES (:rid, :nid, :uid, true, 5)"),
                        {"rid": uuid4(), "nid": nid, "uid": uuid4()},
                    )
                connection.execute(sa.text(
                    "INSERT INTO push_deliveries SELECT gen_random_uuid(), notification_recipient_id,"
                    " 'sent', 1 FROM notification_recipients"))
                recipients_before = connection.execute(
                    sa.text("SELECT * FROM notification_recipients ORDER BY 1")).all()
                deliveries_before = connection.execute(
                    sa.text("SELECT * FROM push_deliveries ORDER BY 1")).all()

                with Operations.context(MigrationContext.configure(connection)):
                    migration.upgrade()

                mailings = connection.execute(sa.text(
                    "SELECT mailing_id, notification_type, title, created_by, created_at"
                    " FROM notification_mailings ORDER BY created_at")).all()
                assert [tuple(m) for m in mailings] == [
                    (manual, "admin.bulk", "T0", author, 1000),
                    (orphaned, "admin.bulk", "T1", None, 1001),
                ]
                links = {row[0]: row[1] for row in connection.execute(sa.text(
                    "SELECT notification_id, mailing_id FROM notifications"))}
                assert links == {manual: manual, orphaned: orphaned, automatic: None, lookalike: None}
                indexes = set(connection.execute(sa.text(
                    "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()")).scalars())
                assert {"ix_notifications_mailing_id", "ix_notification_mailings_created_at_id"} <= indexes
                # Backfill only links mailings; read state and push history stay as they were.
                assert connection.execute(sa.text(
                    "SELECT * FROM notification_recipients ORDER BY 1")).all() == recipients_before
                assert connection.execute(sa.text(
                    "SELECT * FROM push_deliveries ORDER BY 1")).all() == deliveries_before
                codes = set(connection.execute(sa.text("SELECT code FROM permission_types")).scalars())
                assert codes == {code for code, _ in migration.PERMISSIONS} | {"notifications-admin-bulk"}
                # Registered only: no key received the new permissions.
                assert connection.scalar(sa.text(
                    "SELECT count(*) FROM key_permission_type_relations")) == 1
                # An admin assigns them before a rollback; downgrade must still succeed.
                connection.execute(sa.text(
                    "INSERT INTO key_permission_type_relations SELECT :key, permission_type_id"
                    " FROM permission_types WHERE code LIKE 'notifications-admin-mailings-%'"),
                    {"key": api_key})

                with Operations.context(MigrationContext.configure(connection)):
                    migration.downgrade()

                columns = set(connection.execute(sa.text(
                    "SELECT column_name FROM information_schema.columns"
                    " WHERE table_schema = current_schema() AND table_name = 'notifications'")).scalars())
                assert "mailing_id" not in columns
                assert connection.scalar(sa.text("SELECT count(*) FROM notifications")) == 4
                assert connection.execute(sa.text(
                    "SELECT * FROM notification_recipients ORDER BY 1")).all() == recipients_before
                assert connection.scalar(sa.text("SELECT to_regclass('notification_mailings')")) is None
                assert connection.execute(sa.text(
                    "SELECT * FROM push_deliveries ORDER BY 1")).all() == deliveries_before
                assert connection.execute(sa.text(
                    "SELECT code FROM permission_types")).scalars().all() == ["notifications-admin-bulk"]
                assert connection.execute(sa.text(
                    "SELECT api_key_id, permission_type_id FROM key_permission_type_relations"
                )).all() == [(api_key, existing_permission)]
            finally:
                transaction.rollback()
    finally:
        engine.dispose()
