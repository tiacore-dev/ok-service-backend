"""Migrations that transform or guard existing data.

Each test brings an empty database to the real historical schema with Alembic,
seeds representative rows, runs the real migration and checks the data.
Plain schema migrations rely on test_migration_suite.py instead.
"""

from decimal import Decimal
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy import text

from app.domain.api_keys import generate_raw_api_key, hash_api_key
from tests.migrations.helpers import insert

HASH_API_KEYS = "20261108120000"
WORK_PRICE_VALUES = "20261111120000"
LINK_SHIFT_MATERIALS = "20261019140000"
REQUIRE_SHIFT_PROJECT_MATERIAL = "20261019150000"
NOTIFICATION_MAILINGS = "20261210120000"
ALLOWANCES = "20261212120000"
EMPLOYEE_ALLOWANCES = "20261213120000"
ALLOWANCE_AMOUNT_NOT_NULL = "20261214120000"
LEAVE_TIMESTAMPS_MS = "20261215120000"
ALLOWANCE_IS_DEFAULT = "20261216120000"
MANUAL_MATERIALS = "20261218120000"


def _user(connection):
    if not connection.scalar(
        text("SELECT count(*) FROM roles WHERE role_id = 'admin'")
    ):
        insert(connection, "roles", role_id="admin")
    user = uuid4()
    insert(connection, "users", user_id=user, role="admin", created_by=user)
    return user


def _project(connection, user):
    obj = insert(connection, "objects", manager=user, created_by=user)["object_id"]
    return insert(
        connection, "projects", object=obj, created_by=user, status="in_progress"
    )["project_id"]


def _shift(connection, user, project, **values):
    return insert(
        connection,
        "shift_reports",
        user=user,
        project=project,
        created_by=user,
        **values,
    )["shift_report_id"]


def _rows(connection, sql):
    return connection.execute(text(sql)).all()


def _columns(connection, table):
    return {column["name"] for column in sa.inspect(connection).get_columns(table)}


def test_api_keys_are_hashed_in_place_and_downgrade_refuses(migration_db):
    before = migration_db.upgrade_to_before(HASH_API_KEYS)
    raw_keys = [generate_raw_api_key(), str(uuid4()), "legacy-ключ-🔑"]
    with migration_db.engine.begin() as connection:
        ids = {
            raw: insert(connection, "api_keys", token=raw)["api_key_id"]
            for raw in raw_keys
        }

    migration_db.upgrade(HASH_API_KEYS)

    with migration_db.engine.connect() as connection:
        # The lookup the auth decorator runs finds every legacy key; no plaintext is left.
        assert dict(
            _rows(connection, "SELECT api_key_hashed, api_key_id FROM api_keys")
        ) == {hash_api_key(raw): ids[raw] for raw in raw_keys}
        assert "token" not in _columns(connection, "api_keys")
    with pytest.raises(RuntimeError, match="irreversible"):
        migration_db.downgrade(before)
    assert migration_db.current() == HASH_API_KEYS


def test_work_price_rule_keeps_legacy_prices_and_checks_new_ones(migration_db):
    before = migration_db.upgrade_to_before(WORK_PRICE_VALUES)
    with migration_db.engine.begin() as connection:
        user = _user(connection)
        work = insert(connection, "works", created_by=user)["work_id"]

        def add_price(price):
            insert(
                connection,
                "work_prices",
                work=work,
                category=1,
                price=price,
                created_by=user,
            )

        # -5 breaks the new rule; it must neither block the upgrade nor change.
        for price in ("100.00", "0.00", "-1.00", "-5.00"):
            add_price(Decimal(price))
        prices = _rows(
            connection, "SELECT work_price_id, price FROM work_prices ORDER BY 1"
        )

    migration_db.upgrade(WORK_PRICE_VALUES)

    with migration_db.engine.begin() as connection:
        assert (
            _rows(connection, "SELECT work_price_id, price FROM work_prices ORDER BY 1")
            == prices
        )
        for allowed in ("-1", "0", "15.50"):
            add_price(Decimal(allowed))
        for forbidden in ("-2", "-1.50", "-0.01"):
            with pytest.raises(sa.exc.IntegrityError), connection.begin_nested():
                add_price(Decimal(forbidden))
    migration_db.downgrade(before)
    with migration_db.engine.begin() as connection:
        add_price(Decimal(-2))


