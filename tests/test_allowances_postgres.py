"""OK-161: allowance catalog, availability and shift snapshots on real PostgreSQL."""

import threading
import time
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from app.database.managers.allowances_manager import AllowancesManager
from app.database.models import (
    Allowances,
    ProjectAllowances,
    Projects,
    ProjectWorks,
    ShiftReportAllowances,
    ShiftReportDetails,
    ShiftReports,
    WorkPrices,
)

D = Decimal


def auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def work_line(db_session, seed_work, seed_project, seed_admin):
    """Price 100 for the default performer category 0: 10 units = 1000 base payroll."""
    db_session.add(
        WorkPrices(
            work_price_id=uuid4(), work=seed_work["work_id"], category=0, price=100,
            created_by=seed_admin["user_id"], deleted=False,
        )
    )
    project_work = ProjectWorks(
        project_work_id=uuid4(), project=UUID(seed_project["project_id"]),
        work=UUID(seed_work["work_id"]), quantity=100, price=150,
        created_by=UUID(seed_admin["user_id"]),
    )
    db_session.add(project_work)
    db_session.commit()
    return {"project_work": str(project_work.project_work_id), "work": seed_work["work_id"], "quantity": 10}


@pytest.fixture
def add_allowance(client, jwt_token_admin, seed_project):
    def add(name, type_="percentage", value=25, available=True, project=None):
        response = client.post(
            "/allowances/add", json={"name": name, "type": type_, "value": value},
            headers=auth(jwt_token_admin),
        )
        assert response.status_code == 200, response.json
        allowance_id = response.json["allowance_id"]
        if available:
            link(project or seed_project["project_id"], [allowance_id], add=True)
        return allowance_id

    def link(project_id, ids, add=False):
        if add:
            current = [
                str(row["allowance_id"])
                for row in AllowancesManager().list_allowances(project_id=UUID(project_id))
            ]
            ids = current + ids
        response = client.patch(
            f"/allowances/project/{project_id}/edit", json={"allowance_ids": ids},
            headers=auth(jwt_token_admin),
        )
        assert response.status_code == 200, response.json

    add.link = link  # type: ignore[attr-defined]
    return add


def shift_payload(seed_user, seed_project, work_line, **extra):
    return {
        "user": seed_user["user_id"], "date": 1735689600000,
        "project": seed_project["project_id"], "details": [work_line], **extra,
    }


def create(client, token, payload, key=None, url="/shift_reports/add"):
    headers = auth(token)
    if key:
        headers["Idempotency-Key"] = key
    return client.post(url, json=payload, headers=headers)


def summ(db_session, shift_id):
    db_session.expire_all()
    return [
        row.summ for row in db_session.query(ShiftReportDetails).filter_by(shift_report=UUID(shift_id))
    ]


def payroll(db_session, shift_id):
    """Shift payroll: base lines + snapshot amounts (allowances need work lines)."""
    lines = summ(db_session, shift_id)
    amounts = [amount for *_, amount in snapshots(db_session, shift_id)]
    return sum(lines, D(0)) + (sum(amounts, D(0)) if lines else D(0))


def snapshots(db_session, shift_id):
    db_session.expire_all()
    return sorted(
        (row.name, row.type, row.value, row.amount)
        for row in db_session.query(ShiftReportAllowances).filter_by(shift_report_id=UUID(shift_id))
    )


# Catalog and availability


def test_admin_creates_edits_archives_and_lists_allowances(client, jwt_token_admin, add_allowance, seed_project):
    allowance_id = add_allowance("Ночная", value=-12.5, available=False)
    headers = auth(jwt_token_admin)
    view = client.get(f"/allowances/{allowance_id}/view", headers=headers).json["allowance"]
    assert (view["name"], view["type"], view["value"], view["is_active"]) == ("Ночная", "percentage", -12.5, True)

    edited = client.patch(
        f"/allowances/{allowance_id}/edit", json={"value": 30, "is_active": False}, headers=headers
    )
    assert edited.status_code == 200, edited.json
    view = client.get(f"/allowances/{allowance_id}/view", headers=headers).json["allowance"]
    assert (view["value"], view["is_active"], view["updated_by"] is not None) == (30, False, True)

    assert client.get("/allowances/all?is_active=false", headers=headers).json["allowances"][0]["allowance_id"] == allowance_id
    assert client.get("/allowances/all?is_active=true", headers=headers).json["allowances"] == []
    assert client.get(f"/allowances/all?project_id={seed_project['project_id']}", headers=headers).json["allowances"] == []
    add_allowance.link(seed_project["project_id"], [allowance_id])
    listed = client.get(f"/allowances/all?project_id={seed_project['project_id']}", headers=headers).json
    assert [item["allowance_id"] for item in listed["allowances"]] == [allowance_id]


