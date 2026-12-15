from uuid import UUID, uuid4

import pytest


@pytest.fixture
def leaves_manager(db_session):
    from app.database.managers.leaves_manager import LeavesManager

    return LeavesManager(session=db_session)  # type: ignore


def test_add_leave_success(client, jwt_token, seed_user, seed_leader, db_session):
    from app.database.models import Leaves

    headers = {"Authorization": f"Bearer {jwt_token}"}
    payload = {
        "user": seed_user["user_id"],
        "responsible": seed_leader["user_id"],
        "start_date": 20240201,
        "end_date": 20240205,
        "reason": "vacation",
        "comment": "Trip",
    }

    response = client.post("/leaves/add", json=payload, headers=headers)

    assert response.status_code == 200
    leave_id = response.json["leave_id"]

    leave = db_session.query(Leaves).filter_by(leave_id=UUID(leave_id)).first()
    assert leave is not None
    assert leave.reason.value == "vacation"
    assert str(leave.user_id) == seed_user["user_id"]


def test_add_leave_overlap(client, jwt_token, seed_leave, seed_user, seed_leader):
    headers = {"Authorization": f"Bearer {jwt_token}"}
    payload = {
        "user": seed_user["user_id"],
        "responsible": seed_leader["user_id"],
        "start_date": 20240104,
        "end_date": 20240106,
        "reason": "sick_leave",
    }

    response = client.post("/leaves/add", json=payload, headers=headers)

    assert response.status_code == 409
    assert response.json["msg"] == "Leave overlaps with existing record"


def test_add_leave_conflict_with_shift(
    client, jwt_token, seed_shift_report, seed_leader
):
    headers = {"Authorization": f"Bearer {jwt_token}"}
    payload = {
        "user": seed_shift_report["user"],
        "responsible": seed_leader["user_id"],
        "start_date": seed_shift_report["date_start"],
        "end_date": seed_shift_report["date_end"] + 1,
        "reason": "day_off",
    }

    response = client.post("/leaves/add", json=payload, headers=headers)

    assert response.status_code == 200


def test_add_leave_conflicts_with_open_shift(
    client, jwt_token, seed_user, seed_leader, seed_project, db_session
):
    from app.database.models import ShiftReports

    report = ShiftReports(
        shift_report_id=uuid4(),
        user=UUID(seed_user["user_id"]),
        date=20240103,
        date_start=20240103,
        date_end=None,
        project=UUID(seed_project["project_id"]),
        created_by=UUID(seed_leader["user_id"]),
        signed=False,
        deleted=False,
    )
    report_id = report.shift_report_id
    db_session.add(report)
    db_session.commit()

    response = client.post(
        "/leaves/add",
        json={
            "user": seed_user["user_id"],
            "responsible": seed_leader["user_id"],
            "start_date": 20240103,
            "end_date": 20240103,
            "reason": "day_off",
        },
        headers={"Authorization": f"Bearer {jwt_token}"},
    )

    assert response.status_code == 409
    assert response.json["msg"] == "Shift exists within the specified period"
    assert response.json["detail"] == {
        "conflict_type": "open_shift",
        "shift_report": {
            "shift_report_id": str(report_id),
            "user": seed_user["user_id"],
            "date": 20240103,
            "date_start": 20240103,
            "date_end": None,
        },
    }


def test_add_leave_ignores_open_shift_on_another_day(
    client, jwt_token, seed_user, seed_leader, seed_project, db_session
):
    from app.database.models import ShiftReports

    report = ShiftReports(
        shift_report_id=uuid4(),
        user=UUID(seed_user["user_id"]),
        date=20240101,
        date_start=20240101,
        date_end=None,
        project=UUID(seed_project["project_id"]),
        created_by=UUID(seed_leader["user_id"]),
        signed=False,
        deleted=False,
    )
    db_session.add(report)
    db_session.commit()

    response = client.post(
        "/leaves/add",
        json={
            "user": seed_user["user_id"],
            "responsible": seed_leader["user_id"],
            "start_date": 20240103,
            "end_date": 20240103,
            "reason": "day_off",
        },
        headers={"Authorization": f"Bearer {jwt_token}"},
    )

    assert response.status_code == 200


