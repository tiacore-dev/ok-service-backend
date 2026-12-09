"""OK-162: employee allowance periods and automatic application, on real PostgreSQL."""

import threading
import time
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest

from app.database.models import (
    EmployeeAllowances,
    KeyPermissionTypeRelations,
    PermissionTypes,
    ShiftReportAllowances,
    ShiftReports,
    Users,
)
from tests import test_allowances_postgres as ok161
from tests.test_allowances_postgres import (
    auth,
    create,
    payroll,
    shift_payload,
    snapshots,
    summ,
)

# OK-161 fixtures reused as is.
add_allowance = ok161.add_allowance
other_project = ok161.other_project
work_line = ok161.work_line

D = Decimal
NSK = ZoneInfo("Asia/Novosibirsk")


def ms(day, hour=0, minute=0, month=12):
    return int(datetime(2026, month, day, hour, minute, tzinfo=NSK).timestamp() * 1000)


DEC_1, DEC_5 = ms(1), ms(5)


@pytest.fixture
def assign(client, jwt_token_admin):
    def assign(user, allowance, start=DEC_1, end=DEC_5, status=200):
        response = client.post(
            "/employee_allowances/add",
            json={"user": user, "allowance_id": allowance, "start_date": start, "end_date": end},
            headers=auth(jwt_token_admin),
        )
        assert response.status_code == status, response.json
        return (response.json["employee_allowance"] or {}).get("employee_allowance_id")

    return assign


def shift(client, token, seed_user, seed_project, work_line, date=DEC_1, **extra):
    payload = shift_payload(seed_user, seed_project, work_line, date=date, **extra)
    return create(client, token, payload)


def sources(db_session, shift_id):
    db_session.expire_all()
    return sorted(
        (row.name, row.source)
        for row in db_session.query(ShiftReportAllowances).filter_by(shift_report_id=UUID(shift_id))
    )


# Assignment management


def test_assignment_lifecycle(client, jwt_token_admin, add_allowance, assign, seed_user, seed_admin):
    headers = auth(jwt_token_admin)
    a = add_allowance("A", value=25)
    b = add_allowance("B", "fixed", 500)
    first = assign(seed_user["user_id"], a)
    assign(seed_admin["user_id"], b, ms(10), ms(10))  # single day

    view = client.get(f"/employee_allowances/{first}/view", headers=headers).json["employee_allowance"]
    assert (view["user"], view["user_name"], view["start_date"], view["end_date"], view["cancelled"]) == (
        seed_user["user_id"], "Test User", DEC_1, DEC_5, False,
    )
    assert (view["allowance"]["name"], view["allowance"]["type"], view["allowance"]["value"]) == ("A", "percentage", 25.0)

    edited = client.patch(f"/employee_allowances/{first}/edit", json={"end_date": ms(3)}, headers=headers)
    assert edited.status_code == 200, edited.json
    assert (edited.json["employee_allowance"]["end_date"], edited.json["employee_allowance"]["updated_by"]) == (ms(3), seed_admin["user_id"])

    def ids(query):
        response = client.get(f"/employee_allowances/all?{query}", headers=headers)
        assert response.status_code == 200, response.json
        return {item["employee_allowance_id"] for item in response.json["employee_allowances"]}

    assert len(ids("")) == 2
    assert ids(f"user={seed_user['user_id']}") == {first}
    assert ids(f"allowance_id={a}") == {first}
    assert ids(f"date_from={ms(4)}&date_to={ms(12)}") == {ids(f"allowance_id={b}").pop()}
    assert ids(f"date_from={ms(3)}&date_to={ms(3)}") == {first}  # inclusive overlap

    cancelled = client.patch(f"/employee_allowances/{first}/cancel", headers=headers)
    assert cancelled.status_code == 200
    body = cancelled.json["employee_allowance"]
    assert (body["cancelled"], body["cancelled_by"]) == (True, seed_admin["user_id"])
    again = client.patch(f"/employee_allowances/{first}/cancel", headers=headers).json["employee_allowance"]
    assert again["cancelled_at"] == body["cancelled_at"]  # idempotent
    assert ids("cancelled=true") == {first}
    assert first not in ids("cancelled=false")
    # Cancelled history stays readable but cannot be edited.
    assert client.patch(f"/employee_allowances/{first}/edit", json={"end_date": ms(4)}, headers=headers).status_code == 409


