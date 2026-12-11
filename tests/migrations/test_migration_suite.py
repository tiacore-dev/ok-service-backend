"""Shared checks every migration relies on: graph, empty-database bootstrap, ORM fit."""

import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

import app.database.models  # noqa: F401  # registers every table on Base.metadata
from app.database.db_setup import Base
from tests.migrations.helpers import script_directory

# Drift between migrations and models that existed before this suite (Dec 2026).
# Each item is a real difference, not noise: fix it in models or a new migration,
# then delete it here. Never add an item to make a new migration pass.
KNOWN_DRIFT = {
    # The database is stricter or richer than the models; the application works.
    # Archive table of 20261019150000, read only by its downgrade.
    ("remove_table", "shift_report_materials_unmatched_archive"),
    (
        "remove_index",
        "acceptance_comments",
        "ix_acceptance_comments_acceptance_id_created_at",
    ),
    (
        "remove_index",
        "shift_report_comments",
        "ix_shift_report_comments_shift_report_id_created_at",
    ),
    ("remove_index", "work_plans", "uq_work_plans_active_company_date"),
    ("remove_index", "work_plans", "uq_work_plans_active_date_user"),
    ("modify_nullable", "objects", "created_at"),
    ("modify_nullable", "objects", "created_by"),
    ("modify_nullable", "objects", "manager"),
    ("modify_nullable", "positions", "created_at"),
    ("modify_nullable", "projects", "created_at"),
    ("modify_nullable", "projects", "created_by"),
    # Models declare unique constraints the database never got.
    ("add_constraint", "shift_reports", "number"),
    ("add_constraint", "subscriptions", "subscription_id"),  # already the primary key
    # The model is timezone-aware, the column is TIMESTAMP WITHOUT TIME ZONE.
    ("modify_type", "logs", "timestamp"),
    # Migrations named these foreign keys and set ON DELETE; models leave both out.
    *(
        (kind, table, column)
        for table, column in (
            ("objects", "created_by"),
            ("project_schedules", "created_by"),
            ("project_works", "created_by"),
            ("projects", "created_by"),
            ("shift_report_details", "created_by"),
            ("shift_report_details", "project_work"),
            ("shift_reports", "created_by"),
            ("users", "created_by"),
            ("work_categories", "created_by"),
            ("work_prices", "created_by"),
            ("works", "created_by"),
        )
        for kind in ("add_fk", "remove_fk")
    ),
}

# Same rule as the model, created under another name: check_price_category_values.
KNOWN_CHECK_DRIFT = {("work_prices", "check_products_category_values")}


def _flatten(diffs):
    for diff in diffs:
        if isinstance(diff, list):  # column modifications come grouped
            yield from _flatten(diff)
        else:
            yield diff


def _key(diff):
    kind, item = diff[0], diff[1]
    if kind in ("add_table", "remove_table"):
        return kind, item.name
    if kind in ("add_column", "remove_column"):
        return kind, diff[2], diff[3].name
    if kind in ("add_index", "remove_index"):
        return kind, item.table.name, item.name
    if kind in ("add_fk", "remove_fk", "add_constraint", "remove_constraint"):
        return kind, item.table.name, ",".join(column.name for column in item.columns)
    return kind, diff[2], diff[3]  # modify_type, modify_nullable, ...


def test_history_has_one_base_and_one_head_without_missing_parents():
    script = script_directory()
    assert len(script.get_heads()) == 1, script.get_heads()
    assert len(script.get_bases()) == 1, script.get_bases()
    # A missing parent shows up as a second base; walking resolves every dependency.
    assert list(script.walk_revisions("base", "heads"))


def test_empty_database_upgrades_to_head_and_matches_models(migration_db):
    migration_db.upgrade("head")
    assert migration_db.current() == script_directory().get_current_head()

    with migration_db.engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        drift = {
            _key(diff) for diff in _flatten(compare_metadata(context, Base.metadata))
        }
        inspector = sa.inspect(connection)
        enum_labels = {enum["name"]: enum["labels"] for enum in inspector.get_enums()}
        missing_checks = {
            (table.name, constraint.name)
            for table in Base.metadata.sorted_tables
            for constraint in table.constraints
            if isinstance(constraint, sa.CheckConstraint)
            and isinstance(constraint.name, str)
        } - {
            (table.name, check["name"])
            for table in Base.metadata.sorted_tables
            for check in inspector.get_check_constraints(table.name)
        }

    assert drift - KNOWN_DRIFT == set(), "migrations and models disagree"
    assert missing_checks - KNOWN_CHECK_DRIFT == set(), (
        "model check constraints missing in the database"
    )
    for table in Base.metadata.sorted_tables:
        for column in table.columns:
            if isinstance(column.type, sa.Enum) and column.type.native_enum:
                assert enum_labels[column.type.name] == column.type.enums, column
