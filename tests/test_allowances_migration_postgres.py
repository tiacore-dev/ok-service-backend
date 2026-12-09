"""OK-161 migration on TEST_DATABASE_URL, in a throwaway schema rolled back at the end."""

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
MIGRATION_PATH = ROOT / "alembic/versions/20261212120000_allowances.py"


def _migration():
    spec = spec_from_file_location("allowances_migration", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_stays_in_the_single_head_chain_after_work_progress_template():
    script = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    heads = script.get_heads()
    assert len(heads) == 1
    chain = {revision.revision for revision in script.walk_revisions("base", heads[0])}
    assert "20261212120000" in chain
    assert script.get_revision("20261212120000").down_revision == "20261211120000"


def test_upgrade_keeps_payroll_and_downgrade_protects_snapshots():
    load_dotenv(ROOT / ".env")
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required")
    migration = _migration()
    engine = sa.create_engine(url)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                schema = f"test_allowances_{uuid4().hex}"
                connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
                connection.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
                # Relevant shape before revision 20261212120000.
                for ddl in (
                    "CREATE TABLE users (user_id UUID PRIMARY KEY)",
                    "CREATE TABLE projects (project_id UUID PRIMARY KEY)",
                    (
                        "CREATE TABLE shift_reports (shift_report_id UUID PRIMARY KEY,"
                        " night_shift BOOLEAN NOT NULL, extreme_conditions BOOLEAN NOT NULL)"
                    ),
                    (
                        "CREATE TABLE shift_report_details (shift_report_detail_id UUID PRIMARY KEY,"
                        " shift_report UUID REFERENCES shift_reports ON DELETE CASCADE,"
                        " summ NUMERIC(10, 2) NOT NULL)"
                    ),
                    (
                        "CREATE TABLE permission_types (permission_type_id UUID PRIMARY KEY,"
                        " code VARCHAR NOT NULL UNIQUE, description VARCHAR)"
                    ),
                ):
                    connection.exec_driver_sql(ddl)
                user, project, shift = uuid4(), uuid4(), uuid4()
                connection.execute(sa.text("INSERT INTO users VALUES (:id)"), {"id": user})
                connection.execute(sa.text("INSERT INTO projects VALUES (:id)"), {"id": project})
                connection.execute(
                    sa.text("INSERT INTO shift_reports VALUES (:id, true, true)"), {"id": shift}
                )
                connection.execute(
                    sa.text("INSERT INTO shift_report_details VALUES (:id, :shift, 1500.00)"),
                    {"id": uuid4(), "shift": shift},
                )
                before = connection.execute(
                    sa.text("SELECT * FROM shift_reports NATURAL JOIN shift_report_details")
                ).all()

                with Operations.context(MigrationContext.configure(connection)):
                    migration.upgrade()

                after = connection.execute(
                    sa.text("SELECT * FROM shift_reports NATURAL JOIN shift_report_details")
                ).all()
                assert after == before  # no historical payroll is recalculated
                codes = set(connection.execute(sa.text("SELECT code FROM permission_types")).scalars())
                assert codes == {code for code, _ in migration.PERMISSIONS}

                allowance = uuid4()
                connection.execute(
                    sa.text(
                        "INSERT INTO allowances (allowance_id, name, type, value, created_by)"
                        " VALUES (:id, 'A', 'percentage', 25, :user)"
                    ),
                    {"id": allowance, "user": user},
                )
                with pytest.raises(sa.exc.IntegrityError), connection.begin_nested():
                        connection.execute(
                            sa.text(
                                "INSERT INTO allowances (allowance_id, name, type, value, created_by)"
                                " VALUES (:id, 'B', 'bonus', 1, :user)"
                            ),
                            {"id": uuid4(), "user": user},
                        )
                link = sa.text(
                    "INSERT INTO project_allowances (project_id, allowance_id, created_by)"
                    " VALUES (:project, :allowance, :user)"
                )
                params = {"project": project, "allowance": allowance, "user": user}
                connection.execute(link, params)
                with pytest.raises(sa.exc.IntegrityError), connection.begin_nested():
                        connection.execute(link, params)
                snapshot = sa.text(
                    "INSERT INTO shift_report_allowances (shift_report_allowance_id,"
                    " shift_report_id, allowance_id, name, type, value, created_by)"
                    " VALUES (:id, :shift, :allowance, 'A', 'percentage', 25, :user)"
                )
                connection.execute(snapshot, {"id": uuid4(), "shift": shift, "allowance": allowance, "user": user})
                with pytest.raises(sa.exc.IntegrityError), connection.begin_nested():
                        connection.execute(snapshot, {"id": uuid4(), "shift": shift, "allowance": allowance, "user": user})
                # The catalog row cannot be deleted while history references it.
                with pytest.raises(sa.exc.IntegrityError), connection.begin_nested():
                        connection.execute(sa.text("DELETE FROM allowances"))

                with (
                    Operations.context(MigrationContext.configure(connection)),
                    pytest.raises(RuntimeError, match="applied shift allowances"),
                ):
                        migration.downgrade()
                assert connection.execute(sa.text("SELECT count(*) FROM shift_report_allowances")).scalar() == 1

                connection.execute(sa.text("DELETE FROM shift_report_allowances"))
                with Operations.context(MigrationContext.configure(connection)):
                    migration.downgrade()
                tables = set(
                    connection.execute(
                        sa.text("SELECT tablename FROM pg_tables WHERE schemaname = :s"),
                        {"s": schema},
                    ).scalars()
                )
                assert not tables & {"allowances", "project_allowances", "shift_report_allowances"}
                assert connection.execute(sa.text("SELECT count(*) FROM permission_types")).scalar() == 0
                assert connection.execute(
                    sa.text("SELECT * FROM shift_reports NATURAL JOIN shift_report_details")
                ).all() == before
            finally:
                transaction.rollback()
    finally:
        engine.dispose()