def test_catalog_validation_and_duplicates(client, jwt_token_admin, add_allowance, seed_project):
    headers = auth(jwt_token_admin)
    add_allowance("Вахта")
    assert client.post("/allowances/add", json={"name": "Вахта", "type": "fixed", "value": 1}, headers=headers).status_code == 409
    assert client.post("/allowances/add", json={"name": "X", "type": "fixed", "value": "1.005"}, headers=headers).status_code == 400
    assert client.post("/allowances/add", json={"name": "X", "type": "bonus", "value": 1}, headers=headers).status_code == 400
    assert client.patch(f"/allowances/{uuid4()}/edit", json={"value": 1}, headers=headers).status_code == 404
    response = client.patch(f"/allowances/project/{seed_project['project_id']}/edit", json={"allowance_ids": [str(uuid4())]}, headers=headers)
    assert response.status_code == 404


def test_fixed_edit_to_three_decimals_is_rejected_under_lock(client, jwt_token_admin, add_allowance):
    allowance_id = add_allowance("Проезд", "percentage", "12.345", available=False)
    response = client.patch(f"/allowances/{allowance_id}/edit", json={"type": "fixed"}, headers=auth(jwt_token_admin))
    assert response.status_code == 400


@pytest.fixture
def leader_project(db_session, seed_project, seed_leader):
    """seed_project led by seed_leader (its default leader is seed_user)."""
    db_session.get(Projects, UUID(seed_project["project_id"])).project_leader = UUID(seed_leader["user_id"])
    db_session.commit()
    return seed_project["project_id"]


CATALOG_ROLES = [("jwt_token_admin", True), ("jwt_token_manager", True), ("jwt_token_leader", True), ("jwt_token_user", False)]


@pytest.mark.parametrize("token, allowed", CATALOG_ROLES)
def test_global_catalog_management_roles(client, request, db_session, add_allowance, token, allowed):
    headers = auth(request.getfixturevalue(token))
    existing = add_allowance("Север", available=False)
    created = client.post("/allowances/add", json={"name": "N", "type": "fixed", "value": 1, "is_default": True}, headers=headers)
    assert created.status_code == (200 if allowed else 403), created.json
    for body in ({"value": 7}, {"is_default": True}, {"is_active": False}, {"is_active": True}):
        response = client.patch(f"/allowances/{existing}/edit", json=body, headers=headers)
        assert response.status_code == (200 if allowed else 403), response.json
    db_session.expire_all()
    row = db_session.get(Allowances, UUID(existing))
    assert (row.value, row.is_default) == ((D(7), True) if allowed else (D(25), False))
    assert db_session.query(Allowances).count() == (2 if allowed else 1)
    assert client.get(f"/allowances/{existing}/view", headers=headers).status_code == (200 if allowed else 403)


@pytest.mark.parametrize("token, allowed", CATALOG_ROLES)
@pytest.mark.parametrize("query", ["", "?is_active=true", "?name=A&type=percentage", "?project_id={p}", "?available_for_project_id={p}&is_active=true"])
def test_catalog_reads_need_catalog_role(client, request, seed_project, leader_project, token, allowed, query):
    """A user sees allowances only on own shifts, never through the catalog."""
    response = client.get("/allowances/all" + query.format(p=leader_project), headers=auth(request.getfixturevalue(token)))
    assert response.status_code == (200 if allowed else 403), response.json


SPEC_ROLES = [*CATALOG_ROLES[:3], ("jwt_token_other_leader", False), ("jwt_token_user", False)]


@pytest.mark.parametrize("token, allowed", SPEC_ROLES)
def test_specification_links_need_own_specification(client, request, db_session, add_allowance, leader_project, token, allowed):
    a = add_allowance("Link", available=False)
    headers = auth(request.getfixturevalue(token))
    response = client.patch(f"/allowances/project/{leader_project}/edit", json={"allowance_ids": [a]}, headers=headers)
    assert response.status_code == (200 if allowed else 403), response.json
    assert db_session.query(ProjectAllowances).count() == (1 if allowed else 0)
    assert client.get(f"/allowances/all?project_id={leader_project}", headers=headers).status_code == (200 if allowed else 403)
    # Selection for shift workflows is not relationship management.
    selectable = client.get(f"/allowances/all?available_for_project_id={leader_project}&is_active=true", headers=headers)
    assert selectable.status_code == (403 if token == "jwt_token_user" else 200)


def test_api_key_with_permission_still_manages_specification_links(client, db_session, add_allowance, leader_project):
    from app.database.models import ApiKeys, KeyPermissionTypeRelations, PermissionTypes
    from app.domain.api_keys import hash_api_key
    from app.utils.api_key_permissions import set_api_key_permissions

    a = add_allowance("Key", available=False)
    set_api_key_permissions()
    raw_key = str(uuid4())
    key = ApiKeys(api_key_id=uuid4(), name="allowance-key", api_key_hashed=hash_api_key(raw_key))
    db_session.add(key)
    db_session.commit()
    url, body = f"/allowances/project/{leader_project}/edit", {"allowance_ids": [a]}
    assert client.patch(url, json=body, headers={"API-Key": raw_key}).status_code == 403
    permission = db_session.query(PermissionTypes).filter_by(code="allowances-project-edit").one()
    db_session.add(KeyPermissionTypeRelations(api_key_id=key.api_key_id, permission_type_id=permission.permission_type_id))
    db_session.commit()
    assert client.patch(url, json=body, headers={"API-Key": raw_key}).status_code == 200


