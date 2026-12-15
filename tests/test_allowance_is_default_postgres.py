"""OK-182: default allowances, available on every specification, on real PostgreSQL."""

import threading
import time
from decimal import Decimal
from uuid import UUID

import pytest

from app.database.managers.allowances_manager import AllowancesManager
from app.database.models import ProjectAllowances, ShiftReportAllowances, ShiftReports
from app.domain.allowances import AllowanceUnavailableError
from tests import test_allowances_postgres as ok161
from tests import test_employee_allowances_postgres as ok162
from tests.test_allowances_postgres import (
    _shift_in,
    auth,
    create,
    move,
    shift_payload,
    shift_state,
    snapshots,
)

add_allowance = ok161.add_allowance
other_project = ok161.other_project
work_line = ok161.work_line
assign = ok162.assign
sources = ok162.sources
DEC_1 = ok162.DEC_1

D = Decimal


@pytest.fixture
def flag(client, jwt_token_admin):
    def flag(allowance_id, **values):
        response = client.patch(f"/allowances/{allowance_id}/edit", json=values, headers=auth(jwt_token_admin))
        assert response.status_code == 200, response.json

    return flag


@pytest.fixture
def default(add_allowance, flag):
    """Default allowance with no project link."""

    def default(name, type_="percentage", value=25):
        allowance_id = add_allowance(name, type_, value, available=False)
        flag(allowance_id, is_default=True)
        return allowance_id

    return default


def listed(client, token, query):
    response = client.get(f"/allowances/all?{query}", headers=auth(token))
    assert response.status_code == 200, response.json
    return [item["allowance_id"] for item in response.json["allowances"]]


def view(client, token, allowance_id):
    return client.get(f"/allowances/{allowance_id}/view", headers=auth(token)).json["allowance"]


# Contract


def test_flag_is_false_by_default_set_on_create_and_kept_when_omitted(client, jwt_token_admin, add_allowance, flag):
    headers = auth(jwt_token_admin)
    plain = add_allowance("Plain", available=False)
    assert view(client, jwt_token_admin, plain)["is_default"] is False
    created = client.post("/allowances/add", json={"name": "D", "type": "fixed", "value": 1, "is_default": True}, headers=headers)
    assert created.status_code == 200, created.json
    default_id = created.json["allowance_id"]
    assert view(client, jwt_token_admin, default_id)["is_default"] is True

    flag(default_id, value=2)  # omitted: kept
    assert view(client, jwt_token_admin, default_id)["is_default"] is True
    flag(default_id, is_default=False)
    assert view(client, jwt_token_admin, default_id)["is_default"] is False
    flag(plain, is_default=True)
    assert {item["allowance_id"]: item["is_default"] for item in client.get("/allowances/all", headers=headers).json["allowances"]} == {
        plain: True, default_id: False,
    }
    assert client.post("/allowances/add", json={"name": "X", "type": "fixed", "value": 1, "is_default": "maybe"}, headers=headers).status_code == 400
    assert client.patch(f"/allowances/{plain}/edit", json={"is_default": "maybe"}, headers=headers).status_code == 400


@pytest.mark.parametrize("token, status", [("jwt_token_leader", 200), ("jwt_token_manager", 200), ("jwt_token_user", 403)])
def test_catalog_roles_set_the_flag(client, request, add_allowance, token, status):
    allowance_id = add_allowance("A", available=False)
    response = client.patch(f"/allowances/{allowance_id}/edit", json={"is_default": True}, headers=auth(request.getfixturevalue(token)))
    assert response.status_code == status


def test_swagger_documents_the_flag(test_app):
    definitions = test_app.test_client().get("/swagger.json").json["definitions"]
    for model in ("AllowanceCreate", "AllowanceEdit", "Allowance"):
        assert "is_default" in definitions[model]["properties"], model


# Availability: list and manual validation agree


@pytest.mark.parametrize(
    "kind, available",
    [
        ("default_unlinked", True),
        ("default_linked", True),
        ("plain_linked", True),
        ("plain_unlinked", False),
        ("default_inactive", False),
        ("inactive_linked", False),
    ],
)
def test_project_list_and_manual_selection_agree(client, jwt_token_admin, db_session, add_allowance, flag, seed_user, seed_project, work_line, kind, available):
    allowance_id = add_allowance("X", available=kind.endswith("_linked"))
    if kind.startswith("default"):
        flag(allowance_id, is_default=True)
    if "inactive" in kind:
        flag(allowance_id, is_active=False)

    # No is_active filter: the availability selector alone must hide archived rows.
    offered = listed(client, jwt_token_admin, f"available_for_project_id={seed_project['project_id']}")
    assert offered == ([allowance_id] if available else [])  # a linked default is listed once
    response = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, allowances=[allowance_id]))
    if available:
        assert response.status_code == 200, response.json
        assert snapshots(db_session, response.json["shift_report_id"]) == [("X", "percentage", D("25"), D("250.00"))]
    else:
        assert response.status_code == 422, response.json
        assert response.json["allowance_ids"] == [allowance_id]
        assert db_session.query(ShiftReports).count() == 0


