"""OK-156: places on shift creation and Idempotency-Key (real PostgreSQL)."""

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.adapters.shift_reports import SQLAlchemyShiftReportRepository
from app.database.managers.shift_reports_managers import ShiftReportsManager
from app.database.models import (
    Places,
    ProjectPlaceRelations,
    ShiftPlaceRelations,
    ShiftReportCreateRequests,
    ShiftReports,
)

DATE = 20240110  # outside seed_leave (20240101-20240105)


def _place(db_session, object_id, project_id=None, deleted=False):
    place = Places(place_id=uuid4(), object_id=UUID(object_id), name="P", deleted=deleted)
    db_session.add(place)
    db_session.flush()
    if project_id:
        db_session.add(
            ProjectPlaceRelations(project_id=UUID(project_id), place_id=place.place_id)
        )
    db_session.commit()
    return str(place.place_id)


@pytest.fixture
def places(db_session, seed_project):
    return [
        _place(db_session, seed_project["object"], seed_project["project_id"])
        for _ in range(2)
    ]


@pytest.fixture
def payload(seed_user, seed_leader, seed_admin, seed_project, places):
    return {
        "user_ids": [seed_user["user_id"], seed_leader["user_id"], seed_admin["user_id"]],
        "date": DATE,
        "project": seed_project["project_id"],
        "places": places,
    }


def _single(payload):
    data = {k: v for k, v in payload.items() if k != "user_ids"}
    return {**data, "user": payload["user_ids"][0]}


def post(client, token, payload, key=None, url="/shift_reports/add-bulk", headers=None):
    headers = dict(headers or {"Authorization": f"Bearer {token}"})
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post(url, json=payload, headers=headers)


def _places_of(db_session, report_id):
    db_session.expire_all()
    return {
        str(row.place_id)
        for row in db_session.query(ShiftPlaceRelations).filter_by(
            shift_report_id=UUID(report_id)
        )
    }


def _counts(db_session):
    db_session.expire_all()
    return (
        db_session.query(ShiftReports).count(),
        db_session.query(ShiftPlaceRelations).count(),
        db_session.query(ShiftReportCreateRequests).count(),
    )


# --- places -----------------------------------------------------------------


def test_bulk_three_employees_get_date_project_and_places(
    client, jwt_token_admin, payload, places, db_session
):
    response = post(client, jwt_token_admin, payload)
    assert response.status_code == 200, response.json
    ids = response.json["shift_report_ids"]
    assert len(ids) == 3
    for report_id, user_id in zip(ids, payload["user_ids"]):
        report = db_session.get(ShiftReports, UUID(report_id))
        assert (str(report.user), report.date, str(report.project)) == (
            user_id, DATE, payload["project"],
        )
        assert _places_of(db_session, report_id) == set(places)


def test_single_create_with_places_is_exposed_by_read_endpoints(
    client, jwt_token_admin, payload, places, db_session
):
    response = post(client, jwt_token_admin, _single(payload), url="/shift_reports/add")
    assert response.status_code == 200, response.json
    report_id = response.json["shift_report_id"]
    assert _places_of(db_session, report_id) == set(places)
    auth = {"Authorization": f"Bearer {jwt_token_admin}"}
    view = client.get(f"/shift_reports/{report_id}/view", headers=auth)
    assert {item["place_id"] for item in view.json["shift_report"]["places"]} == set(places)
    listed = client.get(f"/shift_reports/all?place_id={places[0]}", headers=auth)
    assert [item["shift_report_id"] for item in listed.json["shift_reports"]] == [report_id]


def test_duplicate_places_and_users_are_collapsed(client, jwt_token_admin, payload, places, db_session):
    payload["places"] = places + [places[0].upper()]
    payload["user_ids"] += payload["user_ids"][:1]
    response = post(client, jwt_token_admin, payload)
    assert response.status_code == 200, response.json
    assert len(response.json["shift_report_ids"]) == 3
    assert _counts(db_session)[:2] == (3, 6)