def test_shift_materials_link_to_specification_and_unmatched_rows_are_archived(
    migration_db,
):
    before = migration_db.upgrade_to_before(LINK_SHIFT_MATERIALS)
    with migration_db.engine.begin() as connection:
        user = _user(connection)
        project, other_project = _project(connection, user), _project(connection, user)
        work = insert(connection, "works", created_by=user)["work_id"]
        material = insert(connection, "materials")["material_id"]
        missing_material = insert(connection, "materials")["material_id"]
        project_work = insert(
            connection, "project_works", project=project, work=work, created_by=user
        )["project_work_id"]
        candidates = [
            insert(
                connection,
                "project_materials",
                project=project,
                project_work=project_work,
                material=material,
                created_by=user,
                created_at=created_at,
            )["project_material_id"]
            for created_at in (20, 10, 10)
        ]
        report = _shift(connection, user, project)
        other_report = _shift(connection, user, other_project)

        def detail(shift, linked_work):
            return insert(
                connection,
                "shift_report_details",
                shift_report=shift,
                project_work=linked_work,
                work=work,
                created_by=user,
            )["shift_report_detail_id"]

        def usage(shift, used_material, used_detail):
            return insert(
                connection,
                "shift_report_materials",
                shift_report=shift,
                material=used_material,
                shift_report_detail=used_detail,
                created_by=user,
            )["shift_report_material_id"]

        matching_detail = detail(report, project_work)
        linked = usage(report, material, matching_detail)
        unmatched = {
            usage(report, material, None),  # no detail
            # detail without project work
            usage(report, material, detail(report, None)),
            # material not in the specification
            usage(report, missing_material, matching_detail),
            # specification of another project
            usage(other_report, material, detail(other_report, project_work)),
        }
        original = {
            row.shift_report_material_id: row._asdict()
            for row in _rows(connection, "SELECT * FROM shift_report_materials")
        }

    # Deployed in two steps: rows written between them are linked by the retry.
    migration_db.upgrade(LINK_SHIFT_MATERIALS)
    with migration_db.engine.begin() as connection:
        late = usage(report, material, matching_detail)
        manual = insert(
            connection,
            "shift_report_materials",
            shift_report=report,
            material=material,
            project_material=candidates[0],
            created_by=user,
        )["shift_report_material_id"]  # linked by hand, no detail: kept as is

    migration_db.upgrade(REQUIRE_SHIFT_PROJECT_MATERIAL)

    with migration_db.engine.connect() as connection:
        # Earliest specification row wins; a created_at tie goes to the smaller id.
        assert dict(
            _rows(
                connection,
                "SELECT shift_report_material_id, project_material FROM shift_report_materials",
            )
        ) == {
            linked: min(candidates[1:]),
            late: min(candidates[1:]),
            manual: candidates[0],
        }
        archived = (
            connection.execute(
                text("SELECT * FROM shift_report_materials_unmatched_archive")
            )
            .mappings()
            .all()
        )
        assert {row["shift_report_material_id"] for row in archived} == unmatched
        for row in archived:
            assert row["restored_at"] is None
            for field, value in original[row["shift_report_material_id"]].items():
                assert row[field] == value, field
        assert "material" not in _columns(connection, "shift_report_materials")

    migration_db.downgrade(before)

    with migration_db.engine.connect() as connection:
        restored = {
            row.shift_report_material_id: row._asdict()
            for row in _rows(connection, "SELECT * FROM shift_report_materials")
        }
        # Column order changes (material is re-added last); values must not.
        assert {key: restored[key] for key in original} == original
        assert set(restored) == set(original) | {late, manual}
        assert (
            connection.scalar(
                text(
                    "SELECT count(*) FROM shift_report_materials_unmatched_archive WHERE restored_at IS NULL"
                )
            )
            == 0
        )