def test_assignment_validation(client, jwt_token_admin, db_session, add_allowance, assign, seed_user):
    headers = auth(jwt_token_admin)
    a = add_allowance("A")
    assign(seed_user["user_id"], a, DEC_5, DEC_1, status=400)
    assign(seed_user["user_id"], a, "x", DEC_1, status=400)
    assign(str(uuid4()), a, status=404)
    assign(seed_user["user_id"], str(uuid4()), status=404)
    assignment = assign(seed_user["user_id"], a)
    # The stored start makes the new end invalid: checked against the locked row.
    assert client.patch(f"/employee_allowances/{assignment}/edit", json={"end_date": ms(1) - 1}, headers=headers).status_code == 400
    assert client.patch(f"/employee_allowances/{assignment}/edit", json={}, headers=headers).status_code == 400
    assert client.patch(f"/employee_allowances/{uuid4()}/edit", json={"end_date": 1}, headers=headers).status_code == 404
    missing = client.get(f"/employee_allowances/{uuid4()}/view", headers=headers)
    assert missing.status_code == 404
    assert missing.json["employee_allowance"] is None
    bad = client.post(
        "/employee_allowances/add",
        json={"user": seed_user["user_id"], "allowance_id": a, "start_date": "x", "end_date": DEC_1},
        headers=headers,
    )
    assert bad.status_code == 400
    assert bad.json["employee_allowance"] is None
    assert "start_date" in bad.json["error"]
    bad_list = client.get("/employee_allowances/all?limit=0", headers=headers)
    assert bad_list.status_code == 400
    assert bad_list.json["employee_allowances"] is None
    assert "limit" in bad_list.json["error"]

    # Archived allowance: no new assignments; the existing one stays readable.
    client.patch(f"/allowances/{a}/edit", json={"is_active": False}, headers=headers)
    assign(seed_user["user_id"], a, status=409)
    view = client.get(f"/employee_allowances/{assignment}/view", headers=headers).json["employee_allowance"]
    assert view["allowance"]["is_active"] is False

    db_session.query(Users).filter_by(user_id=UUID(seed_user["user_id"])).update({"deleted": True})
    db_session.commit()
    assign(seed_user["user_id"], add_allowance("B"), status=409)
    assert db_session.query(EmployeeAllowances).count() == 1


def test_assignment_does_not_require_specification_availability(add_allowance, assign, seed_user):
    assign(seed_user["user_id"], add_allowance("Не привязана", available=False))


@pytest.fixture
def jwt_token_manager(test_app, db_session):
    from tests.conftest import create_session_bound_access_token

    manager = Users(
        user_id=uuid4(), login="test_manager", name="Test Manager", role="manager",
        created_by=uuid4(), deleted=False,
    )
    manager.created_by = manager.user_id
    manager.set_password("qweasdzcx")
    db_session.add(manager)
    db_session.commit()
    with test_app.app_context():
        return create_session_bound_access_token(
            {"login": "test_manager", "role": "manager", "user_id": str(manager.user_id)}
        )


@pytest.mark.parametrize("token", ["jwt_token_admin", "jwt_token_manager", "jwt_token_leader"])
def test_admin_manager_and_leader_manage_assignments(client, request, db_session, add_allowance, seed_user, token):
    headers = auth(request.getfixturevalue(token))
    a = add_allowance("A")
    body = {"user": seed_user["user_id"], "allowance_id": a, "start_date": DEC_1, "end_date": DEC_5}
    added = client.post("/employee_allowances/add", json=body, headers=headers)
    assert added.status_code == 200, added.json
    assignment = added.json["employee_allowance"]["employee_allowance_id"]
    assert client.get(f"/employee_allowances/{assignment}/view", headers=headers).status_code == 200
    listed = client.get("/employee_allowances/all", headers=headers)
    assert [item["employee_allowance_id"] for item in listed.json["employee_allowances"]] == [assignment]
    edited = client.patch(f"/employee_allowances/{assignment}/edit", json={"end_date": ms(3)}, headers=headers)
    assert (edited.status_code, edited.json["employee_allowance"]["end_date"]) == (200, ms(3))
    cancelled = client.patch(f"/employee_allowances/{assignment}/cancel", headers=headers)
    assert (cancelled.status_code, cancelled.json["employee_allowance"]["cancelled"]) == (200, True)
    # Logical cancellation: the row and its period stay as history.
    row = db_session.query(EmployeeAllowances).one()
    assert (row.cancelled, row.start_date, row.end_date) == (True, DEC_1, ms(3))
    history = client.get("/employee_allowances/all?cancelled=true", headers=headers).json["employee_allowances"]
    assert [item["employee_allowance_id"] for item in history] == [assignment]


def test_user_gets_403_on_every_assignment_operation(client, jwt_token_user, db_session, add_allowance, assign, seed_user):
    assignment = assign(seed_user["user_id"], add_allowance("A"))
    headers = auth(jwt_token_user)
    body = {"user": seed_user["user_id"], "allowance_id": str(uuid4()), "start_date": DEC_1, "end_date": DEC_5}
    assert client.post("/employee_allowances/add", json=body, headers=headers).status_code == 403
    assert client.get(f"/employee_allowances/{assignment}/view", headers=headers).status_code == 403
    assert client.get("/employee_allowances/all", headers=headers).status_code == 403
    assert client.patch(f"/employee_allowances/{assignment}/edit", json={"end_date": DEC_1}, headers=headers).status_code == 403
    assert client.patch(f"/employee_allowances/{assignment}/cancel", headers=headers).status_code == 403
    db_session.expire_all()
    row = db_session.query(EmployeeAllowances).one()
    assert (row.end_date, row.cancelled) == (DEC_5, False)