@pytest.mark.parametrize("places_value", [None, []])
def test_omitted_or_empty_places_create_no_relations(
    client, jwt_token_admin, payload, db_session, places_value
):
    if places_value is None:
        del payload["places"]
    else:
        payload["places"] = places_value
    assert post(client, jwt_token_admin, payload).status_code == 200
    assert _counts(db_session)[:2] == (3, 0)


@pytest.mark.parametrize("places_value", ["x", 5, None, ["bad-uuid"], [None], [1]])
@pytest.mark.parametrize("url", ["/shift_reports/add", "/shift_reports/add-bulk"])
def test_invalid_places_payload_is_400(client, jwt_token_admin, payload, db_session, places_value, url):
    payload["places"] = places_value
    body = _single(payload) if url.endswith("/add") else payload
    response = post(client, jwt_token_admin, body, url=url)
    assert response.status_code == 400, response.json
    assert _counts(db_session) == (0, 0, 0)


@pytest.mark.parametrize("kind", ["missing", "deleted", "unlinked", "other_object"])
@pytest.mark.parametrize("url", ["/shift_reports/add", "/shift_reports/add-bulk"])
def test_unavailable_place_fails_whole_request(
    client, jwt_token_admin, payload, seed_project, seed_user, db_session, kind, url
):
    from app.database.models import Objects

    if kind == "missing":
        bad = str(uuid4())
    elif kind == "deleted":
        bad = _place(db_session, seed_project["object"], seed_project["project_id"], deleted=True)
    elif kind == "unlinked":
        bad = _place(db_session, seed_project["object"])
    else:
        other = Objects(
            object_id=uuid4(), name="O2", address="a", status="active",
            created_by=UUID(seed_user["user_id"]), city_id=UUID(seed_user["city"]), deleted=False,
        )
        db_session.add(other)
        db_session.commit()
        bad = _place(db_session, str(other.object_id))
    payload["places"].append(bad)
    body = _single(payload) if url.endswith("/add") else payload
    response = post(client, jwt_token_admin, body, url=url)
    assert response.status_code == 409, response.json
    assert bad in response.json["msg"]
    assert _counts(db_session) == (0, 0, 0)


# --- employees and specification -------------------------------------------


def test_unknown_employee_fails_whole_request(client, jwt_token_admin, payload, db_session):
    payload["user_ids"].append(str(uuid4()))
    assert post(client, jwt_token_admin, payload, key="k1").status_code == 400
    assert _counts(db_session) == (0, 0, 0)


def _soft_delete_user(db_session, user_id):
    from app.database.models import Users

    db_session.get(Users, UUID(user_id)).deleted = True
    db_session.commit()


@pytest.mark.parametrize("url", ["/shift_reports/add", "/shift_reports/add-bulk"])
def test_deleted_employee_fails_whole_request(client, jwt_token_admin, payload, db_session, url):
    # Bulk: the deleted employee goes last, after two valid shifts were written.
    deleted = payload["user_ids"].pop(1)  # seed_leader; not the admin making the request
    payload["user_ids"].append(deleted)
    if url.endswith("/add"):
        payload["user_ids"].insert(0, deleted)
    _soft_delete_user(db_session, deleted)
    body = _single(payload) if url.endswith("/add") else payload
    response = post(client, jwt_token_admin, body, key="k1", url=url)
    assert response.status_code == 409, response.json
    assert deleted in response.json["msg"]
    assert _counts(db_session) == (0, 0, 0)


def test_employee_row_is_share_locked_until_commit(
    client, jwt_token_admin, payload, db_session, monkeypatch
):
    """A concurrent soft delete of the employee must wait for the creation."""
    original = ShiftReportsManager._lock_available_places
    locked, release = threading.Event(), threading.Event()

    def holding(self, session, project_id, place_ids):
        result = original(self, session, project_id, place_ids)
        locked.set()
        release.wait(5)
        return result

    monkeypatch.setattr(ShiftReportsManager, "_lock_available_places", holding)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(post, client, jwt_token_admin, _single(payload), None, "/shift_reports/add")
        assert locked.wait(5)
        with pytest.raises(OperationalError, match="lock"), db_session.get_bind().begin() as connection:
            connection.execute(text("SET LOCAL lock_timeout = '200ms'"))
            connection.execute(
                text("UPDATE users SET deleted = true WHERE user_id = :id"),
                {"id": payload["user_ids"][0]},
            )
        release.set()
        assert future.result().status_code == 200


