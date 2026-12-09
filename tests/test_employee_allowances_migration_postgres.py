"""OK-162 migration on TEST_DATABASE_URL, in a throwaway schema rolled back at the end."""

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
VERSIONS = ROOT / "alembic/versions"


def _load(name):
    spec = spec_from_file_location(name, VERSIONS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_stays_in_the_single_head_chain_after_ok_161():
    script = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    heads = script.get_heads()
    assert len(heads) == 1
    chain = {revision.revision for revision in script.walk_revisions("base", heads[0])}
    assert "20261213120000" in chain
    assert script.get_revision("20261213120000").down_revision == "20261212120000"


def _run(connection, step):
    with Operations.context(MigrationContext.configure(connection)):
        step()


def test_upgrade_keeps_snapshots_and_downgrade_protects_history():
    load_dotenv(ROOT / ".env")
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required")
    ok161 = _load("20261212120000_allowances")
    ok162 = _load("20261213120000_employee_allowances")
    engine = sa.create_engine(url)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                schema = f"test_employee_allowances_{uuid4().hex}"
                connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
                connection.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
                for ddl in (
                    "CREATE TABLE users (user_id UUID PRIMARY KEY)",
                    "CREATE TABLE projects (project_id UUID PRIMARY KEY)",
                    "CREATE TABLE shift_reports (shift_report_id UUID PRIMARY KEY)",
                    (
                        "CREATE TABLE permission_types (permission_type_id UUID PRIMARY KEY,"
                        " code VARCHAR NOT NULL UNIQUE, description VARCHAR)"
                    ),
                ):
                    connection.exec_driver_sql(ddl)
                _run(connection, ok161.upgrade)
                user, shift, allowance = uuid4(), uuid4(), uuid4()
                connection.execute(sa.text("INSERT INTO users VALUES (:id)"), {"id": user})
                connection.execute(sa.text("INSERT INTO shift_reports VALUES (:id)"), {"id": shift})
                connection.execute(
                    sa.text(
                        "INSERT INTO allowances (allowance_id, name, type, value, created_by)"
                        " VALUES (:id, 'F', 'fixed', 500, :user)"
                    ),
                    {"id": allowance, "user": user},
                )
                connection.execute(
                    sa.text(
                        "INSERT INTO shift_report_allowances (shift_report_allowance_id,"
                        " shift_report_id, allowance_id, name, type, value, amount, created_by)"
                        " VALUES (:id, :shift, :allowance, 'F', 'fixed', 500, 500.00, :user)"
                    ),
                    {"id": uuid4(), "shift": shift, "allowance": allowance, "user": user},
                )
                snapshot_sql = sa.text(
                    "SELECT shift_report_id, allowance_id, name, type, value, amount"
                    " FROM shift_report_allowances"
                )
                before = connection.execute(snapshot_sql).all()

                _run(connection, ok162.upgrade)
                assert connection.execute(snapshot_sql).all() == before  # money untouched
                assert connection.execute(
                    sa.text("SELECT source FROM shift_report_allowances")
                ).scalars().all() == ["manual"]
                codes = set(connection.execute(sa.text("SELECT code FROM permission_types")).scalars())
                assert {code for code, _ in ok162.PERMISSIONS} <= codes

                insert = sa.text(
                    "INSERT INTO employee_allowances (employee_allowance_id, user_id,"
                    " allowance_id, start_date, end_date, created_by)"
                    " VALUES (:id, :user, :allowance, :start, :end, :user)"
                )
                params = {"user": user, "allowance": allowance}
                with pytest.raises(sa.exc.IntegrityError), connection.begin_nested():
                    connection.execute(insert, {**params, "id": uuid4(), "start": 2, "end": 1})
                with pytest.raises(sa.exc.IntegrityError), connection.begin_nested():
                    connection.execute(
                        sa.text("UPDATE shift_report_allowances SET source = 'other'")
                    )
                connection.execute(insert, {**params, "id": uuid4(), "start": 1, "end": 1})

                with pytest.raises(RuntimeError, match="employee allowance periods"):
                    _run(connection, ok162.downgrade)
                connection.execute(sa.text("DELETE FROM employee_allowances"))
                connection.execute(sa.text("UPDATE shift_report_allowances SET source = 'automatic'"))
                with pytest.raises(RuntimeError, match="1 automatic"):
                    _run(connection, ok162.downgrade)
                connection.execute(sa.text("UPDATE shift_report_allowances SET source = 'manual'"))

                _run(connection, ok162.downgrade)
                tables = set(
                    connection.execute(
                        sa.text("SELECT tablename FROM pg_tables WHERE schemaname = :s"),
                        {"s": schema},
                    ).scalars()
                )
                assert "employee_allowances" not in tables
                assert connection.execute(snapshot_sql).all() == before  # snapshots kept
                codes = set(connection.execute(sa.text("SELECT code FROM permission_types")).scalars())
                assert not codes & {code for code, _ in ok162.PERMISSIONS}
            finally:
                transaction.rollback()
    finally:
        engine.dispose()