def test_catalog_and_availability_stay_admin_only_for_manager(client, jwt_token_manager, add_allowance, seed_project):
    headers = auth(jwt_token_manager)
    a = add_allowance("A", available=False)
    assert client.post("/allowances/add", json={"name": "N", "type": "fixed", "value": 1}, headers=headers).status_code == 403
    assert client.patch(f"/allowances/{a}/edit", json={"value": 1}, headers=headers).status_code == 403
    assert client.patch(f"/allowances/project/{seed_project['project_id']}/edit", json={"allowance_ids": [a]}, headers=headers).status_code == 403


def test_inactive_employee_is_eligible_deleted_is_not(db_session, add_allowance, assign, seed_user, seed_leader):
    a = add_allowance("A")
    db_session.query(Users).filter_by(user_id=UUID(seed_user["user_id"])).update({"is_active": False})
    db_session.query(Users).filter_by(user_id=UUID(seed_leader["user_id"])).update({"deleted": True})
    db_session.commit()
    assign(seed_user["user_id"], a)
    assign(seed_leader["user_id"], a, status=409)


def test_api_key_needs_its_own_permission(client, jwt_token_admin, db_session):
    from app.utils.api_key_permissions import API_KEY_PERMISSIONS

    codes = dict(API_KEY_PERMISSIONS)
    response = client.post(
        "/api-key/generate", headers=auth(jwt_token_admin),
        json={"name": f"ok162-{uuid4().hex[:8]}", "expires_at": 1_893_456_000_000},
    )
    key_id, raw_key = response.json["api_key_id"], response.json["token"]
    permission = db_session.query(PermissionTypes).filter_by(code="employee-allowances-list").one_or_none()
    if permission is None:
        permission = PermissionTypes(code="employee-allowances-list", description=codes["employee-allowances-list"])
        db_session.add(permission)
        db_session.commit()
    assert client.get("/employee_allowances/all", headers={"API-Key": raw_key}).status_code == 403
    db_session.add(KeyPermissionTypeRelations(api_key_id=UUID(key_id), permission_type_id=permission.permission_type_id))
    db_session.commit()
    assert client.get("/employee_allowances/all", headers={"API-Key": raw_key}).status_code == 200
    assert {
        "employee-allowances-create", "employee-allowances-view", "employee-allowances-edit",
        "employee-allowances-cancel", "employee-allowances-list",
    } <= set(codes)


# Automatic selection


@pytest.mark.parametrize(
    ("date", "applied"),
    [(ms(30, month=11), False), (DEC_1, True), (DEC_5, True), (ms(6), False)],
    ids=["nov30", "dec1", "dec5", "dec6"],
)
def test_inclusive_period_boundaries(client, jwt_token_admin, db_session, add_allowance, assign, seed_user, seed_project, work_line, date, applied):
    assign(seed_user["user_id"], add_allowance("A", value=25))
    response = shift(client, jwt_token_admin, seed_user, seed_project, work_line, date=date)
    assert response.status_code == 200, response.json
    shift_id = response.json["shift_report_id"]
    assert summ(db_session, shift_id) == [D("1000.00")]  # base never carries allowances
    assert payroll(db_session, shift_id) == (D("1250.00") if applied else D("1000.00"))
    assert sources(db_session, shift_id) == ([("A", "automatic")] if applied else [])


@pytest.mark.parametrize(
    ("date", "applied"),
    # 23:30 Dec 5 Novosibirsk is 16:30 UTC; 00:30 Dec 6 is 17:30 UTC of Dec 5.
    [(ms(5, 23, 30), True), (ms(6, 0, 30), False), (ms(1, 0, 0) - 1, False)],
    ids=["dec5-late", "dec6-early-same-utc-day", "nov30-last-ms"],
)
def test_business_day_is_novosibirsk_not_utc(client, jwt_token_admin, db_session, add_allowance, assign, seed_user, seed_project, work_line, date, applied):
    assign(seed_user["user_id"], add_allowance("A", value=25))
    shift_id = shift(client, jwt_token_admin, seed_user, seed_project, work_line, date=date).json["shift_report_id"]
    assert bool(sources(db_session, shift_id)) is applied


def test_bulk_resolves_each_employee_independently(client, jwt_token_admin, db_session, add_allowance, assign, seed_user, seed_leader, seed_admin, seed_project, work_line):
    a = add_allowance("A", value=25)
    b = add_allowance("B", value=10)
    f = add_allowance("F", "fixed", 500)
    assign(seed_user["user_id"], a)
    assign(seed_leader["user_id"], b)
    assign(seed_leader["user_id"], f)
    payload = shift_payload(seed_user, seed_project, work_line, date=ms(2))
    del payload["user"]
    payload["user_ids"] = [seed_user["user_id"], seed_leader["user_id"], seed_admin["user_id"]]
    response = create(client, jwt_token_admin, payload, url="/shift_reports/add-bulk")
    assert response.status_code == 200, response.json
    by_user = {
        str(row.user): str(row.shift_report_id)
        for row in db_session.query(ShiftReports).all()
    }
    assert sources(db_session, by_user[seed_user["user_id"]]) == [("A", "automatic")]
    assert sources(db_session, by_user[seed_leader["user_id"]]) == [("B", "automatic"), ("F", "automatic")]
    assert sources(db_session, by_user[seed_admin["user_id"]]) == []
    # Leader: base 1000 + 10% + fixed 500, independent of the other employees.
    assert summ(db_session, by_user[seed_leader["user_id"]]) == [D("1000.00")]
    assert payroll(db_session, by_user[seed_leader["user_id"]]) == D("1600.00")
    assert payroll(db_session, by_user[seed_user["user_id"]]) == D("1250.00")
    assert payroll(db_session, by_user[seed_admin["user_id"]]) == D("1000.00")