def test_employee_absence_fails_whole_request(client, jwt_token_admin, payload, seed_leave, db_session):
    payload["date"] = 20240102  # seed_user is absent
    assert post(client, jwt_token_admin, payload, key="k1").status_code == 409
    assert _counts(db_session) == (0, 0, 0)


@pytest.mark.parametrize("url", ["/shift_reports/add", "/shift_reports/add-bulk"])
def test_project_not_in_progress_fails(client, jwt_token_admin, payload, db_session, url):
    from app.database.models import Projects

    db_session.get(Projects, UUID(payload["project"])).status = "pending"
    db_session.commit()
    body = _single(payload) if url.endswith("/add") else payload
    assert post(client, jwt_token_admin, body, key="k1", url=url).status_code == 409
    assert _counts(db_session) == (0, 0, 0)


def test_user_role_cannot_create(client, jwt_token_user, payload, db_session):
    assert post(client, jwt_token_user, payload, key="k1").status_code == 403
    assert _counts(db_session) == (0, 0, 0)


# --- transaction ------------------------------------------------------------


def test_failure_on_third_shift_rolls_back_all_then_retry_succeeds(
    client, jwt_token_admin, payload, db_session, monkeypatch
):
    original = ShiftReportsManager._lock_available_places
    calls = []

    def failing(self, session, project_id, place_ids):
        calls.append(project_id)
        if len(calls) == 3:
            raise RuntimeError("boom on third shift")
        return original(self, session, project_id, place_ids)

    monkeypatch.setattr(ShiftReportsManager, "_lock_available_places", failing)
    assert post(client, jwt_token_admin, payload, key="retry-1").status_code == 500
    assert len(calls) == 3
    assert _counts(db_session) == (0, 0, 0)

    monkeypatch.setattr(ShiftReportsManager, "_lock_available_places", original)
    response = post(client, jwt_token_admin, payload, key="retry-1")
    assert response.status_code == 200, response.json
    assert _counts(db_session) == (3, 6, 1)


def test_place_rows_are_share_locked_until_commit(
    client, jwt_token_admin, payload, places, db_session, monkeypatch, test_app
):
    """A concurrent soft delete of a selected place must wait for the creation."""
    original = ShiftReportsManager._lock_available_places
    locked, release = threading.Event(), threading.Event()

    def holding(self, session, project_id, place_ids):
        result = original(self, session, project_id, place_ids)
        locked.set()
        release.wait(5)
        return result

    monkeypatch.setattr(ShiftReportsManager, "_lock_available_places", holding)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(post, client, jwt_token_admin, _single(payload), None, "/shift_reports/add")
        assert locked.wait(5)
        engine = db_session.get_bind()
        with pytest.raises(OperationalError, match="lock"), engine.begin() as connection:
            connection.execute(text("SET LOCAL lock_timeout = '200ms'"))
            connection.execute(
                text("UPDATE places SET deleted = true WHERE place_id = :id"),
                {"id": places[0]},
            )
        release.set()
        assert future.result().status_code == 200


# --- idempotency ------------------------------------------------------------


@pytest.mark.parametrize("url", ["/shift_reports/add", "/shift_reports/add-bulk"])
def test_sequential_replay_returns_original_ids_without_side_effects(
    client, jwt_token_admin, payload, db_session, monkeypatch, url
):
    statistics = Mock()
    monkeypatch.setattr(
        "app.web.shift_reports.routes._repository",
        lambda: SQLAlchemyShiftReportRepository(statistics=statistics),
    )
    body = _single(payload) if url.endswith("/add") else payload
    first = post(client, jwt_token_admin, body, key="op-1", url=url)
    assert first.status_code == 200, first.json
    created = _counts(db_session)
    second = post(client, jwt_token_admin, body, key="op-1", url=url)
    assert second.status_code == 200
    assert second.json == first.json
    assert _counts(db_session) == created
    # The replay recalculates (to heal a failed first recalculation), nothing else.
    project = {UUID(payload["project"])}
    assert [c.args[0] for c in statistics.recalculate_many.call_args_list] == [project] * 2