def test_duplicate_availability_is_rejected_by_the_database(db_session, add_allowance, seed_project, seed_admin):
    from sqlalchemy.exc import IntegrityError

    allowance_id = add_allowance("Дубль")
    db_session.add(ProjectAllowances(project_id=UUID(seed_project["project_id"]), allowance_id=UUID(allowance_id), created_by=UUID(seed_admin["user_id"])))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


# Shift creation


def test_single_create_adds_percentages_from_the_same_base(client, jwt_token_admin, db_session, add_allowance, seed_user, seed_project, work_line):
    a = add_allowance("A", value=25)
    b = add_allowance("B", value=20)
    response = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, allowances=[a, b, a]))
    assert response.status_code == 200, response.json
    shift_id = response.json["shift_report_id"]
    # Lines keep the base; each percentage is shift-level money from the same base.
    assert summ(db_session, shift_id) == [D("1000.00")]
    assert snapshots(db_session, shift_id) == [("A", "percentage", D("25"), D("250.00")), ("B", "percentage", D("20"), D("200.00"))]
    assert payroll(db_session, shift_id) == D("1450.00")
    view = client.get(f"/shift_reports/{shift_id}/view", headers=auth(jwt_token_admin)).json["shift_report"]
    assert sorted((item["name"], item["value"]) for item in view["allowances"]) == [("A", 25.0), ("B", 20.0)]
    listed = client.get("/shift_reports/all", headers=auth(jwt_token_admin)).json["shift_reports"]
    assert len(listed[0]["allowances"]) == 2


@pytest.mark.parametrize("reason", ["not_linked", "archived", "unknown"])
def test_unavailable_allowance_is_a_422_and_creates_nothing(client, jwt_token_admin, db_session, add_allowance, seed_user, seed_project, work_line, reason):
    allowance_id = {
        "not_linked": lambda: add_allowance("Чужая", available=False),
        "archived": lambda: add_allowance("Архив"),
        "unknown": lambda: str(uuid4()),
    }[reason]()
    if reason == "archived":
        client.patch(f"/allowances/{allowance_id}/edit", json={"is_active": False}, headers=auth(jwt_token_admin))
    response = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, allowances=[allowance_id]))
    assert response.status_code == 422, response.json
    assert response.json["code"] == "ALLOWANCE_UNAVAILABLE"
    assert response.json["allowance_ids"] == [allowance_id]
    assert db_session.query(ShiftReports).count() == 0
    assert db_session.query(ShiftReportDetails).count() == 0


def test_bulk_applies_to_every_shift_and_rolls_back_on_invalid(client, jwt_token_admin, db_session, add_allowance, seed_user, seed_leader, seed_project, work_line):
    a = add_allowance("A", value=25)
    payload = shift_payload(seed_user, seed_project, work_line, allowances=[a])
    payload["user_ids"] = [seed_user["user_id"], seed_leader["user_id"]]
    del payload["user"]
    bad = dict(payload, allowances=[a, add_allowance("Чужая", available=False)])
    assert create(client, jwt_token_admin, bad, url="/shift_reports/add-bulk").status_code == 422
    assert db_session.query(ShiftReports).count() == 0
    assert db_session.query(ShiftReportAllowances).count() == 0

    response = create(client, jwt_token_admin, payload, url="/shift_reports/add-bulk")
    assert response.status_code == 200, response.json
    for shift_id in response.json["shift_report_ids"]:
        assert summ(db_session, shift_id) == [D("1000.00")]
        assert snapshots(db_session, shift_id) == [("A", "percentage", D("25"), D("250.00"))]


def test_legacy_flags_and_allowances_cannot_be_combined(client, jwt_token_admin, db_session, add_allowance, seed_user, seed_project, work_line):
    a = add_allowance("A")
    payload = shift_payload(seed_user, seed_project, work_line, night_shift=True, allowances=[a])
    assert create(client, jwt_token_admin, payload).status_code == 409
    assert db_session.query(ShiftReports).count() == 0

    shift_id = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, allowances=[a])).json["shift_report_id"]
    before = shift_state(db_session, shift_id)
    response = client.patch(f"/shift_reports/{shift_id}/edit", json={"extreme_conditions": True}, headers=auth(jwt_token_admin))
    assert response.status_code == 409
    assert shift_state(db_session, shift_id) == before
    assert (before["flags"], before["payroll"]) == ((False, False), D("1250.00"))


def test_flag_edit_reprices_in_the_same_transaction(client, jwt_token_admin, db_session, seed_user, seed_project, work_line):
    shift_id = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, night_shift=True)).json["shift_report_id"]
    headers = auth(jwt_token_admin)

    # Rejected switch from the legacy flag to allowances: flag and pay stay.
    before = shift_state(db_session, shift_id)
    response = client.patch(f"/shift_reports/{shift_id}/edit", json={"night_shift": False, "allowances": [str(uuid4())]}, headers=headers)
    assert response.status_code == 422
    assert response.json["code"] == "ALLOWANCE_UNAVAILABLE"
    assert shift_state(db_session, shift_id) == before
    assert (before["flags"], before["payroll"]) == ((True, False), D("1250.00"))

    assert client.patch(f"/shift_reports/{shift_id}/edit", json={"night_shift": False}, headers=headers).status_code == 200
    assert summ(db_session, shift_id) == [D("1000.00")]


