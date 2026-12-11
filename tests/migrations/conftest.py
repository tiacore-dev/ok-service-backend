import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from tests.migrations.helpers import MigrationDatabase


@pytest.fixture
def migration_db(monkeypatch):
    """A fresh, empty PostgreSQL database on the TEST_DATABASE_URL server.

    alembic/env.py reads DATABASE_URL, so it is pointed at the new database.
    The database is dropped after the test, whatever its revision.
    """
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for migration tests")
    server = make_url(url)
    name = f"ok_migrations_{uuid4().hex[:12]}"
    admin = create_engine(server, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.exec_driver_sql(f'CREATE DATABASE "{name}"')
    database_url = server.set(database=name)
    monkeypatch.setenv(
        "DATABASE_URL", database_url.render_as_string(hide_password=False)
    )
    engine = create_engine(database_url)
    try:
        yield MigrationDatabase(engine)
    finally:
        engine.dispose()
        with admin.connect() as connection:
            connection.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.dispose()
