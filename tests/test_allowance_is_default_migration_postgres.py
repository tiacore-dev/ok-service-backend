"""OK-182 migration on TEST_DATABASE_URL, in a throwaway schema rolled back at the end."""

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


def _run(connection, step):
    with Operations.context(MigrationContext.configure(connection)):
        step()


def test_migration_is_the_single_head_after_leave_timestamps():
    script = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    assert script.get_heads() == ["20261216120000"]
    assert script.get_revision("20261216120000").down_revision == "20261215120000"


def test_existing_allowances_become_non_default_and_links_survive():
    load_dotenv(ROOT / ".env")
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required")
    ok161 = _load("20261212120000_allowances")
    ok182 = _load("20261216120000_allowance_is_default")
    engine = sa.create_engine(url)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                schema = f"test_allowance_default_{uuid4().hex}"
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
                user, project, active, archived = uuid4(), uuid4(), uuid4(), uuid4()
                connection.execute(sa.text("INSERT INTO users VALUES (:id)"), {"id": user})
                connection.execute(sa.text("INSERT INTO projects VALUES (:id)"), {"id": project})
                for allowance, name, is_active in ((active, "A", True), (archived, "B", False)):
                    connection.execute(
                        sa.text(
                            "INSERT INTO allowances (allowance_id, name, type, value, is_active, created_by)"
                            " VALUES (:id, :name, 'fixed', 500, :is_active, :user)"
                        ),
                        {"id": allowance, "name": name, "is_active": is_active, "user": user},
                    )
                connection.execute(
                    sa.text("INSERT INTO project_allowances (project_id, allowance_id, created_by) VALUES (:p, :a, :u)"),
                    {"p": project, "a": active, "u": user},
                )

                _run(connection, ok182.upgrade)
                rows = connection.execute(
                    sa.text("SELECT name, is_active, is_default FROM allowances ORDER BY name")
                ).all()
                assert [tuple(row) for row in rows] == [("A", True, False), ("B", False, False)]
                assert connection.execute(sa.text("SELECT count(*) FROM project_allowances")).scalar() == 1
                column = connection.execute(
                    sa.text(
                        "SELECT is_nullable, column_default FROM information_schema.columns"
                        " WHERE table_schema = :s AND table_name = 'allowances' AND column_name = 'is_default'"
                    ),
                    {"s": schema},
                ).one()
                assert column[0] == "NO" and column[1] == "false"
                # New rows without the column are non-default too.
                connection.execute(
                    sa.text("INSERT INTO allowances (allowance_id, name, type, value, created_by) VALUES (:id, 'C', 'fixed', 1, :u)"),
                    {"id": uuid4(), "u": user},
                )
                assert connection.execute(sa.text("SELECT is_default FROM allowances WHERE name = 'C'")).scalar() is False

                _run(connection, ok182.downgrade)
                columns = connection.execute(
                    sa.text(
                        "SELECT column_name FROM information_schema.columns"
                        " WHERE table_schema = :s AND table_name = 'allowances'"
                    ),
                    {"s": schema},
                ).scalars().all()
                assert "is_default" not in columns
                assert connection.execute(sa.text("SELECT count(*) FROM project_allowances")).scalar() == 1
            finally:
                transaction.rollback()
    finally:
        engine.dispose()