def test_production_update_listener_never_writes_payroll(client, jwt_token_admin, db_session, seed_user, seed_project, work_line):
    """Listeners are off under TESTING; call the real after_update body directly."""
    from app.database.event_listeners import notify_on_shift_reports_change

    shift_id = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line)).json["shift_report_id"]
    before = shift_state(db_session, shift_id)
    # Detached copy with a flipped flag: what the old listener repriced from.
    target = ShiftReports(
        shift_report_id=UUID(shift_id), user=UUID(seed_user["user_id"]),
        project=UUID(seed_project["project_id"]), signed=False,
        night_shift=True, extreme_conditions=True,
    )
    notify_on_shift_reports_change(target, "update")
    assert shift_state(db_session, shift_id) == before


def test_legacy_night_and_extreme_payroll_is_unchanged(client, jwt_token_admin, db_session, seed_user, seed_project, work_line):
    payload = shift_payload(seed_user, seed_project, work_line, night_shift=True, extreme_conditions=True)
    shift_id = create(client, jwt_token_admin, payload).json["shift_report_id"]
    assert summ(db_session, shift_id) == [D("1500.00")]  # 100 * 1.5 * 10, as before OK-161
    detail_id = db_session.query(ShiftReportDetails).one().shift_report_detail_id
    response = client.patch(f"/shift_report_details/{detail_id}/edit", json={"quantity": 3}, headers=auth(jwt_token_admin))
    assert response.status_code == 200, response.json
    assert summ(db_session, shift_id) == [D("450.00")]


def test_user_cannot_set_allowances(client, jwt_token_user, add_allowance, seed_user, seed_project, work_line, seed_shift_report):
    a = add_allowance("A")
    response = client.patch(f"/shift_reports/{seed_shift_report['shift_report_id']}/edit", json={"allowances": [a]}, headers=auth(jwt_token_user))
    assert response.status_code == 403


@pytest.mark.parametrize("token, field, status", [
    ("jwt_token_leader", "allowances", 200),
    ("jwt_token_leader", "excluded_allowances", 200),
    ("jwt_token_other_leader", "allowances", 403),
    ("jwt_token_other_leader", "excluded_allowances", 403),
    ("jwt_token_other_leader", None, 200),  # shift creation itself is not scoped
])
def test_project_leader_sets_allowances_only_on_own_specification(client, request, db_session, add_allowance, seed_user, seed_project, work_line, leader_project, token, field, status):
    a = add_allowance("A")
    extra = {field: [a]} if field else {}
    response = create(client, request.getfixturevalue(token), shift_payload(seed_user, seed_project, work_line, **extra))
    assert response.status_code == status, response.json
    assert db_session.query(ShiftReports).count() == (1 if status == 200 else 0)


@pytest.mark.parametrize("token, can_view, can_modify", [
    ("jwt_token_admin", True, True),
    ("jwt_token_manager", True, True),
    ("jwt_token_leader", True, True),
    ("jwt_token_other_leader", False, False),
    ("jwt_token_user", True, False),  # the shift employee
])
def test_shift_allowances_view_versus_modify(client, request, jwt_token_admin, db_session, add_allowance, seed_user, seed_project, work_line, leader_project, token, can_view, can_modify):
    a, b = add_allowance("A"), add_allowance("B")
    shift = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, allowances=[a])).json["shift_report_id"]
    headers = auth(request.getfixturevalue(token))

    view = client.get(f"/shift_reports/{shift}/view", headers=headers).json["shift_report"]
    assert [item["name"] for item in view["allowances"] or []] == (["A"] if can_view else [])
    assert (view["shift_report_payroll_sum"] is None) is not can_view
    # The list is already scoped: an unrelated leader does not get the shift at all.
    listed = client.get("/shift_reports/all", headers=headers).json["shift_reports"]
    assert [[item["name"] for item in row["allowances"]] for row in listed] == ([["A"]] if can_view else [])

    for body in ({"allowances": [a, b]}, {"allowances": []}):
        response = client.patch(f"/shift_reports/{shift}/edit", json=body, headers=headers)
        assert response.status_code == (200 if can_modify else 403), response.json
    # Edit has no excluded_allowances: the field is dropped, never a write path.
    response = client.patch(f"/shift_reports/{shift}/edit", json={"excluded_allowances": [a]}, headers=headers)
    assert response.status_code == 200, response.json
    assert [name for name, *_ in snapshots(db_session, shift)] == ([] if can_modify else ["A"])
    # Omitting allowances keeps ordinary edits working for every role.
    response = client.patch(f"/shift_reports/{shift}/edit", json={"comment": "ok"}, headers=headers)
    assert response.status_code == 200, response.json


def test_project_leader_cannot_move_allowances_to_foreign_specification(client, jwt_token_admin, jwt_token_leader, db_session, add_allowance, seed_user, seed_project, work_line, leader_project, seed_project_other):
    a = add_allowance("A")
    shift = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line)).json["shift_report_id"]
    response = client.patch(f"/shift_reports/{shift}/edit", json={"project": seed_project_other["project_id"], "allowances": [a]}, headers=auth(jwt_token_leader))
    assert response.status_code == 403, response.json
    db_session.expire_all()
    assert str(db_session.get(ShiftReports, UUID(shift)).project) == leader_project
    assert snapshots(db_session, shift) == []