@pytest.mark.parametrize("conflict", ["uuid", "shift_report", "created_by"])
def test_archive_restore_conflict_fails_downgrade_and_keeps_archive(
    migration_db, conflict
):
    before = migration_db.upgrade_to_before(LINK_SHIFT_MATERIALS)
    with migration_db.engine.begin() as connection:
        user = _user(connection)
        project = _project(connection, user)
        work = insert(connection, "works", created_by=user)["work_id"]
        material = insert(connection, "materials")["material_id"]
        project_work = insert(
            connection, "project_works", project=project, work=work, created_by=user
        )["project_work_id"]
        project_material = insert(
            connection,
            "project_materials",
            project=project,
            project_work=project_work,
            material=material,
            created_by=user,
        )["project_material_id"]
        report = _shift(connection, user, project)
        archived_id = insert(
            connection,
            "shift_report_materials",
            shift_report=report,
            material=material,
            created_by=user,
        )["shift_report_material_id"]  # no detail: archived by the upgrade

    migration_db.upgrade(REQUIRE_SHIFT_PROJECT_MATERIAL)
    archive_sql = "SELECT * FROM shift_report_materials_unmatched_archive"
    with migration_db.engine.begin() as connection:
        if conflict == "uuid":  # the id was reused after archiving
            insert(
                connection,
                "shift_report_materials",
                shift_report_material_id=archived_id,
                shift_report=report,
                project_material=project_material,
                created_by=user,
            )
        else:  # the archive has no FKs: the referenced row may be gone
            connection.execute(
                text(f"UPDATE shift_report_materials_unmatched_archive SET {conflict} = :id"),
                {"id": uuid4()},
            )
        archived = _rows(connection, archive_sql)

    with pytest.raises(sa.exc.IntegrityError):
        migration_db.downgrade(before)

    # Nothing is restored half-way or silently dropped.
    assert migration_db.current() == REQUIRE_SHIFT_PROJECT_MATERIAL
    with migration_db.engine.connect() as connection:
        assert _rows(connection, archive_sql) == archived
        assert "material" not in _columns(connection, "shift_report_materials")


def test_mailing_backfill_links_only_manual_bulk_and_downgrade_keeps_history(
    migration_db,
):
    before = migration_db.upgrade_to_before(NOTIFICATION_MAILINGS)
    with migration_db.engine.begin() as connection:
        author = _user(connection)
        api_key = insert(connection, "api_keys")["api_key_id"]
        old_permission = insert(
            connection, "permission_types", code="notifications-admin-bulk"
        )["permission_type_id"]
        insert(
            connection,
            "key_permission_type_relations",
            api_key_id=api_key,
            permission_type_id=old_permission,
        )
        manual, orphaned, automatic, lookalike = uuid4(), uuid4(), uuid4(), uuid4()
        for index, (notification, kind, created_by, key) in enumerate(
            (
                (manual, "admin.bulk", author, "admin-bulk:aaa"),
                (orphaned, "admin.bulk", None, "admin-bulk:bbb"),  # author hard-deleted
                (automatic, "shift.completed", None, "shift.completed:1"),
                (lookalike, "admin.bulk", author, "manual:not-from-bulk"),
            )
        ):
            insert(
                connection,
                "notifications",
                notification_id=notification,
                notification_type=kind,
                title=f"T{index}",
                created_at=1000 + index,
                created_by=created_by,
                idempotency_key=key,
            )
            insert(
                connection,
                "notification_recipients",
                notification_id=notification,
                user_id=author,
            )
        recipients = _rows(
            connection, "SELECT * FROM notification_recipients ORDER BY 1"
        )
        codes = _rows(connection, "SELECT code FROM permission_types ORDER BY code")

    migration_db.upgrade(NOTIFICATION_MAILINGS)

    with migration_db.engine.begin() as connection:
        assert _rows(
            connection,
            "SELECT mailing_id, notification_type, title, created_by, created_at"
            " FROM notification_mailings ORDER BY created_at",
        ) == [
            (manual, "admin.bulk", "T0", author, 1000),
            (orphaned, "admin.bulk", "T1", None, 1001),
        ]
        assert dict(
            _rows(connection, "SELECT notification_id, mailing_id FROM notifications")
        ) == {
            manual: manual,
            orphaned: orphaned,
            automatic: None,
            lookalike: None,
        }
        assert (
            _rows(connection, "SELECT * FROM notification_recipients ORDER BY 1")
            == recipients
        )
        # New permissions are registered only: no existing key receives them.
        assert (
            connection.scalar(
                text("SELECT count(*) FROM key_permission_type_relations")
            )
            == 1
        )
        # An admin grants them before a rollback; downgrade must still succeed.
        new_codes = {
            code for (code,) in _rows(connection, "SELECT code FROM permission_types")
        } - {code for (code,) in codes}
        assert new_codes
        connection.execute(
            text(
                "INSERT INTO key_permission_type_relations (id, api_key_id, permission_type_id)"
                " SELECT gen_random_uuid(), :key, permission_type_id FROM permission_types"
                " WHERE code IN :codes"
            ).bindparams(sa.bindparam("codes", expanding=True)),
            {"key": api_key, "codes": sorted(new_codes)},
        )

    migration_db.downgrade(before)

    with migration_db.engine.connect() as connection:
        assert "mailing_id" not in _columns(connection, "notifications")
        assert connection.scalar(text("SELECT count(*) FROM notifications")) == 4
        assert (
            _rows(connection, "SELECT * FROM notification_recipients ORDER BY 1")
            == recipients
        )
        assert (
            _rows(connection, "SELECT code FROM permission_types ORDER BY code")
            == codes
        )
        assert _rows(
            connection,
            "SELECT api_key_id, permission_type_id FROM key_permission_type_relations",
        ) == [(api_key, old_permission)]