def test_overlapping_periods_apply_each_allowance_once(client, jwt_token_admin, db_session, add_allowance, assign, seed_user, seed_project, work_line):
    a = add_allowance("A", value=25)
    f = add_allowance("F", "fixed", 500)
    assign(seed_user["user_id"], a, ms(1), ms(5))
    assign(seed_user["user_id"], a, ms(3), ms(9))
    assign(seed_user["user_id"], f, ms(4), ms(4))
    shift_id = shift(client, jwt_token_admin, seed_user, seed_project, work_line, date=ms(4)).json["shift_report_id"]
    assert snapshots(db_session, shift_id) == [("A", "percentage", D("25"), D("250.00")), ("F", "fixed", D("500"), D("500.00"))]
    view = client.get(f"/shift_reports/{shift_id}/view", headers=auth(jwt_token_admin)).json["shift_report"]
    assert sorted((item["name"], item["source"]) for item in view["allowances"]) == [("A", "automatic"), ("F", "automatic")]
    assert (summ(db_session, shift_id), payroll(db_session, shift_id)) == ([D("1000.00")], D("1750.00"))


def test_manual_and_automatic_same_allowance_is_one_manual_snapshot(client, jwt_token_admin, db_session, add_allowance, assign, seed_user, seed_project, work_line):
    a = add_allowance("A", value=25)
    b = add_allowance("B", value=20)
    assign(seed_user["user_id"], a)
    shift_id = shift(client, jwt_token_admin, seed_user, seed_project, work_line, allowances=[a, b]).json["shift_report_id"]
    assert sources(db_session, shift_id) == [("A", "manual"), ("B", "manual")]
    assert (summ(db_session, shift_id), payroll(db_session, shift_id)) == ([D("1000.00")], D("1450.00"))
    # An empty manual selection does not disable automatic ones.
    other = shift(client, jwt_token_admin, seed_user, seed_project, work_line, date=ms(2), allowances=[]).json["shift_report_id"]
    assert sources(db_session, other) == [("A", "automatic")]


@pytest.mark.parametrize("reason", ["archived", "not_linked", "cancelled"])
def test_inapplicable_assignment_is_skipped_and_shift_is_created(client, jwt_token_admin, db_session, add_allowance, assign, seed_user, seed_project, work_line, reason):
    a = add_allowance("A", available=reason != "not_linked")
    assignment = assign(seed_user["user_id"], a)
    if reason == "archived":
        client.patch(f"/allowances/{a}/edit", json={"is_active": False}, headers=auth(jwt_token_admin))
    if reason == "cancelled":
        client.patch(f"/employee_allowances/{assignment}/cancel", headers=auth(jwt_token_admin))
    response = shift(client, jwt_token_admin, seed_user, seed_project, work_line, night_shift=True)
    assert response.status_code == 200, response.json  # no legacy conflict either
    assert snapshots(db_session, response.json["shift_report_id"]) == []


def test_explicit_unavailable_selection_keeps_the_422(client, jwt_token_admin, db_session, add_allowance, assign, seed_user, seed_project, work_line):
    assign(seed_user["user_id"], add_allowance("A"))
    other = add_allowance("Чужая", available=False)
    response = shift(client, jwt_token_admin, seed_user, seed_project, work_line, allowances=[other])
    assert response.status_code == 422
    assert response.json["allowance_ids"] == [other]
    assert db_session.query(ShiftReports).count() == 0


def test_user_role_gets_no_manual_selection_from_automatic_application(client, jwt_token_leader, jwt_token_user, add_allowance, assign, seed_user, seed_project, work_line, seed_shift_report):
    a = add_allowance("A")
    assign(seed_user["user_id"], a)
    assert shift(client, jwt_token_leader, seed_user, seed_project, work_line).status_code == 200
    response = client.patch(f"/shift_reports/{seed_shift_report['shift_report_id']}/edit", json={"allowances": [a]}, headers=auth(jwt_token_user))
    assert response.status_code == 403


# Legacy flags