# History


def test_snapshots_survive_catalog_edit_archive_and_availability_removal(client, jwt_token_admin, db_session, add_allowance, seed_user, seed_project, work_line):
    a = add_allowance("A", value=25)
    shift_id = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, allowances=[a])).json["shift_report_id"]
    headers = auth(jwt_token_admin)
    client.patch(f"/allowances/{a}/edit", json={"name": "A2", "value": 40, "is_active": False}, headers=headers)
    add_allowance.link(seed_project["project_id"], [])

    assert snapshots(db_session, shift_id) == [("A", "percentage", D("25"), D("250.00"))]
    view = client.get(f"/shift_reports/{shift_id}/view", headers=headers).json["shift_report"]
    assert [(item["name"], item["value"]) for item in view["allowances"]] == [("A", 25.0)]
    # A new work line: base 1200, the saved 25% (not the catalog 40%) reprices to 300.
    response = client.post("/shift_report_details/add", json={**work_line, "shift_report": shift_id, "quantity": 2}, headers=headers)
    assert response.status_code == 200, response.json
    assert sorted(summ(db_session, shift_id)) == [D("200.00"), D("1000.00")]
    assert snapshots(db_session, shift_id) == [("A", "percentage", D("25"), D("300.00"))]
    # Unrelated shift edit keeps the saved selection.
    assert client.patch(f"/shift_reports/{shift_id}/edit", json={"comment": "x"}, headers=headers).status_code == 200
    assert snapshots(db_session, shift_id) == [("A", "percentage", D("25"), D("300.00"))]
    assert payroll(db_session, shift_id) == D("1500.00")


def test_new_applications_use_current_settings(client, jwt_token_admin, db_session, add_allowance, seed_user, seed_project, work_line):
    a = add_allowance("A", value=25)
    first = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, allowances=[a])).json["shift_report_id"]
    client.patch(f"/allowances/{a}/edit", json={"value": 10}, headers=auth(jwt_token_admin))
    second = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, date=1735776000000, allowances=[a])).json["shift_report_id"]
    assert (payroll(db_session, first), payroll(db_session, second)) == (D("1250.00"), D("1100.00"))
    assert summ(db_session, first) == summ(db_session, second) == [D("1000.00")]


def test_edit_replaces_selection_and_keeps_saved_rates(client, jwt_token_admin, db_session, add_allowance, seed_user, seed_project, work_line):
    a = add_allowance("A", value=25)
    b = add_allowance("B", value=20)
    headers = auth(jwt_token_admin)
    shift_id = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, allowances=[a])).json["shift_report_id"]
    client.patch(f"/allowances/{a}/edit", json={"value": 50}, headers=headers)

    response = client.patch(f"/shift_reports/{shift_id}/edit", json={"allowances": [a, b]}, headers=headers)
    assert response.status_code == 200, response.json
    # A keeps its saved 25%, B is new and snapshotted now: 1000 + 250 + 200.
    assert payroll(db_session, shift_id) == D("1450.00")
    assert snapshots(db_session, shift_id) == [("A", "percentage", D("25"), D("250.00")), ("B", "percentage", D("20"), D("200.00"))]

    assert client.patch(f"/shift_reports/{shift_id}/edit", json={"allowances": []}, headers=headers).status_code == 200
    assert payroll(db_session, shift_id) == D("1000.00")
    assert snapshots(db_session, shift_id) == []
    # Re-adding A now takes the current catalog rate (a new application).
    client.patch(f"/shift_reports/{shift_id}/edit", json={"allowances": [a]}, headers=headers)
    assert payroll(db_session, shift_id) == D("1500.00")
    # No change of the selection ever touched the base lines.
    assert summ(db_session, shift_id) == [D("1000.00")]


def test_failed_edit_rolls_back_selection_and_amounts(client, jwt_token_admin, db_session, add_allowance, seed_user, seed_project, work_line):
    a = add_allowance("A", value=25)
    shift_id = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, allowances=[a])).json["shift_report_id"]
    response = client.patch(f"/shift_reports/{shift_id}/edit", json={"allowances": [str(uuid4())]}, headers=auth(jwt_token_admin))
    assert response.status_code == 422
    assert summ(db_session, shift_id) == [D("1000.00")]
    assert snapshots(db_session, shift_id) == [("A", "percentage", D("25"), D("250.00"))]


def test_idempotent_replay_keeps_original_rates(client, jwt_token_admin, db_session, add_allowance, seed_user, seed_project, work_line):
    a = add_allowance("A", value=25)
    payload = shift_payload(seed_user, seed_project, work_line, allowances=[a])
    first = create(client, jwt_token_admin, payload, key="ok-161-replay")
    client.patch(f"/allowances/{a}/edit", json={"value": 80}, headers=auth(jwt_token_admin))
    replay = create(client, jwt_token_admin, payload, key="ok-161-replay")
    assert replay.status_code == 200
    assert replay.json["shift_report_id"] == first.json["shift_report_id"]
    assert db_session.query(ShiftReports).count() == 1
    assert payroll(db_session, first.json["shift_report_id"]) == D("1250.00")
    # A different allowance selection under the same key is another request.
    other = dict(payload, allowances=[])
    assert create(client, jwt_token_admin, other, key="ok-161-replay").status_code == 409


