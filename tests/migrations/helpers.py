"""Shared helpers for Alembic migration tests on a throwaway PostgreSQL database."""

from pathlib import Path
from uuid import uuid4

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, text

from alembic import command

ROOT = Path(__file__).parents[2]


def alembic_config() -> Config:
    # No ini file: alembic/env.py would otherwise reset app logging via fileConfig.
    config = Config()
    config.set_main_option("script_location", str(ROOT / "alembic"))
    return config


def script_directory() -> ScriptDirectory:
    return ScriptDirectory.from_config(alembic_config())


class MigrationDatabase:
    """An empty database driven by the real Alembic history (alembic/env.py)."""

    def __init__(self, engine: Engine):
        self.engine = engine
        self.config = alembic_config()

    def upgrade(self, revision: str) -> None:
        command.upgrade(self.config, revision)

    def downgrade(self, revision: str) -> None:
        command.downgrade(self.config, revision)

    def upgrade_to_before(self, revision: str) -> str:
        """Bring the schema to the historical state the revision starts from; return it."""
        down = script_directory().get_revision(revision).down_revision
        assert isinstance(down, str), f"{revision} must have one parent"
        self.upgrade(down)
        return down

    def current(self) -> str | None:
        with self.engine.connect() as connection:
            return connection.scalar(text("SELECT version_num FROM alembic_version"))


# Filler values for NOT NULL columns a test does not care about.
_FILLERS = {
    "uuid": uuid4,
    "character varying": lambda: uuid4().hex[:12],
    "text": lambda: uuid4().hex[:12],
    "boolean": lambda: False,
    "integer": lambda: 1,
    "smallint": lambda: 1,
    "bigint": lambda: 1,
    "numeric": lambda: 1,
    "double precision": lambda: 1.0,
}


def insert(connection, table: str, **values):
    """Insert one row into the table as it exists at the current revision.

    NOT NULL columns without a default that the caller omits get filler
    values; foreign keys, enums and checked columns must be passed explicitly.
    """
    required = connection.execute(
        text(
            "SELECT column_name, data_type FROM information_schema.columns"
            " WHERE table_schema = current_schema() AND table_name = :table"
            " AND is_nullable = 'NO' AND column_default IS NULL"
            " AND is_identity = 'NO'"
        ),
        {"table": table},
    ).all()
    for column, data_type in required:
        if column not in values:
            values[column] = _FILLERS[data_type]()
    columns = ", ".join(f'"{column}"' for column in values)
    params = ", ".join(f":{column}" for column in values)
    connection.execute(
        text(f'INSERT INTO "{table}" ({columns}) VALUES ({params})'), values
    )
    return values
