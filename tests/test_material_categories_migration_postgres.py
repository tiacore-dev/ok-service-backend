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
MIGRATION_PATH = ROOT / "alembic/versions/20261209120000_material_categories.py"


def _load_migration():
    spec = spec_from_file_location("material_categories_migration", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def test_migration_stays_in_the_single_head_chain_after_ok_156():
    script = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    heads = script.get_heads()
    assert len(heads) == 1
    chain = {revision.revision for revision in script.walk_revisions("base", heads[0])}
    assert "20261209120000" in chain
    assert script.get_revision("20261209120000").down_revision == "20261208120000"


def _scalar_set(connection, sql):
    return set(connection.execute(sa.text(sql)).scalars())


def test_upgrade_keeps_materials_uncategorized_and_downgrade_restores():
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
                schema = f"test_material_categories_{uuid4().hex}"
                connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
                connection.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
                # Relevant shape before revision 20261209120000.
                connection.exec_driver_sql("CREATE TABLE users (user_id UUID PRIMARY KEY)")
                connection.exec_driver_sql(
                    "CREATE TABLE materials (material_id UUID PRIMARY KEY,"
                    " name VARCHAR NOT NULL, measurement_unit UUID)"
                )
                connection.exec_driver_sql(
                    "CREATE TABLE permission_types (permission_type_id UUID PRIMARY KEY,"
                    " code VARCHAR NOT NULL UNIQUE, description VARCHAR)"
                )
                unit = uuid4()
                for name in ("Sand", "Pipe"):
                    connection.execute(
                        sa.text("INSERT INTO materials VALUES (:id, :name, :unit)"),
                        {"id": uuid4(), "name": name, "unit": unit},
                    )
                before = connection.execute(
                    sa.text("SELECT material_id, name, measurement_unit FROM materials ORDER BY 1")
                ).all()

                with Operations.context(MigrationContext.configure(connection)):
                    migration.upgrade()

                after = connection.execute(
                    sa.text(
                        "SELECT material_id, name, measurement_unit, category_id"
                        " FROM materials ORDER BY 1"
                    )
                ).all()
                assert [tuple(row[:3]) for row in after] == [tuple(row) for row in before]
                assert all(row.category_id is None for row in after)
                assert {
                    "ix_material_categories_parent_id",
                    "ix_materials_category_id",
                } <= _scalar_set(
                    connection,
                    "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()",
                )
                # 'a' = NO ACTION: deleting a referenced category never cascades.
                delete_actions = connection.execute(
                    sa.text(
                        "SELECT conname, confdeltype FROM pg_constraint c"
                        " JOIN pg_namespace n ON n.oid = c.connamespace"
                        " WHERE n.nspname = current_schema() AND contype = 'f'"
                        " AND conname IN ('fk_materials_category_id', 'fk_material_categories_parent_id')"
                    )
                ).all()
                assert sorted(delete_actions) == [
                    ("fk_material_categories_parent_id", "a"),
                    ("fk_materials_category_id", "a"),
                ]
                codes = {code for code, _ in migration.PERMISSIONS}
                assert _scalar_set(connection, "SELECT code FROM permission_types") == codes

                with Operations.context(MigrationContext.configure(connection)):
                    migration.downgrade()

                assert connection.execute(
                    sa.text("SELECT material_id, name, measurement_unit FROM materials ORDER BY 1")
                ).all() == before
                columns = _scalar_set(
                    connection,
                    "SELECT column_name FROM information_schema.columns"
                    " WHERE table_schema = current_schema() AND table_name = 'materials'",
                )
                assert "category_id" not in columns
                assert "material_categories" not in _scalar_set(
                    connection,
                    "SELECT table_name FROM information_schema.tables"
                    " WHERE table_schema = current_schema()",
                )
                assert _scalar_set(connection, "SELECT code FROM permission_types") == set()
            finally:
                transaction.rollback()
    finally:
        engine.dispose()