def test_legacy_flags_with_automatic_allowance_is_a_409(client, jwt_token_admin, db_session, add_allowance, assign, seed_user, seed_leader, seed_project, work_line):
    a = add_allowance("A")
    assign(seed_leader["user_id"], a)
    response = shift(client, jwt_token_admin, seed_user, seed_project, work_line, date=ms(2), extreme_conditions=True)
    assert response.status_code == 200  # this employee has no assignment
    response = shift(client, jwt_token_admin, seed_leader, seed_project, work_line, night_shift=True)
    assert response.status_code == 409
    assert a in response.json["msg"]

    # Bulk: one employee's conflict rolls back every shift of the batch.
    db_session.query(ShiftReports).delete()
    db_session.commit()
    payload = shift_payload(seed_user, seed_project, work_line, date=ms(3), night_shift=True)
    del payload["user"]
    payload["user_ids"] = [seed_user["user_id"], seed_leader["user_id"]]
    assert create(client, jwt_token_admin, payload, url="/shift_reports/add-bulk").status_code == 409
    assert db_session.query(ShiftReports).count() == 0
    assert db_session.query(ShiftReportAllowances).count() == 0


# Excluding automatic allowances at creation


def test_excluded_automatic_allowance_is_not_applied(client, jwt_token_admin, db_session, add_allowance, assign, seed_user, seed_project, work_line):
    a = add_allowance("A", value=25)
    f = add_allowance("F", "fixed", 500)
    assign(seed_user["user_id"], a)
    assign(seed_user["user_id"], f)
    unknown = str(uuid4())  # not applicable anyway: ignored
    response = shift(client, jwt_token_admin, seed_user, seed_project, work_line, excluded_allowances=[a, unknown])
    assert response.status_code == 200, response.json
    shift_id = response.json["shift_report_id"]
    assert sources(db_session, shift_id) == [("F", "automatic")]
    assert payroll(db_session, shift_id) == D("1500.00")
    # Default stays automatic.
    other = shift(client, jwt_token_admin, seed_user, seed_project, work_line, date=ms(2), excluded_allowances=[]).json["shift_report_id"]
    assert sources(db_session, other) == [("A", "automatic"), ("F", "automatic")]


def test_excluding_the_automatic_allowance_avoids_the_legacy_409(client, jwt_token_admin, db_session, add_allowance, assign, seed_user, seed_project, work_line):
    a = add_allowance("A")
    assign(seed_user["user_id"], a)
    response = shift(client, jwt_token_admin, seed_user, seed_project, work_line, night_shift=True, excluded_allowances=[a])
    assert response.status_code == 200, response.json
    assert sources(db_session, response.json["shift_report_id"]) == []
    assert summ(db_session, response.json["shift_report_id"]) == [D("1250.00")]


def test_selected_and_excluded_overlap_is_a_400(client, jwt_token_admin, db_session, add_allowance, seed_user, seed_project, work_line):
    a = add_allowance("A")
    response = shift(client, jwt_token_admin, seed_user, seed_project, work_line, allowances=[a], excluded_allowances=[a])
    assert response.status_code == 400, response.json
    assert db_session.query(ShiftReports).count() == 0


def test_bulk_excludes_for_every_employee_and_replay_keeps_it(client, jwt_token_admin, db_session, add_allowance, assign, seed_user, seed_leader, seed_project, work_line):
    a = add_allowance("A", value=25)
    b = add_allowance("B", value=10)
    assign(seed_user["user_id"], a)
    assign(seed_leader["user_id"], a)
    assign(seed_leader["user_id"], b)
    payload = shift_payload(seed_user, seed_project, work_line, date=DEC_1, excluded_allowances=[a])
    del payload["user"]
    payload["user_ids"] = [seed_user["user_id"], seed_leader["user_id"]]
    first = create(client, jwt_token_admin, payload, key="excl-bulk", url="/shift_reports/add-bulk")
    assert first.status_code == 200, first.json
    by_user = {str(row.user): str(row.shift_report_id) for row in db_session.query(ShiftReports).all()}
    assert sources(db_session, by_user[seed_user["user_id"]]) == []
    assert sources(db_session, by_user[seed_leader["user_id"]]) == [("B", "automatic")]
    replay = create(client, jwt_token_admin, payload, key="excl-bulk", url="/shift_reports/add-bulk")
    assert replay.json["shift_report_ids"] == first.json["shift_report_ids"]
    changed = create(client, jwt_token_admin, {**payload, "excluded_allowances": []}, key="excl-bulk", url="/shift_reports/add-bulk")
    assert changed.status_code != 200  # same key, different request
    assert db_session.query(ShiftReports).count() == 2


# History