def _statistics(monkeypatch, *side_effect):
    statistics = Mock()
    statistics.recalculate_many.side_effect = list(side_effect)
    monkeypatch.setattr(
        "app.web.shift_reports.routes._repository",
        lambda: SQLAlchemyShiftReportRepository(statistics=statistics),
    )
    return statistics


@pytest.mark.parametrize("url", ["/shift_reports/add", "/shift_reports/add-bulk"])
def test_statistics_failure_after_commit_and_on_replay_is_200_then_repaired(
    client, jwt_token_admin, payload, db_session, monkeypatch, url
):
    statistics = _statistics(
        monkeypatch, RuntimeError("redis down"), RuntimeError("redis down"), None
    )
    body = _single(payload) if url.endswith("/add") else payload
    created = (1, 2, 1) if url.endswith("/add") else (3, 6, 1)

    first = post(client, jwt_token_admin, body, key="op-1", url=url)
    assert first.status_code == 200, first.json
    assert _counts(db_session) == created  # saved exactly once
    db_session.expire_all()
    stored = db_session.query(ShiftReportCreateRequests).one().shift_report_ids
    ids = first.json.get("shift_report_ids") or [first.json["shift_report_id"]]
    assert ids == [str(item) for item in stored]

    # Replay while the cache is still failing: the original result anyway.
    failed_replay = post(client, jwt_token_admin, body, key="op-1", url=url)
    assert (failed_replay.status_code, failed_replay.json) == (200, first.json)
    # A later replay repairs the statistics.
    repaired = post(client, jwt_token_admin, body, key="op-1", url=url)
    assert (repaired.status_code, repaired.json) == (200, first.json)
    assert _counts(db_session) == created
    assert [c.args[0] for c in statistics.recalculate_many.call_args_list] == [
        {UUID(payload["project"])}
    ] * 3


def test_statistics_failure_is_logged_with_project_and_without_key(
    client, jwt_token_admin, payload, monkeypatch, caplog
):
    _statistics(monkeypatch, RuntimeError("redis down"))
    app_logger = logging.getLogger("ok_service")  # does not propagate to caplog
    app_logger.addHandler(caplog.handler)
    try:
        assert post(client, jwt_token_admin, payload, key="secret-op-key").status_code == 200
    finally:
        app_logger.removeHandler(caplog.handler)
    [record] = [r for r in caplog.records if "Statistics refresh failed" in r.getMessage()]
    assert payload["project"] in record.getMessage()
    assert record.exc_info and "redis down" in caplog.text
    assert "secret-op-key" not in caplog.text


def test_pre_commit_failure_is_error_and_skips_statistics(
    client, jwt_token_admin, payload, db_session, monkeypatch
):
    statistics = _statistics(monkeypatch)
    payload["places"] = [str(uuid4())]  # unavailable place: rejected inside the transaction
    assert post(client, jwt_token_admin, payload, key="op-1").status_code == 409
    assert _counts(db_session) == (0, 0, 0)
    statistics.recalculate_many.assert_not_called()