def test_add_leave_cancels_unstarted_shift_and_sets_leave_id(
    client, jwt_token, seed_user, seed_leader, seed_project, db_session
):
    from app.database.models import ShiftReports

    report = ShiftReports(
        shift_report_id=uuid4(),
        user=UUID(seed_user["user_id"]),
        date=20240103,
        date_start=None,
        date_end=None,
        project=UUID(seed_project["project_id"]),
        created_by=UUID(seed_leader["user_id"]),
        signed=False,
        deleted=False,
    )
    report_id = report.shift_report_id
    db_session.add(report)
    db_session.commit()

    response = client.post(
        "/leaves/add",
        json={
            "user": seed_user["user_id"],
            "responsible": seed_leader["user_id"],
            "start_date": 20240103,
            "end_date": 20240103,
            "reason": "day_off",
        },
        headers={"Authorization": f"Bearer {jwt_token}"},
    )

    assert response.status_code == 200
    saved_report = (
        db_session.query(ShiftReports)
        .populate_existing()
        .filter_by(shift_report_id=report_id)
        .one()
    )
    assert saved_report.deleted is True
    assert str(saved_report.leave_id) == response.json["leave_id"]


def test_edit_leave_cancels_newly_included_unstarted_shift(
    client, jwt_token, seed_leave, seed_project, seed_leader, db_session
):
    from app.database.models import ShiftReports

    report = ShiftReports(
        shift_report_id=uuid4(),
        user=UUID(seed_leave["user"]),
        date=20240104,
        date_start=None,
        date_end=None,
        project=UUID(seed_project["project_id"]),
        created_by=UUID(seed_leader["user_id"]),
        signed=False,
        deleted=False,
    )
    report_id = report.shift_report_id
    db_session.add(report)
    db_session.commit()

    response = client.patch(
        f"/leaves/{seed_leave['leave_id']}/edit",
        json={"end_date": 20240104},
        headers={"Authorization": f"Bearer {jwt_token}"},
    )

    assert response.status_code == 200
    saved_report = (
        db_session.query(ShiftReports)
        .populate_existing()
        .filter_by(shift_report_id=report_id)
        .one()
    )
    assert saved_report.deleted is True
    assert str(saved_report.leave_id) == seed_leave["leave_id"]


def test_hard_delete_leave_unlinks_cancelled_shifts_without_restoring_them(
    client, jwt_token, seed_leave, seed_project, seed_leader, db_session
):
    from app.database.models import ShiftReports

    report = ShiftReports(
        shift_report_id=uuid4(),
        user=UUID(seed_leave["user"]),
        date=20240103,
        date_start=None,
        date_end=None,
        project=UUID(seed_project["project_id"]),
        created_by=UUID(seed_leader["user_id"]),
        signed=False,
        deleted=True,
        leave_id=UUID(seed_leave["leave_id"]),
    )
    report_id = report.shift_report_id
    db_session.add(report)
    db_session.commit()

    response = client.delete(
        f"/leaves/{seed_leave['leave_id']}/delete/hard",
        headers={"Authorization": f"Bearer {jwt_token}"},
    )

    assert response.status_code == 200
    saved_report = (
        db_session.query(ShiftReports)
        .populate_existing()
        .filter_by(shift_report_id=report_id)
        .one()
    )
    assert saved_report.leave_id is None
    assert saved_report.deleted is True


def test_shift_creation_conflict_with_leave(
    client,
    jwt_token,
    seed_leave,
    seed_project,
    seed_work_price,
    seed_project_work_own,
):
    headers = {"Authorization": f"Bearer {jwt_token}"}

    payload = {
        "user": seed_leave["user"],
        "date": 20240103,
        "project": seed_project["project_id"],
        "signed": False,
        "details": [],
    }

    response = client.post("/shift_reports/add", json=payload, headers=headers)

    assert response.status_code == 409
    assert response.json["msg"] == "User has a leave during the requested date"


def test_leave_reasons_list(client, jwt_token):
    headers = {"Authorization": f"Bearer {jwt_token}"}

    response = client.get("/leaves/reasons/all", headers=headers)

    assert response.status_code == 200
    assert response.json["msg"] == "Leave reasons found successfully"

    reasons = response.json["reasons"]
    assert len(reasons) == 3

    expected = {
        "vacation": "Отпуск",
        "sick_leave": "Больничный",
        "day_off": "Отгул",
    }
    assert {item["reason_id"]: item["name"] for item in reasons} == expected