# Moving a shift to another specification


@pytest.fixture
def other_project(db_session, seed_project):
    project = Projects(
        project_id=uuid4(), name="Destination", object=UUID(seed_project["object"]),
        project_leader=UUID(seed_project["project_leader"]),
        created_by=UUID(seed_project["created_by"]), deleted=False, status="in_progress",
    )
    db_session.add(project)
    db_session.commit()
    return str(project.project_id)


def shift_state(db_session, shift_id):
    """Everything a rejected move must leave untouched."""
    db_session.expire_all()
    shift = db_session.get(ShiftReports, UUID(shift_id))
    lines = summ(db_session, shift_id)
    shots = snapshots(db_session, shift_id)
    fixed = sum((amount for *_, amount in shots), D(0))
    return {
        "project": shift.project, "flags": (shift.night_shift, shift.extreme_conditions),
        "snapshots": shots, "summ": lines, "payroll": sum(lines, D(0)) + fixed,
    }


@pytest.fixture
def moving_shift(client, jwt_token_admin, add_allowance, seed_user, seed_project, work_line, other_project):
    """Shift with A 25% (on both specs) and fixed F 500 (source spec only): 1250 + 500."""
    a = add_allowance("A", value=25)
    add_allowance.link(other_project, [a], add=True)
    f = add_allowance("F", type_="fixed", value=500)
    shift_id = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, allowances=[a, f])).json["shift_report_id"]
    return {"shift": shift_id, "a": a, "f": f, "to": other_project}


def move(client, token, shift_id, project, **extra):
    return client.patch(f"/shift_reports/{shift_id}/edit", json={"project": project, **extra}, headers=auth(token))


def test_move_keeps_allowances_available_on_destination_with_saved_rates(client, jwt_token_admin, db_session, add_allowance, moving_shift):
    m = moving_shift
    add_allowance.link(m["to"], [m["a"], m["f"]])
    # Catalog rates change after application: the move keeps the saved ones.
    client.patch(f"/allowances/{m['a']}/edit", json={"name": "A2", "value": 50}, headers=auth(jwt_token_admin))
    client.patch(f"/allowances/{m['f']}/edit", json={"value": 900}, headers=auth(jwt_token_admin))
    before = shift_state(db_session, m["shift"])

    response = move(client, jwt_token_admin, m["shift"], m["to"])
    assert response.status_code == 200, response.json
    after = shift_state(db_session, m["shift"])
    assert after == {**before, "project": UUID(m["to"])}
    assert after["snapshots"] == [("A", "percentage", D("25"), D("250.00")), ("F", "fixed", D("500"), D("500.00"))]
    assert after["payroll"] == D("1750.00")


@pytest.mark.parametrize("reason", ["not_linked", "archived"])
def test_move_with_unavailable_kept_allowance_is_rejected_without_changes(client, jwt_token_admin, db_session, add_allowance, moving_shift, reason):
    m = moving_shift
    if reason == "archived":
        add_allowance.link(m["to"], [m["a"], m["f"]])
        client.patch(f"/allowances/{m['f']}/edit", json={"is_active": False}, headers=auth(jwt_token_admin))
    before = shift_state(db_session, m["shift"])

    response = move(client, jwt_token_admin, m["shift"], m["to"])
    assert response.status_code == 422, response.json
    assert response.json["code"] == "ALLOWANCE_UNAVAILABLE"
    assert response.json["allowance_ids"] == [m["f"]]
    assert shift_state(db_session, m["shift"]) == before


def test_move_and_clear_allowances_in_one_request(client, jwt_token_admin, db_session, moving_shift):
    m = moving_shift  # F is not on the destination, but the client clears it.
    response = move(client, jwt_token_admin, m["shift"], m["to"], allowances=[])
    assert response.status_code == 200, response.json
    state = shift_state(db_session, m["shift"])
    assert (state["project"], state["snapshots"], state["payroll"]) == (UUID(m["to"]), [], D("1000.00"))


def test_move_and_replace_allowances_in_one_request(client, jwt_token_admin, db_session, add_allowance, moving_shift):
    m = moving_shift
    client.patch(f"/allowances/{m['a']}/edit", json={"value": 50}, headers=auth(jwt_token_admin))
    b = add_allowance("B", value=20, project=m["to"])
    # Keep A (saved 25%), drop F, add B at its current 20%: 1000 + 250 + 200.
    response = move(client, jwt_token_admin, m["shift"], m["to"], allowances=[m["a"], b])
    assert response.status_code == 200, response.json
    state = shift_state(db_session, m["shift"])
    assert state["project"] == UUID(m["to"])
    assert state["snapshots"] == [("A", "percentage", D("25"), D("250.00")), ("B", "percentage", D("20"), D("200.00"))]
    assert (state["summ"], state["payroll"]) == ([D("1000.00")], D("1450.00"))