@pytest.mark.parametrize("url", ["/shift_reports/add", "/shift_reports/add-bulk"])
def test_replay_succeeds_after_work_became_unavailable(
    client, jwt_token_admin, payload, seed_work, seed_work_price, seed_admin,
    db_session, url,
):
    from app.database.models import ProjectWorks, ShiftReportDetails, Users, WorkPrices

    project_work = ProjectWorks(
        project_work_id=uuid4(), project=UUID(payload["project"]),
        work=UUID(seed_work["work_id"]), quantity=100,
        created_by=UUID(seed_admin["user_id"]),
    )
    db_session.add(project_work)
    db_session.commit()
    payload["details"] = [{
        "project_work": str(project_work.project_work_id),
        "work": seed_work["work_id"], "quantity": 1,
    }]
    body = _single(payload) if url.endswith("/add") else payload
    first = post(client, jwt_token_admin, body, key="op-1", url=url)
    assert first.status_code == 200, first.json
    created = _counts(db_session), db_session.query(ShiftReportDetails).count()

    db_session.query(WorkPrices).update({"deleted": True})
    for category in {db_session.get(Users, UUID(u)).category for u in payload["user_ids"]}:
        db_session.add(WorkPrices(
            work_price_id=uuid4(), work=UUID(seed_work["work_id"]), category=category,
            price=-1, created_by=UUID(seed_admin["user_id"]), deleted=False,
        ))
    db_session.commit()
    # The setup really blocks the work: a new operation is rejected.
    assert post(client, jwt_token_admin, body, key="op-2", url=url).status_code == 409

    replay = post(client, jwt_token_admin, body, key="op-1", url=url)
    assert replay.status_code == 200, replay.json
    assert replay.json == first.json
    db_session.expire_all()
    assert (_counts(db_session), db_session.query(ShiftReportDetails).count()) == created


def test_same_key_different_payload_is_409(client, jwt_token_admin, payload, db_session):
    assert post(client, jwt_token_admin, payload, key="op-1").status_code == 200
    payload["places"] = payload["places"][:1]
    response = post(client, jwt_token_admin, payload, key="op-1")
    assert response.status_code == 409
    assert "Idempotency-Key" in response.json["msg"]
    assert _counts(db_session) == (3, 6, 1)


def test_place_order_does_not_change_request(client, jwt_token_admin, payload, db_session):
    first = post(client, jwt_token_admin, payload, key="op-1")
    payload["places"] = list(reversed(payload["places"]))
    assert post(client, jwt_token_admin, payload, key="op-1").json == first.json


def test_different_keys_and_no_key_create_separate_batches(client, jwt_token_admin, payload, db_session):
    for key in ("a", "b", None, None):
        assert post(client, jwt_token_admin, payload, key=key).status_code == 200
    assert _counts(db_session) == (12, 24, 2)


def test_single_and_bulk_with_same_key_are_separate_operations(
    client, jwt_token_admin, payload, db_session
):
    single = post(client, jwt_token_admin, _single(payload), key="op-1", url="/shift_reports/add")
    bulk = post(client, jwt_token_admin, payload, key="op-1")
    assert single.status_code == bulk.status_code == 200
    assert single.json["shift_report_id"] not in bulk.json["shift_report_ids"]
    assert _counts(db_session)[0] == 4


def test_different_actors_and_api_key_with_same_key_are_not_deduplicated(
    client, jwt_token_admin, jwt_token_leader, seed_leader, payload, db_session
):
    from app.database.models import (
        ApiKeys,
        KeyPermissionTypeRelations,
        PermissionTypes,
        Projects,
    )
    from app.domain.api_keys import hash_api_key
    from app.utils.api_key_permissions import set_api_key_permissions

    # OK-156: the leader may bulk-assign only on a specification they lead.
    db_session.get(Projects, UUID(payload["project"])).project_leader = UUID(seed_leader["user_id"])
    set_api_key_permissions()
    raw_key = str(uuid4())
    key = ApiKeys(api_key_id=uuid4(), name="k", api_key_hashed=hash_api_key(raw_key))
    db_session.add(key)
    permission = db_session.query(PermissionTypes).filter_by(code="shift-reports-create-bulk").one()
    db_session.add(KeyPermissionTypeRelations(
        api_key_id=key.api_key_id, permission_type_id=permission.permission_type_id
    ))
    db_session.commit()

    responses = [
        post(client, jwt_token_admin, payload, key="shared"),
        post(client, jwt_token_leader, payload, key="shared"),
        # The API key acts as the same admin user, but has its own scope.
        post(client, None, payload, key="shared", headers={"API-Key": raw_key}),
    ]
    assert [item.status_code for item in responses] == [200, 200, 200]
    ids = [set(item.json["shift_report_ids"]) for item in responses]
    assert not (ids[0] & ids[1] or ids[0] & ids[2] or ids[1] & ids[2])
    assert _counts(db_session)[2] == 3