def test_history_survives_period_changes_and_new_rates(client, jwt_token_admin, db_session, add_allowance, assign, seed_user, seed_project, work_line):
    headers = auth(jwt_token_admin)
    a = add_allowance("A", value=25)
    assignment = assign(seed_user["user_id"], a)
    old = shift(client, jwt_token_admin, seed_user, seed_project, work_line, date=ms(4)).json["shift_report_id"]

    assert client.patch(f"/employee_allowances/{assignment}/edit", json={"end_date": ms(2)}, headers=headers).status_code == 200
    client.patch(f"/allowances/{a}/edit", json={"value": 30}, headers=headers)
    assert snapshots(db_session, old) == [("A", "percentage", D("25"), D("250.00"))]
    assert payroll(db_session, old) == D("1250.00")

    inside = shift(client, jwt_token_admin, seed_user, seed_project, work_line, date=ms(2)).json["shift_report_id"]
    cut_off = shift(client, jwt_token_admin, seed_user, seed_project, work_line, date=ms(5)).json["shift_report_id"]
    assert (payroll(db_session, inside), payroll(db_session, cut_off)) == (D("1300.00"), D("1000.00"))

    client.patch(f"/employee_allowances/{assignment}/cancel", headers=headers)
    assert payroll(db_session, old) == D("1250.00")
    assert sources(db_session, old) == [("A", "automatic")]
    # Editing an old shift's date or employee never re-runs automatic selection.
    assert client.patch(f"/shift_reports/{cut_off}/edit", json={"date": ms(1)}, headers=headers).status_code == 200
    assert snapshots(db_session, cut_off) == []


def test_manual_removal_is_not_restored_by_later_edits(client, jwt_token_admin, db_session, add_allowance, assign, seed_user, seed_project, work_line):
    headers = auth(jwt_token_admin)
    assign(seed_user["user_id"], add_allowance("A", value=25))
    shift_id = shift(client, jwt_token_admin, seed_user, seed_project, work_line, date=ms(3)).json["shift_report_id"]
    assert client.patch(f"/shift_reports/{shift_id}/edit", json={"allowances": []}, headers=headers).status_code == 200
    assert summ(db_session, shift_id) == [D("1000.00")]
    for change in ({"comment": "x"}, {"date": ms(4)}, {"signed": True}):
        assert client.patch(f"/shift_reports/{shift_id}/edit", json=change, headers=headers).status_code == 200
    assert snapshots(db_session, shift_id) == []
    assert summ(db_session, shift_id) == [D("1000.00")]


def test_specification_move_keeps_ok161_rules_for_automatic_snapshots(client, jwt_token_admin, db_session, add_allowance, assign, seed_user, seed_project, work_line, other_project):
    a = add_allowance("A", value=25)
    assign(seed_user["user_id"], a)
    shift_id = shift(client, jwt_token_admin, seed_user, seed_project, work_line).json["shift_report_id"]
    headers = auth(jwt_token_admin)
    response = client.patch(f"/shift_reports/{shift_id}/edit", json={"project": other_project}, headers=headers)
    assert response.status_code == 422
    assert response.json["allowance_ids"] == [a]

    add_allowance.link(other_project, [a])
    client.patch(f"/allowances/{a}/edit", json={"value": 40}, headers=headers)
    assert client.patch(f"/shift_reports/{shift_id}/edit", json={"project": other_project}, headers=headers).status_code == 200
    assert snapshots(db_session, shift_id) == [("A", "percentage", D("25"), D("250.00"))]
    assert sources(db_session, shift_id) == [("A", "automatic")]


def test_statistics_and_templates_see_automatic_fixed_allowance(client, jwt_token_admin, add_allowance, assign, seed_user, seed_project, work_line):
    from app.adapters.template_generation.data_repository import (
        SQLAlchemyDocumentDataRepository,
    )
    from app.database.managers.allowances_manager import AllowancesManager
    from app.use_cases.template_generation.build_data import printable_shift
    from app.use_cases.template_generation.dto import GenerationParameters

    assign(seed_user["user_id"], add_allowance("Вахта", "fixed", 500))
    shift_id = shift(client, jwt_token_admin, seed_user, seed_project, work_line).json["shift_report_id"]
    assert client.patch(f"/shift_reports/{shift_id}/sign", headers=auth(jwt_token_admin)).status_code == 200
    project_id = UUID(seed_project["project_id"])
    assert AllowancesManager().payroll_sums([project_id]) == {
        project_id: {"base": D("1000.00"), "percentage": D(0), "fixed": D("500.00")}
    }
    rows = SQLAlchemyDocumentDataRepository().shifts(GenerationParameters(shift_report_id=UUID(shift_id)), None, None)
    printed = printable_shift(rows[0])
    assert (printed["shift_report_allowances_fixed_sum"], printed["shift_report_payroll_sum"]) == (D("500.00"), D("1500.00"))


# Idempotency


def test_single_replay_ignores_later_assignment_and_catalog_changes(client, jwt_token_admin, db_session, add_allowance, assign, seed_user, seed_project, work_line):
    headers = auth(jwt_token_admin)
    a = add_allowance("A", value=25)
    assignment = assign(seed_user["user_id"], a)
    payload = shift_payload(seed_user, seed_project, work_line, date=DEC_1)
    first = create(client, jwt_token_admin, payload, key="ok-162-single")
    assert first.status_code == 200

    client.patch(f"/employee_allowances/{assignment}/cancel", headers=headers)
    assign(seed_user["user_id"], add_allowance("B", value=50))
    client.patch(f"/allowances/{a}/edit", json={"value": 90, "is_active": False}, headers=headers)
    add_allowance.link(seed_project["project_id"], [])

    replay = create(client, jwt_token_admin, payload, key="ok-162-single")
    assert (replay.status_code, replay.json["shift_report_id"]) == (200, first.json["shift_report_id"])
    assert db_session.query(ShiftReports).count() == 1
    assert sources(db_session, first.json["shift_report_id"]) == [("A", "automatic")]
    assert payroll(db_session, first.json["shift_report_id"]) == D("1250.00")