def test_allowances_keep_historical_payroll_and_downgrade_protects_snapshots(
    migration_db,
):
    before = migration_db.upgrade_to_before(ALLOWANCES)
    payroll_sql = (
        "SELECT * FROM shift_reports JOIN shift_report_details"
        " ON shift_report_details.shift_report = shift_reports.shift_report_id"
    )
    with migration_db.engine.begin() as connection:
        user = _user(connection)
        project = _project(connection, user)
        shift = _shift(
            connection, user, project, night_shift=True, extreme_conditions=True
        )
        work = insert(connection, "works", created_by=user)["work_id"]
        insert(
            connection,
            "shift_report_details",
            shift_report=shift,
            work=work,
            summ=Decimal("1500.00"),
            created_by=user,
        )
        payroll = _rows(connection, payroll_sql)

    migration_db.upgrade(ALLOWANCES)

    with migration_db.engine.begin() as connection:
        assert _rows(connection, payroll_sql) == payroll  # nothing is recalculated
        allowance = insert(
            connection, "allowances", type="percentage", value=25, created_by=user
        )["allowance_id"]
        insert(
            connection,
            "shift_report_allowances",
            shift_report_id=shift,
            allowance_id=allowance,
            type="percentage",
            value=25,
            created_by=user,
        )
    with pytest.raises(RuntimeError, match="1 applied shift allowances"):
        migration_db.downgrade(before)
    with migration_db.engine.begin() as connection:
        assert (
            connection.scalar(text("SELECT count(*) FROM shift_report_allowances")) == 1
        )
        connection.execute(text("DELETE FROM shift_report_allowances"))

    migration_db.downgrade(before)

    with migration_db.engine.connect() as connection:
        assert _rows(connection, payroll_sql) == payroll