def test_move_with_invalid_replacement_changes_nothing(client, jwt_token_admin, db_session, add_allowance, seed_project, moving_shift):
    m = moving_shift
    b = add_allowance("B", value=20, project=m["to"])
    c = add_allowance("C", value=10)  # source spec only
    before = shift_state(db_session, m["shift"])

    response = move(client, jwt_token_admin, m["shift"], m["to"], allowances=[m["a"], b, c])
    assert response.status_code == 422, response.json
    assert response.json["allowance_ids"] == [c]
    assert shift_state(db_session, m["shift"]) == before


def test_edit_without_move_keeps_archived_and_unlinked_snapshots(client, jwt_token_admin, db_session, add_allowance, seed_project, moving_shift):
    m = moving_shift
    headers = auth(jwt_token_admin)
    client.patch(f"/allowances/{m['a']}/edit", json={"is_active": False}, headers=headers)
    add_allowance.link(seed_project["project_id"], [])
    before = shift_state(db_session, m["shift"])

    assert client.patch(f"/shift_reports/{m['shift']}/edit", json={"comment": "x"}, headers=headers).status_code == 200
    # Same spec, explicitly kept selection: still no revalidation of kept allowances.
    response = move(client, jwt_token_admin, m["shift"], seed_project["project_id"], allowances=[m["a"], m["f"]])
    assert response.status_code == 200, response.json
    assert shift_state(db_session, m["shift"]) == before


# Fixed allowances and totals


def test_fixed_allowance_is_paid_once_per_shift_in_totals(client, jwt_token_admin, db_session, add_allowance, seed_user, seed_project, work_line):
    from app.adapters.template_generation.data_repository import (
        SQLAlchemyDocumentDataRepository,
    )
    from app.database.managers.projects_managers import ProjectsManager
    from app.use_cases.template_generation.build_data import printable_shift
    from app.use_cases.template_generation.dto import GenerationParameters

    fixed = add_allowance("Вахта", "fixed", 500)
    pct = add_allowance("A", value=10)
    headers = auth(jwt_token_admin)
    with_lines = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, details=[work_line, work_line], allowances=[fixed, pct])).json["shift_report_id"]
    no_lines = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, date=1735776000000, details=[], allowances=[fixed])).json["shift_report_id"]
    for shift_id in (with_lines, no_lines):
        assert client.patch(f"/shift_reports/{shift_id}/sign", headers=headers).status_code == 200

    # Lines keep the base; neither the 10% nor the fixed 500 is split into them.
    assert summ(db_session, with_lines) == [D("1000.00"), D("1000.00")]
    assert snapshots(db_session, with_lines) == [("A", "percentage", D("10"), D("200.00")), ("Вахта", "fixed", D("500"), D("500.00"))]
    view = client.get(f"/shift_reports/{with_lines}/view", headers=headers).json["shift_report"]
    assert (
        view["shift_report_details_sum"], view["shift_report_allowances_percentage_sum"],
        view["shift_report_allowances_fixed_sum"], view["shift_report_allowances_sum"],
        view["shift_report_payroll_sum"],
    ) == (2000.0, 200.0, 500.0, 700.0, 2700.0)
    empty = client.get(f"/shift_reports/{no_lines}/view", headers=headers).json["shift_report"]
    assert (empty["shift_report_allowances_fixed_sum"], empty["shift_report_payroll_sum"]) == (0, 0)

    project_id = UUID(seed_project["project_id"])
    assert AllowancesManager().payroll_sums([project_id]) == {
        project_id: {"base": D("2000.00"), "percentage": D("200.00"), "fixed": D("500.00")}
    }
    grouped = ProjectsManager()._build_grouped_project_stats([(project_id, "P")], detailed=False)
    expected = {
        "shift_report_details_summ": 2000.0,
        "shift_report_payroll_base_summ": 2000.0,
        "shift_report_allowances_percentage_summ": 200.0,
        "shift_report_allowances_fixed_summ": 500.0,
        "shift_report_allowances_summ": 700.0,
        "shift_report_payroll_summ": 2700.0,
    }
    assert {key: grouped["total"][key] for key in expected} == expected
    objects_total = ProjectsManager().get_all_objects_stats()["total"]
    assert {key: objects_total[key] for key in expected} == expected

    rows = SQLAlchemyDocumentDataRepository().shifts(GenerationParameters(shift_report_id=UUID(with_lines)), None, None)
    printed = printable_shift(rows[0])
    assert (
        printed["shift_report_details_sum"], printed["shift_report_allowances_percentage_sum"],
        printed["shift_report_allowances_fixed_sum"], printed["shift_report_payroll_sum"],
    ) == (D("2000.00"), D("200.00"), D("500.00"), D("2700.00"))
    assert sorted(item["name"] for item in printed["allowances"]) == ["A", "Вахта"]


def test_unsigned_fixed_allowance_is_not_in_statistics(client, jwt_token_admin, add_allowance, seed_user, seed_project, work_line):
    fixed = add_allowance("Вахта", "fixed", 500)
    create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, allowances=[fixed]))
    assert AllowancesManager().payroll_sums([UUID(seed_project["project_id"])]) == {}


# Concurrency


def _shift_in(session, seed_user, seed_project, seed_admin):
    shift = ShiftReports(
        shift_report_id=uuid4(), user=UUID(seed_user["user_id"]), date=1,
        project=UUID(seed_project["project_id"]), created_by=UUID(seed_admin["user_id"]),
    )
    session.add(shift)
    session.flush()
    return shift