def test_bulk_replay_ignores_new_assignments(client, jwt_token_admin, db_session, add_allowance, assign, seed_user, seed_leader, seed_project, work_line):
    payload = shift_payload(seed_user, seed_project, work_line, date=DEC_1)
    del payload["user"]
    payload["user_ids"] = [seed_user["user_id"], seed_leader["user_id"]]
    first = create(client, jwt_token_admin, payload, key="ok-162-bulk", url="/shift_reports/add-bulk")
    assert first.status_code == 200
    assign(seed_user["user_id"], add_allowance("A"))
    replay = create(client, jwt_token_admin, payload, key="ok-162-bulk", url="/shift_reports/add-bulk")
    assert replay.json["shift_report_ids"] == first.json["shift_report_ids"]
    assert db_session.query(ShiftReportAllowances).count() == 0


# Shift responses and removal (PATCH /shift_reports/{id}/edit)


SNAPSHOT_KEYS = {"shift_report_allowance_id", "allowance_id", "name", "type", "value", "amount", "source"}


@pytest.fixture
def mixed_shift(client, jwt_token_admin, add_allowance, assign, seed_user, seed_project, work_line):
    """A 25% and F fixed 500 automatic, C 10% manual: line 1350, fixed 500."""
    ids = {
        "a": add_allowance("A", value=25),
        "f": add_allowance("F", "fixed", 500),
        "c": add_allowance("C", value=10),
    }
    assign(seed_user["user_id"], ids["a"])
    assign(seed_user["user_id"], ids["f"])
    response = shift(client, jwt_token_admin, seed_user, seed_project, work_line, allowances=[ids["c"]])
    assert response.status_code == 200, response.json
    return {**ids, "shift": response.json["shift_report_id"]}


def responses(client, token, shift_id):
    """Allowances of the shift as view and list return them, with the fixed sum from the list."""
    headers = auth(token)
    view = client.get(f"/shift_reports/{shift_id}/view", headers=headers).json["shift_report"]
    (listed,) = [
        item for item in client.get("/shift_reports/all", headers=headers).json["shift_reports"]
        if item["shift_report_id"] == shift_id
    ]
    return view, listed


def applied(payload):
    return sorted(
        (item["name"], item["type"], item["value"], item["amount"], item["source"])
        for item in payload["allowances"]
    )


def test_view_and_list_return_snapshots_with_provenance(client, jwt_token_admin, mixed_shift):
    m = mixed_shift
    view, listed = responses(client, jwt_token_admin, m["shift"])
    expected = [
        ("A", "percentage", 25.0, 250.0, "automatic"),
        ("C", "percentage", 10.0, 100.0, "manual"),
        ("F", "fixed", 500.0, 500.0, "automatic"),
    ]
    for payload in (view, listed):
        assert all(set(item) == SNAPSHOT_KEYS for item in payload["allowances"])
        assert applied(payload) == expected
        assert {item["allowance_id"] for item in payload["allowances"]} == {m["a"], m["f"], m["c"]}
    assert listed["shift_report_allowances_fixed_sum"] == 500.0  # list counts unsigned
    assert listed["shift_report_payroll_sum"] == 1850.0  # 1000 + 250 + 100 + 500
    assert view["shift_report_allowances_fixed_sum"] == 0  # view: signed only (OK-161)
    assert view["shift_report_payroll_sum"] == 0

    headers = auth(jwt_token_admin)
    client.patch(f"/allowances/{m['a']}/edit", json={"name": "A2", "value": 40, "is_active": False}, headers=headers)
    client.patch(f"/allowances/{m['f']}/edit", json={"value": 900}, headers=headers)
    assert client.patch(f"/shift_reports/{m['shift']}/sign", headers=headers).status_code == 200
    view, listed = responses(client, jwt_token_admin, m["shift"])
    assert applied(view) == applied(listed) == expected
    assert view["shift_report_allowances_fixed_sum"] == 500.0
    assert (view["shift_report_allowances_sum"], view["shift_report_payroll_sum"]) == (850.0, 1850.0)