def test_flag_does_not_touch_project_links(client, jwt_token_admin, db_session, add_allowance, flag, seed_project):
    allowance_id = add_allowance("A")
    flag(allowance_id, is_default=True)
    flag(allowance_id, is_default=False)
    db_session.expire_all()
    assert db_session.query(ProjectAllowances).filter_by(allowance_id=UUID(allowance_id)).count() == 1
    assert listed(client, jwt_token_admin, f"project_id={seed_project['project_id']}") == [allowance_id]


def test_project_filter_lists_only_links_so_saving_the_editor_keeps_defaults_unlinked(client, jwt_token_admin, db_session, add_allowance, flag, seed_project):
    project_id = seed_project["project_id"]
    linked = add_allowance("Linked")
    default = add_allowance("Default", available=False)
    flag(default, is_default=True)

    configured = listed(client, jwt_token_admin, f"project_id={project_id}")
    assert configured == [linked]
    assert sorted(listed(client, jwt_token_admin, f"available_for_project_id={project_id}")) == sorted([linked, default])

    # The admin link editor saves back exactly what the project filter returned.
    response = client.patch(
        f"/allowances/project/{project_id}/edit",
        json={"allowance_ids": configured},
        headers={"Authorization": f"Bearer {jwt_token_admin}"},
    )
    assert response.status_code == 200, response.json
    db_session.expire_all()
    assert db_session.query(ProjectAllowances).filter_by(allowance_id=UUID(default)).count() == 0


# Automatic application


def test_automatic_default_without_link_applies_in_single_and_bulk(client, jwt_token_admin, db_session, default, assign, seed_user, seed_leader, seed_project, work_line):
    a = default("Север")
    assign(seed_user["user_id"], a)
    assign(seed_leader["user_id"], a)
    single = ok162.shift(client, jwt_token_admin, seed_user, seed_project, work_line)
    assert single.status_code == 200, single.json
    assert sources(db_session, single.json["shift_report_id"]) == [("Север", "automatic")]

    payload = shift_payload(seed_user, seed_project, work_line, date=DEC_1 + 86_400_000)
    payload["user_ids"] = [seed_user["user_id"], seed_leader["user_id"]]
    del payload["user"]
    bulk = create(client, jwt_token_admin, payload, url="/shift_reports/add-bulk")
    assert bulk.status_code == 200, bulk.json
    for shift_id in bulk.json["shift_report_ids"]:
        assert sources(db_session, shift_id) == [("Север", "automatic")]


def test_default_alone_is_never_applied_automatically(client, jwt_token_admin, db_session, default, seed_user, seed_project, work_line):
    default("Всем")
    response = ok162.shift(client, jwt_token_admin, seed_user, seed_project, work_line)
    assert response.status_code == 200, response.json
    assert db_session.query(ShiftReportAllowances).count() == 0


def test_linked_default_selected_manually_and_automatically_is_one_snapshot(client, jwt_token_admin, db_session, add_allowance, flag, assign, seed_user, seed_project, work_line):
    a = add_allowance("A")
    flag(a, is_default=True)
    assign(seed_user["user_id"], a)
    response = ok162.shift(client, jwt_token_admin, seed_user, seed_project, work_line, allowances=[a])
    assert response.status_code == 200, response.json
    assert sources(db_session, response.json["shift_report_id"]) == [("A", "manual")]


def test_inactive_or_excluded_default_is_skipped(client, jwt_token_admin, db_session, default, flag, assign, seed_user, seed_project, work_line):
    archived, excluded, kept = default("Архив"), default("Искл"), default("Оставить")
    for allowance_id in (archived, excluded, kept):
        assign(seed_user["user_id"], allowance_id)
    flag(archived, is_active=False)
    response = ok162.shift(client, jwt_token_admin, seed_user, seed_project, work_line, excluded_allowances=[excluded])
    assert response.status_code == 200, response.json
    assert sources(db_session, response.json["shift_report_id"]) == [("Оставить", "automatic")]


