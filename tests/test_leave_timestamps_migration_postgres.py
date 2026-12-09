"""OK-155 migration on TEST_DATABASE_URL, in a throwaway schema rolled back at the end."""

import os
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from dotenv import load_dotenv

ROOT = Path(__file__).parents[1]


def _migration():
    path = ROOT / "alembic/versions/20261215120000_leave_audit_timestamps_ms.py"
    spec = spec_from_file_location("leave_ts_ms", path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_only_second_audit_values_become_ms_and_rerun_is_noop():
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
                schema = f"test_leave_ts_{uuid4().hex}"
                connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
                connection.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
                connection.exec_driver_sql(
                    "CREATE TABLE leaves (n INT, start_date BIGINT, end_date BIGINT,"
                    " created_at BIGINT, updated_at BIGINT)"
                )
                # 1: written in seconds; 2: already ms; 3: seconds periods untouched
                connection.exec_driver_sql(
                    "INSERT INTO leaves VALUES"
                    " (1, 1700000000000, 1700000000000, 1765000000, 1765000500),"
                    " (2, 1700000000000, 1700000000000, 1765000000000, NULL),"
                    " (3, 1700000000, 1700000001, 1765000000000, 1765000000)"
                )
                for _ in range(2):
                    with Operations.context(MigrationContext.configure(connection)):
                        migration.upgrade()
                rows = connection.exec_driver_sql(
                    "SELECT n, start_date, end_date, created_at, updated_at"
                    " FROM leaves ORDER BY n"
                ).all()
                assert rows == [
                    (1, 1700000000000, 1700000000000, 1765000000000, 1765000500000),
                    (2, 1700000000000, 1700000000000, 1765000000000, None),
                    (3, 1700000000, 1700000001, 1765000000000, 1765000000000),
                ]
            finally:
                transaction.rollback()
    finally:
        engine.dispose()