@pytest.mark.parametrize("key", ["", "has space", "x" * 129, "кириллица"])
def test_invalid_idempotency_key_is_400(client, jwt_token_admin, payload, db_session, key):
    assert post(client, jwt_token_admin, payload, key=key).status_code == 400
    assert _counts(db_session) == (0, 0, 0)


def test_concurrent_requests_with_same_key_create_one_batch(
    client, jwt_token_admin, payload, db_session, monkeypatch
):
    original = ShiftReportsManager._lock_available_places

    def slow(self, session, project_id, place_ids):
        time.sleep(0.2)  # keep the key claimed while the other request arrives
        return original(self, session, project_id, place_ids)

    monkeypatch.setattr(ShiftReportsManager, "_lock_available_places", slow)
    barrier = threading.Barrier(4)

    def send(_):
        barrier.wait()
        return post(client, jwt_token_admin, payload, key="parallel")

    with ThreadPoolExecutor(4) as pool:
        responses = list(pool.map(send, range(4)))
    assert [item.status_code for item in responses] == [200] * 4
    assert len({tuple(item.json["shift_report_ids"]) for item in responses}) == 1
    assert _counts(db_session) == (3, 6, 1)


def test_swagger_documents_places_and_idempotency_header(client):
    swagger = client.get("/swagger.json").json
    for name in ("ShiftReportCreate", "ShiftReportBulkCreate"):
        prop = swagger["definitions"][name]["properties"]["places"]
        assert prop["type"] == "array" and prop["items"]["type"] == "string"
    for path in ("/shift_reports/add", "/shift_reports/add-bulk"):
        params = swagger["paths"][path]["post"]["parameters"]
        assert any(p["name"] == "Idempotency-Key" and p["in"] == "header" for p in params)


# --- replay vs. current state -------------------------------------------------


@pytest.mark.parametrize("url", ["/shift_reports/add", "/shift_reports/add-bulk"])
def test_replay_succeeds_after_referenced_data_became_unavailable(
    client, jwt_token_admin, payload, places, db_session, url
):
    from app.database.models import Projects

    body = _single(payload) if url.endswith("/add") else payload
    first = post(client, jwt_token_admin, body, key="op-1", url=url)
    assert first.status_code == 200, first.json
    created = _counts(db_session)

    _soft_delete_user(db_session, payload["user_ids"][0])
    db_session.get(Places, UUID(places[0])).deleted = True
    db_session.get(Projects, UUID(payload["project"])).status = "pending"
    db_session.commit()
    # A new operation with the same body is rejected now.
    assert post(client, jwt_token_admin, body, key="op-2", url=url).status_code == 409

    replay = post(client, jwt_token_admin, body, key="op-1", url=url)
    assert (replay.status_code, replay.json) == (200, first.json)
    assert _counts(db_session) == created


def test_replay_after_actor_deactivated_is_rejected(
    client, jwt_token_admin, payload, seed_admin, db_session
):
    from app.database.models import Users

    assert post(client, jwt_token_admin, payload, key="op-1").status_code == 200
    db_session.get(Users, UUID(seed_admin["user_id"])).is_active = False
    db_session.commit()
    replay = post(client, jwt_token_admin, payload, key="op-1")
    assert replay.status_code in (401, 422), replay.json
    assert "shift_report_ids" not in (replay.json or {})
    assert _counts(db_session) == (3, 6, 1)