def test_allowances_edit_semantics(client, jwt_token_admin, db_session, add_allowance, mixed_shift):
    m = mixed_shift
    headers = auth(jwt_token_admin)

    def edit(body):
        return client.patch(f"/shift_reports/{m['shift']}/edit", json=body, headers=headers)

    def state():
        _, listed = responses(client, jwt_token_admin, m["shift"])
        return applied(listed), summ(db_session, m["shift"]), listed["shift_report_payroll_sum"]

    full = state()
    assert full[1:] == ([D("1000.00")], 1850.0)

    # Omitted field: every snapshot is kept.
    assert edit({"comment": "x"}).status_code == 200
    assert state() == full

    # Partial removal of automatic F; A keeps its saved 25% and source.
    client.patch(f"/allowances/{m['a']}/edit", json={"value": 40}, headers=headers)
    assert edit({"allowances": [m["a"], m["c"]]}).status_code == 200
    partial = state()
    assert partial == (
        [("A", "percentage", 25.0, 250.0, "automatic"), ("C", "percentage", 10.0, 100.0, "manual")],
        [D("1000.00")], 1350.0,
    )

    # A failing replacement changes nothing.
    response = edit({"allowances": [m["a"], str(uuid4())]})
    assert response.status_code == 422
    assert state() == partial

    # Ordinary edits never bring F back.
    for change in ({"comment": "y"}, {"date": ms(2)}, {"signed": True}):
        assert edit(change).status_code == 200
    assert state() == partial

    # Re-adding F is a new manual application at the current catalog value.
    client.patch(f"/allowances/{m['f']}/edit", json={"value": 700}, headers=headers)
    assert edit({"allowances": [m["a"], m["c"], m["f"]]}).status_code == 200
    assert ("F", "fixed", 700.0, 700.0, "manual") in state()[0]

    # Empty list removes everything and reprices the line.
    assert edit({"allowances": []}).status_code == 200
    assert state() == ([], [D("1000.00")], 1000.0)
    assert edit({"comment": "after"}).status_code == 200
    assert state() == ([], [D("1000.00")], 1000.0)


# Concurrency


def _new_session():
    from app.database.db_globals import Session

    return Session.session_factory()


def _shift_data(seed_user, seed_project, work_line, date=DEC_1):
    return {"user": seed_user["user_id"], "date": date, "project": seed_project["project_id"], "details": [work_line]}


def test_assignment_cancel_and_create_wait_for_in_flight_shift_creation(add_allowance, assign, seed_user, seed_admin, seed_project, work_line, db_session):
    from app.database.managers.allowances_manager import AllowancesManager
    from app.database.managers.shift_reports_managers import ShiftReportsManager

    a = add_allowance("A", value=25)
    assignment = UUID(assign(seed_user["user_id"], a))
    b = UUID(add_allowance("B"))
    session = _new_session()
    try:
        created = ShiftReportsManager(session=session).add_shift_report_with_details(
            _shift_data(seed_user, seed_project, work_line), seed_admin["user_id"]
        )
        done = []

        def cancel():
            AllowancesManager().cancel_employee_allowance(assignment, UUID(seed_admin["user_id"]))
            done.append("cancel")

        def add():
            AllowancesManager().add_employee_allowance(
                user_id=UUID(seed_user["user_id"]), allowance_id=b,
                created_by=UUID(seed_admin["user_id"]), start_date=DEC_1, end_date=DEC_5,
            )
            done.append("add")

        threads = [threading.Thread(target=cancel), threading.Thread(target=add)]
        for thread in threads:
            thread.start()
        time.sleep(0.5)
        assert done == [], "assignment writes must wait for the shift transaction"
        session.commit()
        for thread in threads:
            thread.join(10)
        assert sorted(done) == ["add", "cancel"]
    finally:
        session.close()
    # The committed shift reflects the state before both writes.
    assert sources(db_session, created["shift_report_id"]) == [("A", "automatic")]


def test_shift_creation_waits_for_in_flight_assignment_and_sees_it(add_allowance, seed_user, seed_admin, seed_project, work_line, db_session):
    from app.database.managers.allowances_manager import AllowancesManager
    from app.database.managers.shift_reports_managers import ShiftReportsManager

    a = UUID(add_allowance("A", value=25))
    session = _new_session()
    result = {}
    try:
        AllowancesManager(session=session).add_employee_allowance(
            user_id=UUID(seed_user["user_id"]), allowance_id=a,
            created_by=UUID(seed_admin["user_id"]), start_date=DEC_1, end_date=DEC_5,
        )

        def create_shift():
            result.update(ShiftReportsManager().add_shift_report_with_details(
                _shift_data(seed_user, seed_project, work_line), seed_admin["user_id"]
            ))

        thread = threading.Thread(target=create_shift)
        thread.start()
        time.sleep(0.5)
        assert result == {}, "shift creation must wait for the assignment transaction"
        session.commit()
        thread.join(10)
    finally:
        session.close()
    assert sources(db_session, result["shift_report_id"]) == [("A", "automatic")]


def test_swagger_documents_employee_allowances(test_app):
    spec = test_app.test_client().get("/swagger.json").json
    for path in (
        "/employee_allowances/add", "/employee_allowances/all",
        "/employee_allowances/{employee_allowance_id}/view",
        "/employee_allowances/{employee_allowance_id}/edit",
        "/employee_allowances/{employee_allowance_id}/cancel",
    ):
        assert path in spec["paths"], path
    assert "source" in spec["definitions"]["ShiftReportAllowance"]["properties"]
    assert "allowance" in spec["definitions"]["EmployeeAllowance"]["properties"]