# OK-155: delete contract. Hard delete = DELETE .../delete/hard, soft = PATCH .../delete/soft.
def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_hard_delete_leave_removes_only_target_leave(
    client, jwt_token, seed_leave, seed_user, seed_leader, db_session
):
    from app.database.models import Leaves
    from app.database.models.leaves import AbsenceReason

    other = Leaves(
        leave_id=uuid4(),
        user_id=UUID(seed_user["user_id"]),
        responsible_id=UUID(seed_leader["user_id"]),
        start_date=20240201,
        end_date=20240205,
        reason=AbsenceReason.VACATION,
        created_by=UUID(seed_leader["user_id"]),
        deleted=False,
    )
    other_id = other.leave_id
    db_session.add(other)
    db_session.commit()

    response = client.delete(
        f"/leaves/{seed_leave['leave_id']}/delete/hard", headers=_auth(jwt_token)
    )

    assert response.status_code == 200
    assert response.json["leave_id"] == seed_leave["leave_id"]
    db_session.expire_all()
    assert db_session.get(Leaves, UUID(seed_leave["leave_id"])) is None
    assert db_session.get(Leaves, other_id) is not None


def test_hard_delete_leave_twice_returns_404(client, jwt_token, seed_leave):
    url = f"/leaves/{seed_leave['leave_id']}/delete/hard"

    assert client.delete(url, headers=_auth(jwt_token)).status_code == 200
    second = client.delete(url, headers=_auth(jwt_token))

    assert second.status_code == 404
    assert second.json["msg"] == "Leave not found"


def test_hard_delete_missing_leave_returns_404(client, jwt_token):
    response = client.delete(f"/leaves/{uuid4()}/delete/hard", headers=_auth(jwt_token))

    assert response.status_code == 404


def test_hard_delete_leave_malformed_uuid_returns_400(client, jwt_token):
    response = client.delete("/leaves/not-a-uuid/delete/hard", headers=_auth(jwt_token))

    assert response.status_code == 400
    assert response.json["msg"] == "Invalid UUID format"


def test_hard_delete_leave_requires_auth(client, seed_leave, db_session):
    from app.database.models import Leaves

    response = client.delete(f"/leaves/{seed_leave['leave_id']}/delete/hard")

    assert response.status_code == 401
    assert db_session.get(Leaves, UUID(seed_leave["leave_id"])) is not None


@pytest.mark.parametrize("token_fixture", ["jwt_token_user", "jwt_token_leader"])
def test_hard_delete_leave_forbidden_for_non_admin(
    client, request, token_fixture, seed_leave, db_session
):
    from app.database.models import Leaves

    token = request.getfixturevalue(token_fixture)
    response = client.delete(
        f"/leaves/{seed_leave['leave_id']}/delete/hard", headers=_auth(token)
    )

    assert response.status_code == 403
    db_session.expire_all()
    assert db_session.get(Leaves, UUID(seed_leave["leave_id"])) is not None


@pytest.mark.parametrize(
    ("method", "path"),
    [("delete", "delete/soft"), ("patch", "delete/hard")],
)
def test_leave_delete_wrong_method_returns_405(
    client, jwt_token, seed_leave, method, path
):
    response = getattr(client, method)(
        f"/leaves/{seed_leave['leave_id']}/{path}", headers=_auth(jwt_token)
    )

    assert response.status_code == 405


@pytest.mark.parametrize("path", ["delete", ""])
def test_leave_delete_unregistered_path_returns_404(
    client, jwt_token, seed_leave, path
):
    response = client.delete(
        f"/leaves/{seed_leave['leave_id']}/{path}".rstrip("/"), headers=_auth(jwt_token)
    )

    assert response.status_code == 404


def test_soft_delete_leave_is_idempotent_and_keeps_record(
    client, jwt_token, seed_leave, db_session
):
    from app.database.models import Leaves

    url = f"/leaves/{seed_leave['leave_id']}/delete/soft"

    assert client.patch(url, headers=_auth(jwt_token)).status_code == 200
    assert client.patch(url, headers=_auth(jwt_token)).status_code == 200

    db_session.expire_all()
    saved = db_session.get(Leaves, UUID(seed_leave["leave_id"]))
    assert saved is not None and saved.deleted is True


def test_soft_delete_missing_leave_returns_404(client, jwt_token):
    response = client.patch(f"/leaves/{uuid4()}/delete/soft", headers=_auth(jwt_token))

    assert response.status_code == 404


def test_hard_delete_leave_rolls_back_shift_unlink_on_failure(
    client, jwt_token, seed_leave, seed_project, seed_leader, db_session, monkeypatch
):
    from sqlalchemy.orm import Session

    from app.database.models import Leaves, ShiftReports

    report = ShiftReports(
        shift_report_id=uuid4(),
        user=UUID(seed_leave["user"]),
        date=20240103,
        project=UUID(seed_project["project_id"]),
        created_by=UUID(seed_leader["user_id"]),
        signed=False,
        deleted=True,
        leave_id=UUID(seed_leave["leave_id"]),
    )
    report_id = report.shift_report_id
    db_session.add(report)
    db_session.commit()

    def fail_delete(self, instance):
        raise RuntimeError("boom")

    monkeypatch.setattr(Session, "delete", fail_delete)
    response = client.delete(
        f"/leaves/{seed_leave['leave_id']}/delete/hard", headers=_auth(jwt_token)
    )
    monkeypatch.undo()

    assert response.status_code == 500
    db_session.expire_all()
    assert db_session.get(Leaves, UUID(seed_leave["leave_id"])) is not None
    saved_report = db_session.get(ShiftReports, report_id)
    assert str(saved_report.leave_id) == seed_leave["leave_id"]
    assert saved_report.deleted is True