def test_replay_after_api_key_permission_revoked_is_403(client, payload, db_session):
    from app.database.models import ApiKeys, KeyPermissionTypeRelations, PermissionTypes
    from app.domain.api_keys import hash_api_key
    from app.utils.api_key_permissions import set_api_key_permissions

    set_api_key_permissions()
    raw_key = str(uuid4())
    key = ApiKeys(api_key_id=uuid4(), name="k", api_key_hashed=hash_api_key(raw_key))
    db_session.add(key)
    permission = db_session.query(PermissionTypes).filter_by(code="shift-reports-create-bulk").one()
    grant = KeyPermissionTypeRelations(
        api_key_id=key.api_key_id, permission_type_id=permission.permission_type_id
    )
    db_session.add(grant)
    db_session.commit()
    headers = {"API-Key": raw_key}
    assert post(client, None, payload, key="op-1", headers=headers).status_code == 200

    db_session.delete(grant)
    db_session.commit()
    replay = post(client, None, payload, key="op-1", headers=headers)
    assert replay.status_code == 403, replay.json
    assert _counts(db_session) == (3, 6, 1)


# --- project place unlink -----------------------------------------------------


def _unlink(client, token, project_id, place_ids):
    return client.delete(
        "/project_place_relations/delete-bulk",
        json={"project_id": project_id, "place_ids": place_ids},
        headers={"Authorization": f"Bearer {token}"},
    )


def _relation_ids(db_session, place_id):
    db_session.expire_all()
    return [
        row.project_place_relation_id
        for row in db_session.query(ProjectPlaceRelations).filter_by(place_id=UUID(place_id))
    ]


def test_unlink_unused_place_succeeds_and_used_place_is_409(
    client, jwt_token_admin, payload, places, db_session
):
    payload["places"] = places[:1]
    assert post(client, jwt_token_admin, _single(payload), url="/shift_reports/add").status_code == 200

    response = _unlink(client, jwt_token_admin, payload["project"], [places[1]])
    assert (response.status_code, response.json["deleted_count"]) == (200, 1)
    assert _relation_ids(db_session, places[1]) == []

    [relation_id] = _relation_ids(db_session, places[0])
    assert _unlink(client, jwt_token_admin, payload["project"], [places[0]]).status_code == 409
    single = client.delete(
        f"/project_place_relations/{relation_id}/delete/hard",
        headers={"Authorization": f"Bearer {jwt_token_admin}"},
    )
    assert single.status_code == 409
    assert _relation_ids(db_session, places[0]) == [relation_id]