def test_rate_change_waits_for_a_shift_applying_the_old_rate(test_app, add_allowance, seed_user, seed_project, seed_admin, db_session):
    from app.database.db_globals import Session

    a = UUID(add_allowance("A", value=25))
    applying = Session.session_factory()
    try:
        shift = _shift_in(applying, seed_user, seed_project, seed_admin)
        AllowancesManager.apply_to_shift(applying, shift, [a], UUID(seed_admin["user_id"]))
        done = threading.Event()

        def edit():
            AllowancesManager().update_allowance(a, value=D(40), updated_by=UUID(seed_admin["user_id"]))
            done.set()

        editor = threading.Thread(target=edit)
        editor.start()
        time.sleep(0.5)
        assert not done.is_set(), "the rate edit must wait for the applying transaction"
        applying.commit()
        editor.join(10)
        assert done.is_set()
    finally:
        applying.close()
    db_session.expire_all()
    assert db_session.query(ShiftReportAllowances).one().value == D("25")
    assert db_session.get(Allowances, a).value == D("40")


def test_archived_before_application_is_rejected(add_allowance, seed_user, seed_project, seed_admin):
    from app.database.db_globals import Session
    from app.domain.allowances import AllowanceUnavailableError

    a = UUID(add_allowance("A"))
    AllowancesManager().update_allowance(a, is_active=False, updated_by=UUID(seed_admin["user_id"]))
    session = Session.session_factory()
    try:
        shift = _shift_in(session, seed_user, seed_project, seed_admin)
        with pytest.raises(AllowanceUnavailableError):
            AllowancesManager.apply_to_shift(session, shift, [a], UUID(seed_admin["user_id"]))
    finally:
        session.rollback()
        session.close()


def test_swagger_documents_allowance_contracts(test_app):
    spec = test_app.test_client().get("/swagger.json").json
    for path in ("/allowances/add", "/allowances/all", "/allowances/{allowance_id}/view", "/allowances/{allowance_id}/edit", "/allowances/project/{project_id}/edit"):
        assert path in spec["paths"], path
    definitions = spec["definitions"]
    assert "allowances" in definitions["ShiftReportCreate"]["properties"]
    assert "allowances" in definitions["ShiftReportBulkCreate"]["properties"]
    assert "allowances" in definitions["ShiftReportEdit"]["properties"]
    assert "allowances" in definitions["ShiftReport"]["properties"]
    for field in ("shift_report_allowances_fixed_summ", "shift_report_allowances_percentage_summ", "shift_report_payroll_summ"):
        assert field in definitions["WorkStatsSummary"]["properties"]
        assert field not in definitions["WorkStatsItem"]["properties"]
        assert field in definitions["ProjectLeaderFactStats"]["properties"]
    for field in ("shift_report_allowances_percentage_sum", "shift_report_payroll_sum"):
        assert field in definitions["ShiftReport"]["properties"]
    assert "422" in spec["paths"]["/shift_reports/add"]["post"]["responses"]


def test_api_key_permissions_are_registered_not_granted():
    from app.utils.api_key_permissions import API_KEY_PERMISSIONS

    codes = {code for code, _ in API_KEY_PERMISSIONS}
    assert {"allowances-create", "allowances-edit", "allowances-list", "allowances-view", "allowances-project-edit"} <= codes


def test_edit_checks_leader_under_shift_lock_and_waits_for_leader_change(db_session, add_allowance, seed_user, seed_project, seed_leader, seed_other_leader, work_line, leader_project, client, jwt_token_admin):
    """Allowance edit by a leader: FOR SHARE on the specification inside the write."""
    import threading

    from sqlalchemy.orm import Session as OrmSession

    from app.database.db_globals import engine
    from app.database.managers.shift_reports_managers import ShiftReportsManager
    from app.domain.shift_reports import ShiftReportForbiddenError
    from tests.test_project_material_work_link_postgres import _wait_for_lock_wait

    a = add_allowance("A")
    shift = UUID(create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line)).json["shift_report_id"])
    leader = UUID(seed_leader["user_id"])

    def change_leader():
        with OrmSession(bind=engine) as other:
            other.query(Projects).filter_by(project_id=UUID(leader_project)).update({"project_leader": UUID(seed_other_leader["user_id"])})
            other.commit()

    def edit(session, allowances):
        return ShiftReportsManager(session=session).update_shift_report(
            shift, allowances=allowances, allowance_project_leader=leader, updated_by=leader,
        )

    with OrmSession(bind=engine) as editor:
        edit(editor, [UUID(a)])
        thread = threading.Thread(target=change_leader)
        thread.start()
        _wait_for_lock_wait()
        editor.commit()
    thread.join(10)
    assert [name for name, *_ in snapshots(db_session, str(shift))] == ["A"]

    # The leader changed after that commit; the next write sees it under the lock.
    with OrmSession(bind=engine) as editor, pytest.raises(ShiftReportForbiddenError):
        edit(editor, [])
    assert [name for name, *_ in snapshots(db_session, str(shift))] == ["A"]