def test_removed_automatic_default_is_not_reapplied_by_later_edits(client, jwt_token_admin, db_session, default, assign, seed_user, seed_project, work_line):
    a = default("A")
    assign(seed_user["user_id"], a)
    shift_id = ok162.shift(client, jwt_token_admin, seed_user, seed_project, work_line).json["shift_report_id"]
    headers = auth(jwt_token_admin)
    assert client.patch(f"/shift_reports/{shift_id}/edit", json={"allowances": []}, headers=headers).status_code == 200
    for body in ({"comment": "x"}, {"date": DEC_1 + 3_600_000}):
        assert client.patch(f"/shift_reports/{shift_id}/edit", json=body, headers=headers).status_code == 200
    assert sources(db_session, shift_id) == []


# History


def test_flag_switch_and_archival_keep_snapshots_and_payroll(client, jwt_token_admin, db_session, default, flag, seed_user, seed_project, work_line):
    a = default("A")
    shift_id = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, allowances=[a])).json["shift_report_id"]
    before = shift_state(db_session, shift_id)
    flag(a, is_default=False)
    assert shift_state(db_session, shift_id) == before
    # Ordinary edits keep the snapshot even though it is no longer available.
    assert client.patch(f"/shift_reports/{shift_id}/edit", json={"comment": "x"}, headers=auth(jwt_token_admin)).status_code == 200
    flag(a, is_active=False)
    assert shift_state(db_session, shift_id) == before


def test_idempotent_replay_ignores_flag_changes(client, jwt_token_admin, db_session, default, flag, seed_user, seed_project, work_line):
    a = default("A")
    payload = shift_payload(seed_user, seed_project, work_line, allowances=[a])
    first = create(client, jwt_token_admin, payload, key="ok-182-replay")
    assert first.status_code == 200, first.json
    flag(a, is_default=False)
    replay = create(client, jwt_token_admin, payload, key="ok-182-replay")
    assert replay.status_code == 200, replay.json
    assert replay.json["shift_report_id"] == first.json["shift_report_id"]
    assert db_session.query(ShiftReportAllowances).count() == 1


# Moving between specifications


def test_move_keeps_default_without_destination_link(client, jwt_token_admin, db_session, default, add_allowance, seed_user, seed_project, work_line, other_project):
    d = default("D")
    new = default("N", "fixed", 300)
    shift_id = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, allowances=[d])).json["shift_report_id"]
    response = move(client, jwt_token_admin, shift_id, other_project, allowances=[d, new])
    assert response.status_code == 200, response.json
    state = shift_state(db_session, shift_id)
    assert state["project"] == UUID(other_project)
    assert state["snapshots"] == [("D", "percentage", D("25"), D("250.00")), ("N", "fixed", D("300"), D("300.00"))]


def test_move_rejects_allowance_that_stopped_being_default(client, jwt_token_admin, db_session, default, flag, seed_user, seed_project, work_line, other_project):
    d = default("D")
    shift_id = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, allowances=[d])).json["shift_report_id"]
    flag(d, is_default=False)
    before = shift_state(db_session, shift_id)
    response = move(client, jwt_token_admin, shift_id, other_project)
    assert response.status_code == 422, response.json
    assert response.json["allowance_ids"] == [d]
    assert shift_state(db_session, shift_id) == before


# Concurrency


def test_unflagging_waits_for_a_shift_applying_the_default(test_app, default, seed_user, seed_project, seed_admin, db_session):
    from app.database.db_globals import Session

    a = UUID(default("A"))
    actor = UUID(seed_admin["user_id"])
    applying = Session.session_factory()
    try:
        shift = _shift_in(applying, seed_user, seed_project, seed_admin)
        AllowancesManager.apply_to_shift(applying, shift, [a], actor)
        done = threading.Event()

        def unflag():
            AllowancesManager().update_allowance(a, is_default=False, updated_by=actor)
            done.set()

        editor = threading.Thread(target=unflag)
        editor.start()
        time.sleep(0.5)
        assert not done.is_set(), "the flag change must wait for the applying transaction"
        applying.commit()
        editor.join(10)
        assert done.is_set()
    finally:
        applying.close()
    db_session.expire_all()
    assert db_session.query(ShiftReportAllowances).count() == 1

    # After the commit the allowance is no longer offered on the unlinked specification.
    session = Session.session_factory()
    try:
        shift = _shift_in(session, seed_user, seed_project, seed_admin)
        with pytest.raises(AllowanceUnavailableError):
            AllowancesManager.apply_to_shift(session, shift, [a], actor)
    finally:
        session.rollback()
        session.close()