def _wait_for_lock_waiter(engine, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with engine.connect() as connection:
            waiting = connection.execute(text(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE datname = current_database() AND wait_event_type = 'Lock'"
            )).scalar()
        if waiting:
            return
        time.sleep(0.02)
    raise AssertionError("unlink never waited on the shift creation lock")


def test_unlink_waits_for_concurrent_shift_creation_then_is_409(
    client, jwt_token_admin, payload, places, db_session, monkeypatch
):
    """Unlink starts after creation locked the place but before it committed.

    Old behaviour: the unlink checked "no shift uses it" outside the lock and
    then deleted the link the committed shift relies on.
    """
    original = ShiftReportsManager._lock_available_places
    locked, release = threading.Event(), threading.Event()

    def holding(self, session, project_id, place_ids):
        result = original(self, session, project_id, place_ids)
        locked.set()
        release.wait(5)
        return result

    monkeypatch.setattr(ShiftReportsManager, "_lock_available_places", holding)
    with ThreadPoolExecutor(2) as pool:
        creation = pool.submit(post, client, jwt_token_admin, _single(payload), None, "/shift_reports/add")
        assert locked.wait(5)
        unlink = pool.submit(_unlink, client, jwt_token_admin, payload["project"], places)
        _wait_for_lock_waiter(db_session.get_bind())
        release.set()
        assert creation.result().status_code == 200
        response = unlink.result()
    assert response.status_code == 409, response.json
    assert all(_relation_ids(db_session, place) for place in places)
    assert _counts(db_session)[:2] == (1, 2)


def test_shift_creation_waits_for_concurrent_unlink_then_is_409(
    client, jwt_token_admin, payload, places, db_session
):
    """Unlink locks first: the creation waits, then sees the link gone."""
    engine = db_session.get_bind()
    with engine.connect() as unlinker:
        transaction = unlinker.begin()
        unlinker.execute(
            text("SELECT 1 FROM project_place_relations WHERE place_id = :id FOR UPDATE"),
            {"id": places[0]},
        )
        unlinker.execute(
            text("DELETE FROM project_place_relations WHERE place_id = :id"), {"id": places[0]}
        )
        with ThreadPoolExecutor(1) as pool:
            creation = pool.submit(post, client, jwt_token_admin, _single(payload), None, "/shift_reports/add")
            _wait_for_lock_waiter(engine)
            transaction.commit()
            response = creation.result()
    assert response.status_code == 409, response.json
    assert places[0] in response.json["msg"]
    assert _counts(db_session) == (0, 0, 0)


# --- deleted specification (OK-156 follow-up) ----------------------------------


def _soft_delete_project(db_session, project_id):
    from app.database.models import Projects

    project = db_session.get(Projects, UUID(project_id))
    project.deleted = True  # status stays in_progress
    db_session.commit()
    assert project.status.value == "in_progress"


@pytest.mark.parametrize("url", ["/shift_reports/add", "/shift_reports/add-bulk"])
def test_deleted_in_progress_project_rejects_creation_without_side_effects(
    client, jwt_token_admin, payload, db_session, url
):
    from app.database.models import ShiftReportAllowances, ShiftReportDetails

    _soft_delete_project(db_session, payload["project"])
    body = _single(payload) if url.endswith("/add") else payload
    response = post(client, jwt_token_admin, body, key="k1", url=url)
    assert response.status_code == 409, response.json
    assert "deleted project" in response.json["msg"]
    assert _counts(db_session) == (0, 0, 0)
    assert db_session.query(ShiftReportDetails).count() == 0
    assert db_session.query(ShiftReportAllowances).count() == 0


@pytest.mark.parametrize("url", ["/shift_reports/add", "/shift_reports/add-bulk"])
def test_replay_succeeds_after_project_was_soft_deleted(
    client, jwt_token_admin, payload, db_session, url
):
    body = _single(payload) if url.endswith("/add") else payload
    first = post(client, jwt_token_admin, body, key="op-1", url=url)
    assert first.status_code == 200, first.json
    created = _counts(db_session)

    _soft_delete_project(db_session, payload["project"])
    assert post(client, jwt_token_admin, body, key="op-2", url=url).status_code == 409
    replay = post(client, jwt_token_admin, body, key="op-1", url=url)
    assert (replay.status_code, replay.json) == (200, first.json)
    assert _counts(db_session) == created


def test_shift_creation_waits_for_concurrent_project_delete_then_is_409(
    client, jwt_token_admin, payload, db_session
):
    """Delete locks the specification first: creation waits, then sees deleted."""
    engine = db_session.get_bind()
    with engine.connect() as deleter:
        transaction = deleter.begin()
        deleter.execute(
            text("UPDATE projects SET deleted = true WHERE project_id = :id"),
            {"id": payload["project"]},
        )
        with ThreadPoolExecutor(1) as pool:
            creation = pool.submit(post, client, jwt_token_admin, _single(payload), None, "/shift_reports/add")
            _wait_for_lock_waiter(engine)
            transaction.commit()
            response = creation.result()
    assert response.status_code == 409, response.json
    assert _counts(db_session) == (0, 0, 0)


def test_project_delete_waits_for_concurrent_shift_creation(
    client, jwt_token_admin, payload, db_session, monkeypatch
):
    """Creation holds the specification lock: a concurrent soft delete must wait."""
    original = ShiftReportsManager._lock_available_places
    locked, release = threading.Event(), threading.Event()

    def holding(self, session, project_id, place_ids):
        result = original(self, session, project_id, place_ids)
        locked.set()
        release.wait(5)
        return result

    monkeypatch.setattr(ShiftReportsManager, "_lock_available_places", holding)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(post, client, jwt_token_admin, _single(payload), None, "/shift_reports/add")
        assert locked.wait(5)
        with pytest.raises(OperationalError, match="lock"), db_session.get_bind().begin() as connection:
            connection.execute(text("SET LOCAL lock_timeout = '200ms'"))
            connection.execute(
                text("UPDATE projects SET deleted = true WHERE project_id = :id"),
                {"id": payload["project"]},
            )
        release.set()
        assert future.result().status_code == 200