def test_allowance_snapshots_survive_follow_up_migrations_and_guards(migration_db):
    migration_db.upgrade(ALLOWANCES)
    with migration_db.engine.begin() as connection:
        user = _user(connection)
        shift = _shift(connection, user, _project(connection, user))
        fixed = insert(
            connection, "allowances", type="fixed", value=500, created_by=user
        )["allowance_id"]
        insert(
            connection,
            "shift_report_allowances",
            shift_report_id=shift,
            allowance_id=fixed,
            type="fixed",
            value=500,
            amount=Decimal("500.00"),
            created_by=user,
        )
    snapshot_sql = (
        "SELECT shift_report_id, allowance_id, name, type, value, amount"
        " FROM shift_report_allowances ORDER BY allowance_id"
    )
    with migration_db.engine.connect() as connection:
        snapshots = _rows(connection, snapshot_sql)

    migration_db.upgrade(EMPLOYEE_ALLOWANCES)

    with migration_db.engine.begin() as connection:
        assert _rows(connection, snapshot_sql) == snapshots  # money untouched
        assert _rows(connection, "SELECT source FROM shift_report_allowances") == [
            ("manual",)
        ]
        insert(
            connection,
            "employee_allowances",
            user_id=user,
            allowance_id=fixed,
            start_date=1,
            end_date=1,
            created_by=user,
        )
    with pytest.raises(RuntimeError, match="1 employee allowance periods"):
        migration_db.downgrade(ALLOWANCES)
    with migration_db.engine.begin() as connection:
        connection.execute(text("DELETE FROM employee_allowances"))
        connection.execute(
            text("UPDATE shift_report_allowances SET source = 'automatic'")
        )
    with pytest.raises(RuntimeError, match="1 automatic"):
        migration_db.downgrade(ALLOWANCES)

    # A snapshot without amount (unused intermediate model) blocks the NOT NULL step.
    with migration_db.engine.begin() as connection:
        percentage = insert(
            connection, "allowances", type="percentage", value=25, created_by=user
        )["allowance_id"]
        insert(
            connection,
            "shift_report_allowances",
            shift_report_id=shift,
            allowance_id=percentage,
            type="percentage",
            value=25,
            amount=None,
            created_by=user,
        )
    with pytest.raises(RuntimeError, match="percentage: 1 snapshots in 1 shifts"):
        migration_db.upgrade(ALLOWANCE_AMOUNT_NOT_NULL)
    with migration_db.engine.begin() as connection:
        assert (
            connection.scalar(text("SELECT count(*) FROM shift_report_allowances")) == 2
        )
        connection.execute(
            text("UPDATE shift_report_allowances SET amount = 250 WHERE amount IS NULL")
        )

    migration_db.upgrade(ALLOWANCE_IS_DEFAULT)

    with migration_db.engine.connect() as connection:
        # Existing allowances must not start applying to every shift automatically.
        assert _rows(connection, "SELECT is_default FROM allowances") == [
            (False,),
            (False,),
        ]
        assert len(_rows(connection, snapshot_sql)) == 2


def test_leave_audit_seconds_become_milliseconds_once(migration_db):
    before = migration_db.upgrade_to_before(LEAVE_TIMESTAMPS_MS)
    with migration_db.engine.begin() as connection:
        user = _user(connection)
        rows = (
            # audit columns written in seconds
            (1700000000000, 1700000000000, 1765000000, 1765000500),
            # already milliseconds
            (1700000000000, 1700000000000, 1765000000000, None),
            # small period values are not audit columns: left as is
            (1700000000, 1700000001, 1765000000000, 1765000000),
        )
        for number, values in enumerate(rows):
            insert(
                connection,
                "leaves",
                leave_id=uuid4(),
                reason="vacation",
                user_id=user,
                responsible_id=user,
                created_by=user,
                comment=str(number),
                **dict(
                    zip(("start_date", "end_date", "created_at", "updated_at"), values)
                ),
            )

    expected = [
        (1700000000000, 1700000000000, 1765000000000, 1765000500000),
        (1700000000000, 1700000000000, 1765000000000, None),
        (1700000000, 1700000001, 1765000000000, 1765000000000),
    ]
    sql = "SELECT start_date, end_date, created_at, updated_at FROM leaves ORDER BY comment"
    for _ in range(2):  # downgrade is a no-op, so the second upgrade re-runs the UPDATE
        migration_db.upgrade(LEAVE_TIMESTAMPS_MS)
        with migration_db.engine.connect() as connection:
            assert _rows(connection, sql) == expected
        migration_db.downgrade(before)


def test_existing_work_lines_keep_norm_based_materials(migration_db):
    migration_db.upgrade_to_before(MANUAL_MATERIALS)
    with migration_db.engine.begin() as connection:
        user = _user(connection)
        shift = _shift(connection, user, _project(connection, user))
        work = insert(connection, "works", created_by=user)["work_id"]
        insert(
            connection,
            "shift_report_details",
            shift_report=shift,
            work=work,
            created_by=user,
        )

    migration_db.upgrade(MANUAL_MATERIALS)

    with migration_db.engine.connect() as connection:
        # false keeps consumption syncing from norms on edit, as before the migration.
        assert _rows(
            connection, "SELECT manual_materials FROM shift_report_details"
        ) == [(False,)]