def _unstarted_shift(db_session, user_id, project_id, created_by, date, **extra):
    from app.database.models import ShiftReports

    report = ShiftReports(
        shift_report_id=uuid4(),
        user=UUID(user_id),
        date=date,
        date_start=None,
        date_end=None,
        project=UUID(project_id),
        created_by=UUID(created_by),
        signed=False,
        deleted=extra.pop("deleted", False),
        **extra,
    )
    db_session.add(report)
    db_session.commit()
    return report.shift_report_id


def _shift(db_session, report_id):
    from app.database.models import ShiftReports

    return (
        db_session.query(ShiftReports)
        .populate_existing()
        .filter_by(shift_report_id=report_id)
        .one()
    )


def test_soft_delete_does_not_cancel_shifts_even_when_repeated(
    client, jwt_token, seed_leave, seed_project, seed_leader, db_session
):
    # OK-155: soft delete went through update_leave, which cancelled shifts in the period.
    report_id = _unstarted_shift(
        db_session, seed_leave["user"], seed_project["project_id"],
        seed_leader["user_id"], 20240102,
    )
    url = f"/leaves/{seed_leave['leave_id']}/delete/soft"
    assert client.patch(url, headers=_auth(jwt_token)).status_code == 200
    assert client.patch(url, headers=_auth(jwt_token)).status_code == 200

    saved = _shift(db_session, report_id)
    assert saved.deleted is False and saved.leave_id is None


def test_soft_delete_keeps_previously_cancelled_shifts_cancelled(
    client, jwt_token, seed_leave, seed_project, seed_leader, db_session
):
    report_id = _unstarted_shift(
        db_session, seed_leave["user"], seed_project["project_id"],
        seed_leader["user_id"], 20240103,
        deleted=True, leave_id=UUID(seed_leave["leave_id"]),
    )
    url = f"/leaves/{seed_leave['leave_id']}/delete/soft"
    assert client.patch(url, headers=_auth(jwt_token)).status_code == 200

    saved = _shift(db_session, report_id)
    assert saved.deleted is True
    assert str(saved.leave_id) == seed_leave["leave_id"]


def test_edit_of_soft_deleted_leave_does_not_cancel_shifts(
    client, jwt_token, seed_leave, seed_project, seed_leader, db_session
):
    url = f"/leaves/{seed_leave['leave_id']}"
    assert client.patch(f"{url}/delete/soft", headers=_auth(jwt_token)).status_code == 200
    report_id = _unstarted_shift(
        db_session, seed_leave["user"], seed_project["project_id"],
        seed_leader["user_id"], 20240106,
    )
    # Existing contract: editing a deleted leave is allowed; it stays deleted.
    response = client.patch(
        f"{url}/edit", json={"end_date": 20240106}, headers=_auth(jwt_token)
    )
    assert response.status_code == 200

    saved = _shift(db_session, report_id)
    assert saved.deleted is False and saved.leave_id is None


def test_leave_audit_timestamps_are_milliseconds(
    client, jwt_token, seed_user, seed_leader, db_session
):
    from app.database.models import Leaves

    response = client.post(
        "/leaves/add",
        json={
            "user": seed_user["user_id"],
            "responsible": seed_leader["user_id"],
            "start_date": 20240301,
            "end_date": 20240302,
            "reason": "vacation",
        },
        headers=_auth(jwt_token),
    )
    leave_id = response.json["leave_id"]
    ms_floor = 10**12  # any ms value after Sep 2001; seconds stay below 10^11

    def saved():
        db_session.expire_all()
        return db_session.get(Leaves, UUID(leave_id))

    assert saved().created_at >= ms_floor
    assert client.patch(
        f"/leaves/{leave_id}/edit", json={"comment": "x"}, headers=_auth(jwt_token)
    ).status_code == 200
    edited_at = saved().updated_at
    assert edited_at >= ms_floor
    assert client.patch(
        f"/leaves/{leave_id}/delete/soft", headers=_auth(jwt_token)
    ).status_code == 200
    assert saved().updated_at >= edited_at
