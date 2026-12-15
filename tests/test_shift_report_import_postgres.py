"""OK-178/OK-180: POST /shift_reports/import on real PostgreSQL.

Fills an existing shift with works and their hand-entered consumption in one
transaction; only submitted materials are saved and later detail edits keep them.
"""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from app.adapters.statistics import (
    RedisProjectMaterialStatistics,
    RedisProjectWorkStatistics,
)
from app.database.managers.projects_managers import ProjectsManager
from app.database.models import (
    Materials,
    ProjectMaterials,
    Projects,
    ProjectWorks,
    ShiftReportDetails,
    ShiftReportMaterials,
    ShiftReports,
    WorkPrices,
)
from tests import test_allowances_postgres as ok161
from tests.test_allowances_postgres import auth, create, shift_payload, snapshots, summ

add_allowance = ok161.add_allowance
work_line = ok161.work_line

D = Decimal
URL = "/shift_reports/import"


@pytest.fixture
def make_shift(client, jwt_token_admin, seed_user, seed_project, work_line):
    def make(user=None, **extra):
        payload = shift_payload(user or seed_user, seed_project, work_line, details=[], **extra)
        response = create(client, jwt_token_admin, payload)
        assert response.status_code == 200, response.json
        return response.json["shift_report_id"]

    return make


@pytest.fixture
def shift_id(make_shift):
    return make_shift()


@pytest.fixture
def pw(work_line):
    """Project work of the shift specification (price 100 per unit, plan 100)."""
    return work_line["project_work"]


@pytest.fixture
def make_work(db_session, seed_work, seed_project, seed_admin):
    def make(project=None):
        row = ProjectWorks(
            project_work_id=uuid4(), project=UUID(project or seed_project["project_id"]),
            work=UUID(seed_work["work_id"]), quantity=100, created_by=UUID(seed_admin["user_id"]),
        )
        db_session.add(row)
        db_session.commit()
        return str(row.project_work_id)

    return make


@pytest.fixture
def make_material(db_session, seed_project, seed_admin, seed_measurement_units):
    def make(project_work, unit="м", project=None, material_id=None, quantity=10):
        if material_id is None:
            material = Materials(
                material_id=uuid4(), name=f"M-{uuid4().hex[:6]}",
                measurement_unit=UUID(seed_measurement_units[unit]["measurement_unit_id"]),
                created_by=seed_admin["user_id"], deleted=False,
            )
            db_session.add(material)
            db_session.flush()
            material_id = material.material_id
        row = ProjectMaterials(
            project_material_id=uuid4(), project=UUID(project or seed_project["project_id"]),
            material=UUID(str(material_id)), quantity=quantity,
            project_work=UUID(project_work) if project_work else None,
            created_by=UUID(seed_admin["user_id"]),
        )
        db_session.add(row)
        db_session.commit()
        return str(row.project_material_id)

    return make


@pytest.fixture
def other_project(db_session, seed_project, seed_admin):
    project = Projects(
        project_id=uuid4(), name="Other", object=UUID(seed_project["object"]),
        created_by=UUID(seed_admin["user_id"]), status="in_progress",
    )
    db_session.add(project)
    db_session.commit()
    return str(project.project_id)


def item(project_work, quantity=10, materials=()):
    return {
        "project_work": project_work, "quantity": quantity,
        "materials": [{"project_material": m, "quantity": q} for m, q in materials],
    }


def post(client, token, shift, *items, key=None, headers=None):
    headers = headers or auth(token)
    if key:
        headers["Idempotency-Key"] = key
    return client.post(URL, json={"shift_report": shift, "items": list(items)}, headers=headers)


def consumption(db_session, detail_id):
    db_session.expire_all()
    return sorted(
        (str(row.project_material), row.quantity)
        for row in db_session.query(ShiftReportMaterials).filter_by(shift_report_detail=UUID(detail_id))
    )


def counts(db_session):
    db_session.expire_all()
    return db_session.query(ShiftReportDetails).count(), db_session.query(ShiftReportMaterials).count()


def percentage_amount(db_session, shift):
    return [amount for _, type_, _, amount in snapshots(db_session, shift) if type_ == "percentage"]


# --- creation -----------------------------------------------------------------


def test_one_work_with_many_materials(client, jwt_token_admin, db_session, shift_id, pw, make_material, seed_work, seed_admin):
    m1, m2 = make_material(pw), make_material(pw)
    response = post(client, jwt_token_admin, shift_id, item(pw, 10, [(m1, 2.5), (m2, 7)]))
    assert response.status_code == 200, response.json
    assert response.json["shift_report_id"] == shift_id
    [result] = response.json["items"]
    assert len(result["shift_report_material_ids"]) == 2

    detail = db_session.get(ShiftReportDetails, UUID(result["shift_report_detail_id"]))
    assert (str(detail.work), str(detail.project_work), detail.quantity, detail.summ) == (
        seed_work["work_id"], pw, D("10.00"), D("1000.00"),
    )
    assert detail.manual_materials is True
    assert str(detail.created_by) == seed_admin["user_id"]
    assert consumption(db_session, result["shift_report_detail_id"]) == sorted([(m1, D("2.50")), (m2, D("7.00"))])
    rows = db_session.query(ShiftReportMaterials).all()
    # Response ids follow the order of submitted materials.
    by_id = {str(row.shift_report_material_id): str(row.project_material) for row in rows}
    assert [by_id[i] for i in result["shift_report_material_ids"]] == [m1, m2]
    assert all(str(row.created_by) == seed_admin["user_id"] for row in rows)


def test_multiple_works_each_with_own_materials(client, jwt_token_admin, db_session, shift_id, pw, make_work, make_material):
    pw2 = make_work()
    m1, m2, m3 = make_material(pw), make_material(pw2), make_material(pw2)
    response = post(client, jwt_token_admin, shift_id, item(pw, 1, [(m1, 1)]), item(pw2, 2, [(m2, 3), (m3, 4)]))
    assert response.status_code == 200, response.json
    first, second = response.json["items"]
    assert consumption(db_session, first["shift_report_detail_id"]) == [(m1, D("1.00"))]
    assert consumption(db_session, second["shift_report_detail_id"]) == sorted([(m2, D("3.00")), (m3, D("4.00"))])


def test_work_without_consumption(client, jwt_token_admin, db_session, shift_id, pw):
    body = {"shift_report": shift_id, "items": [{"project_work": pw, "quantity": 3}, item(pw, 4)]}
    response = client.post(URL, json=body, headers=auth(jwt_token_admin))
    assert response.status_code == 200, response.json
    assert [i["shift_report_material_ids"] for i in response.json["items"]] == [[], []]
    assert counts(db_session) == (2, 0)


def test_only_submitted_three_of_eight_saved_without_norms(
    client, jwt_token_admin, db_session, shift_id, pw, make_material, seed_material, seed_work_material_relation
):
    # The work has a norm and its material row exists: /details/add would auto-create it.
    norm_row = make_material(pw, material_id=seed_material["material_id"])
    available = [make_material(pw) for _ in range(7)] + [norm_row]
    chosen = available[:3]
    response = post(client, jwt_token_admin, shift_id, item(pw, 10, [(m, 1) for m in chosen]))
    assert response.status_code == 200, response.json
    detail_id = response.json["items"][0]["shift_report_detail_id"]
    assert [m for m, _ in consumption(db_session, detail_id)] == sorted(chosen)
    assert counts(db_session) == (1, 3)


def test_consumption_above_plan_and_independent_of_work_quantity(
    client, jwt_token_admin, db_session, shift_id, pw, make_material, seed_material, seed_work_material_relation
):
    row = make_material(pw, material_id=seed_material["material_id"], quantity=10)  # plan 10, norm 5.5
    response = post(client, jwt_token_admin, shift_id, item(pw, 150, [(row, 2200)]))  # work plan 100
    assert response.status_code == 200, response.json
    detail_id = response.json["items"][0]["shift_report_detail_id"]
    assert consumption(db_session, detail_id) == [(row, D("2200.00"))]  # not 150 * 5.5
    assert db_session.get(ShiftReportDetails, UUID(detail_id)).quantity == D("150.00")


def test_piece_unit_is_floored(client, jwt_token_admin, db_session, shift_id, pw, make_material):
    row = make_material(pw, unit="шт.")
    response = post(client, jwt_token_admin, shift_id, item(pw, 1, [(row, 2.7)]))
    assert response.status_code == 200, response.json
    assert consumption(db_session, response.json["items"][0]["shift_report_detail_id"]) == [(row, D("2.00"))]


# --- validation -----------------------------------------------------------------


@pytest.mark.parametrize(
    "case, message",
    [
        ("foreign_work", "project work belongs to another specification"),
        ("unknown_work", "project work not found"),
        ("foreign_material", "belongs to another specification"),
        ("other_work_material", "is not linked to the project work"),
        ("unlinked_material", "is not linked to the project work"),
        ("unknown_material", "not found"),
        ("duplicate_material", "project_material is repeated"),
    ],
)
def test_invalid_links_are_400_and_write_nothing(
    client, jwt_token_admin, db_session, shift_id, pw, make_work, make_material, other_project, case, message
):
    own = make_material(pw)
    items = {
        "foreign_work": lambda: item(make_work(other_project)),
        "unknown_work": lambda: item(str(uuid4())),
        "foreign_material": lambda: item(pw, materials=[(make_material(make_work(other_project), project=other_project), 1)]),
        "other_work_material": lambda: item(pw, materials=[(make_material(make_work()), 1)]),
        "unlinked_material": lambda: item(pw, materials=[(make_material(None), 1)]),
        "unknown_material": lambda: item(pw, materials=[(str(uuid4()), 1)]),
        "duplicate_material": lambda: item(pw, materials=[(own, 1), (own, 2)]),
    }
    # The bad item is second: the valid first one must not be saved either.
    response = post(client, jwt_token_admin, shift_id, item(pw, 1, [(own, 1)]), items[case]())
    assert response.status_code == 400, response.json
    assert message in response.json["msg"]
    assert response.json["msg"].startswith("items[1]")
    assert counts(db_session) == (0, 0)


@pytest.mark.parametrize(
    "make_body",
    [
        lambda sr, pw, pm: {"shift_report": sr, "items": []},
        lambda sr, pw, pm: {"shift_report": sr, "items": None},
        lambda sr, pw, pm: {"shift_report": sr},
        lambda sr, pw, pm: {"items": [{"project_work": pw, "quantity": 1}]},
        lambda sr, pw, pm: {"shift_report_id": sr, "items": [{"project_work": pw, "quantity": 1}]},
        lambda sr, pw, pm: {"shift_report": sr, "items": [{"project_work": "x", "quantity": 1}]},
        lambda sr, pw, pm: {"shift_report": sr, "items": [{"quantity": 1}]},
        lambda sr, pw, pm: {"shift_report": sr, "items": [{"project_work": pw, "quantity": 0}]},
        lambda sr, pw, pm: {"shift_report": sr, "items": [{"project_work": pw, "quantity": -10}]},
        lambda sr, pw, pm: {"shift_report": sr, "items": [{"project_work": pw, "quantity": 1, "work": pw}]},
        lambda sr, pw, pm: {"shift_report": sr, "items": [{"project_work": pw, "quantity": 1, "materials": [{"project_material": pm, "quantity": 0}]}]},
        lambda sr, pw, pm: {"shift_report": sr, "items": [{"project_work": pw, "quantity": 1, "materials": [{"project_material": pm, "quantity": -1}]}]},
        lambda sr, pw, pm: {"shift_report": sr, "items": [{"project_work": pw, "quantity": 1, "materials": [{"material": pm, "quantity": 1}]}]},
    ],
)
def test_schema_errors_are_400(client, jwt_token_admin, db_session, shift_id, pw, make_material, make_body):
    response = client.post(URL, json=make_body(shift_id, pw, make_material(pw)), headers=auth(jwt_token_admin))
    assert response.status_code == 400, response.json
    assert counts(db_session) == (0, 0)


# --- transaction and payroll ----------------------------------------------------------


def test_failure_in_second_item_rolls_back_first_item_payroll_and_allowances(
    client, jwt_token_admin, db_session, make_shift, pw, make_material, add_allowance
):
    shift = make_shift(allowances=[add_allowance("A", value=25)])
    good = make_material(pw)
    pcs = make_material(pw, unit="шт.")
    assert post(client, jwt_token_admin, shift, item(pw, 10, [(good, 1)])).status_code == 200
    before = (counts(db_session), sorted(summ(db_session, shift)), percentage_amount(db_session, shift))
    assert before[2] == [D("250.00")]

    # 0.5 pieces floors to 0: fails while writing the second item, after the first was added.
    response = post(client, jwt_token_admin, shift, item(pw, 5, [(good, 1)]), item(pw, 5, [(pcs, 0.5)]))
    assert response.status_code == 400, response.json
    assert response.json["msg"].startswith("items[1]")
    assert (counts(db_session), sorted(summ(db_session, shift)), percentage_amount(db_session, shift)) == before


def test_final_payroll_and_allowances(client, jwt_token_admin, db_session, make_shift, pw, add_allowance):
    shift = make_shift(allowances=[add_allowance("A", value=25), add_allowance("F", "fixed", 300)])
    assert post(client, jwt_token_admin, shift, item(pw, 6), item(pw, 4)).status_code == 200
    assert sorted(summ(db_session, shift)) == [D("400.00"), D("600.00")]
    assert [(t, a) for _, t, _, a in snapshots(db_session, shift)] == [
        ("percentage", D("250.00")), ("fixed", D("300.00")),
    ]


def test_statistics_refreshed_once_after_commit_and_consistent(
    client, jwt_token_admin, db_session, test_app, shift_id, pw, make_material, seed_project, monkeypatch
):
    assert client.patch(f"/shift_reports/{shift_id}/sign", headers=auth(jwt_token_admin)).status_code == 200
    row = make_material(pw)
    calls = []
    for cls in (RedisProjectWorkStatistics, RedisProjectMaterialStatistics):
        original = cls.recalculate_many
        monkeypatch.setattr(
            cls, "recalculate_many",
            lambda self, ids, _o=original, _c=cls: (calls.append((_c.__name__, set(ids))), _o(self, ids))[1],
        )
    # An admin may fill a signed shift, as PATCH /shift_reports/{id}/edit allows.
    response = post(client, jwt_token_admin, shift_id, item(pw, 10, [(row, 2200)]), item(pw, 5))
    assert response.status_code == 200, response.json
    project = UUID(seed_project["project_id"])
    assert sorted(calls) == [
        ("RedisProjectMaterialStatistics", {project}), ("RedisProjectWorkStatistics", {project}),
    ]
    redis = test_app.extensions["redis"]
    cached = RedisProjectMaterialStatistics(redis).get_project_material_stats(project)
    assert cached == ProjectsManager().get_project_material_stats(project)
    assert RedisProjectWorkStatistics(redis).get_project_stats(project) == ProjectsManager().get_project_stats(project)

    calls.clear()
    assert post(client, jwt_token_admin, shift_id, item(str(uuid4()))).status_code == 400
    assert calls == []


# --- shift editing rules ------------------------------------------------------------


def test_user_fills_own_unsigned_shift_only(client, jwt_token_user, jwt_token_admin, db_session, make_shift, shift_id, seed_leader, pw):
    assert post(client, jwt_token_user, shift_id, item(pw)).status_code == 200

    foreign = make_shift(user=seed_leader)
    response = post(client, jwt_token_user, foreign, item(pw))
    assert (response.status_code, response.json["msg"]) == (403, "User cannot edit not his shift report")

    assert client.patch(f"/shift_reports/{shift_id}/sign", headers=auth(jwt_token_admin)).status_code == 200
    response = post(client, jwt_token_user, shift_id, item(pw))
    assert (response.status_code, response.json["msg"]) == (403, "User cannot edit signed shift report")
    assert counts(db_session) == (1, 0)


def test_shift_linked_to_leave_unknown_shift_and_unavailable_work(
    client, jwt_token_admin, db_session, shift_id, pw, seed_leave, seed_work
):
    assert post(client, jwt_token_admin, str(uuid4()), item(pw)).status_code == 404

    db_session.query(WorkPrices).update({"price": -1})
    db_session.commit()
    response = post(client, jwt_token_admin, shift_id, item(pw))
    assert response.status_code == 409
    assert response.json["work_ids"] == [seed_work["work_id"]]

    db_session.get(ShiftReports, UUID(shift_id)).leave_id = UUID(seed_leave["leave_id"])
    db_session.commit()
    response = post(client, jwt_token_admin, shift_id, item(pw))
    assert (response.status_code, response.json["msg"]) == (409, "Shift report linked to leave cannot be changed")
    assert counts(db_session) == (0, 0)


def test_deleted_shift_rejects_new_import_but_replay_still_succeeds(client, jwt_token_admin, db_session, shift_id, pw):
    first = post(client, jwt_token_admin, shift_id, item(pw, 1), key="before-delete")
    assert first.status_code == 200, first.json
    db_session.get(ShiftReports, UUID(shift_id)).deleted = True
    db_session.commit()

    replay = post(client, jwt_token_admin, shift_id, item(pw, 1), key="before-delete")
    assert (replay.status_code, replay.json) == (200, first.json)
    response = post(client, jwt_token_admin, shift_id, item(pw, 2))
    assert (response.status_code, response.json["msg"]) == (409, "Deleted shift report cannot be changed")
    assert counts(db_session) == (1, 0)


@pytest.fixture
def led_shift(db_session, shift_id, seed_project, seed_leader):
    """Shift of seed_user on seed_project, now led by seed_leader."""
    set_leader(db_session, seed_project, seed_leader)
    return shift_id


def set_leader(db_session, project, leader):
    db_session.query(Projects).filter_by(project_id=UUID(project["project_id"])).update(
        {"project_leader": UUID(leader["user_id"])}
    )
    db_session.commit()


@pytest.mark.parametrize("token, status", [
    ("jwt_token_admin", 200),
    ("jwt_token_manager", 200),
    ("jwt_token_leader", 200),
    ("jwt_token_other_leader", 403),
    ("jwt_token_user", 200),  # shift owner; a foreign shift is covered above
])
def test_import_roles_and_specification_ownership(client, request, db_session, led_shift, pw, token, status):
    response = post(client, request.getfixturevalue(token), led_shift, item(pw))
    assert response.status_code == status, response.json
    assert counts(db_session) == ((1, 0) if status == 200 else (0, 0))


def test_replay_rechecks_current_project_leader(client, jwt_token_leader, db_session, led_shift, pw, seed_project, seed_other_leader):
    assert post(client, jwt_token_leader, led_shift, item(pw), key="pl-1").status_code == 200
    set_leader(db_session, seed_project, seed_other_leader)
    replay = post(client, jwt_token_leader, led_shift, item(pw), key="pl-1")
    assert (replay.status_code, replay.json["msg"]) == (403, "Project leader can import only into shifts of own specifications")
    assert counts(db_session) == (1, 0)


def test_leader_change_waits_for_running_import_and_is_checked_under_lock(db_session, led_shift, pw, seed_project, seed_leader, seed_other_leader):
    """FOR SHARE on the project: the ownership seen by the import cannot go stale."""
    import threading

    from sqlalchemy.orm import Session as OrmSession

    from app.database.db_globals import engine
    from app.database.managers.shift_reports_managers import ShiftReportsDetailsManager
    from app.domain.shift_reports import ShiftReportForbiddenError
    from app.use_cases.shift_reports.dto import ImportShiftWorkCommand
    from tests.test_project_material_work_link_postgres import _wait_for_lock_wait

    leader = UUID(seed_leader["user_id"])
    items = (ImportShiftWorkCommand(UUID(pw), D(1), ()),)

    def change_leader():
        with OrmSession(bind=engine) as other:
            other.query(Projects).filter_by(project_id=UUID(seed_project["project_id"])).update(
                {"project_leader": UUID(seed_other_leader["user_id"])}
            )
            other.commit()

    with OrmSession(bind=engine) as importer:
        ShiftReportsDetailsManager(session=importer).import_details(
            importer, UUID(led_shift), items, leader, allow_signed=True, project_leader=leader,
        )
        thread = threading.Thread(target=change_leader)
        thread.start()
        _wait_for_lock_wait()
        importer.commit()
    thread.join(10)
    assert counts(db_session) == (1, 0)

    # The change committed after the import; a later write sees it under the lock.
    with OrmSession(bind=engine) as importer, pytest.raises(ShiftReportForbiddenError):
        ShiftReportsDetailsManager(session=importer).import_details(
            importer, UUID(led_shift), items, leader, allow_signed=True, project_leader=leader,
        )


# --- idempotency and concurrency ----------------------------------------------------


def test_replay_returns_original_ids_and_writes_nothing(client, jwt_token_admin, db_session, shift_id, pw, make_work, make_material):
    pw2 = make_work()
    m1, m2, m3 = make_material(pw), make_material(pw2), make_material(pw2)
    items = (item(pw, 1, [(m1, 1)]), item(pw2, 2), item(pw2, 3, [(m2, 1), (m3, 2)]))
    first = post(client, jwt_token_admin, shift_id, *items, key="import-1")
    assert first.status_code == 200, first.json
    replay = post(client, jwt_token_admin, shift_id, *items, key="import-1")
    assert (replay.status_code, replay.json) == (200, first.json)
    assert counts(db_session) == (3, 3)

    other = post(client, jwt_token_admin, shift_id, item(pw, 9), key="import-1")
    assert (other.status_code, other.json["msg"]) == (409, "Idempotency-Key was already used with a different request")
    assert counts(db_session) == (3, 3)


def test_same_work_twice_without_key_is_two_lines_not_a_retry(client, jwt_token_admin, db_session, shift_id, pw):
    assert post(client, jwt_token_admin, shift_id, item(pw, 2)).status_code == 200
    assert post(client, jwt_token_admin, shift_id, item(pw, 2)).status_code == 200
    assert post(client, jwt_token_admin, shift_id, item(pw, 2), key="k2").status_code == 200
    assert counts(db_session) == (3, 0)


def test_concurrent_requests(client, jwt_token_admin, db_session, make_shift, pw, add_allowance):
    shift = make_shift(allowances=[add_allowance("A", value=10)])
    with ThreadPoolExecutor(4) as pool:
        same_key = [pool.submit(post, client, jwt_token_admin, shift, item(pw, 1), key="race") for _ in range(2)]
        no_key = [pool.submit(post, client, jwt_token_admin, shift, item(pw, 1)) for _ in range(2)]
        same_key = [f.result() for f in same_key]
        no_key = [f.result() for f in no_key]
    assert [r.status_code for r in same_key + no_key] == [200] * 4
    assert same_key[0].json == same_key[1].json
    # One keyed batch + two unkeyed; percentage allowance priced on the final base.
    assert counts(db_session) == (3, 0)
    assert percentage_amount(db_session, shift) == [D("30.00")]


def test_material_rebind_waits_for_running_import_then_is_rejected(db_session, shift_id, pw, make_work, make_material, seed_admin):
    """FOR KEY SHARE of the import blocks the FOR UPDATE of a material edit until commit."""
    import threading

    from sqlalchemy.orm import Session as OrmSession

    from app.database.db_globals import engine
    from app.database.managers.materials_manager import ProjectMaterialsManager
    from app.database.managers.shift_reports_managers import ShiftReportsDetailsManager
    from app.domain.project_materials import ProjectMaterialInUseError
    from app.use_cases.shift_reports.dto import (
        ImportShiftMaterialCommand,
        ImportShiftWorkCommand,
    )
    from tests.test_project_material_work_link_postgres import _wait_for_lock_wait

    material = make_material(pw)
    pw2 = make_work()
    outcome = {}

    def rebind():
        from app.database.db_globals import Session

        try:
            outcome["result"] = ProjectMaterialsManager().update(UUID(material), project_work=UUID(pw2))
        except Exception as error:  # noqa: BLE001 - the test inspects it
            outcome["error"] = error
        finally:
            Session.remove()

    with OrmSession(bind=engine) as importer:
        ShiftReportsDetailsManager(session=importer).import_details(
            importer, UUID(shift_id),
            (ImportShiftWorkCommand(UUID(pw), D(1), (ImportShiftMaterialCommand(UUID(material), D(1)),)),),
            UUID(seed_admin["user_id"]), allow_signed=True,
        )
        thread = threading.Thread(target=rebind)
        thread.start()
        _wait_for_lock_wait()
        importer.commit()
    thread.join(10)
    assert isinstance(outcome.get("error"), ProjectMaterialInUseError), outcome
    db_session.expire_all()
    assert str(db_session.get(ProjectMaterials, UUID(material)).project_work) == pw


# --- manual consumption lifecycle -----------------------------------------------------


@pytest.fixture
def imported(client, jwt_token_admin, db_session, make_shift, pw, make_material, seed_material, seed_work_material_relation, add_allowance):
    shift = make_shift(allowances=[add_allowance("A", value=25)])
    norm_row = make_material(pw, material_id=seed_material["material_id"])
    response = post(client, jwt_token_admin, shift, item(pw, 10, [(norm_row, 7)]))
    assert response.status_code == 200, response.json
    return shift, response.json["items"][0], norm_row


def test_quantity_edit_keeps_manual_consumption(client, jwt_token_admin, db_session, imported):
    shift, result, norm_row = imported
    detail_id = result["shift_report_detail_id"]
    response = client.patch(
        f"/shift_report_details/{detail_id}/edit", json={"quantity": 20}, headers=auth(jwt_token_admin)
    )
    assert response.status_code == 200, response.json
    assert consumption(db_session, detail_id) == [(norm_row, D("7.00"))]  # not 20 * 5.5
    assert [str(r.shift_report_material_id) for r in db_session.query(ShiftReportMaterials)] == result["shift_report_material_ids"]
    assert summ(db_session, shift) == [D("2000.00")]
    assert percentage_amount(db_session, shift) == [D("500.00")]


def test_project_work_change_with_manual_consumption_is_409(client, jwt_token_admin, db_session, imported, make_work):
    _, result, norm_row = imported
    detail_id = result["shift_report_detail_id"]
    response = client.patch(
        f"/shift_report_details/{detail_id}/edit", json={"project_work": make_work(), "quantity": 3},
        headers=auth(jwt_token_admin),
    )
    assert response.status_code == 409, response.json
    db_session.expire_all()
    assert db_session.get(ShiftReportDetails, UUID(detail_id)).quantity == D("10.00")
    assert consumption(db_session, detail_id) == [(norm_row, D("7.00"))]


def test_delete_removes_its_consumption_and_reprices(client, jwt_token_admin, db_session, imported):
    shift, result, _ = imported
    response = client.delete(
        f"/shift_report_details/{result['shift_report_detail_id']}/delete/hard", headers=auth(jwt_token_admin)
    )
    assert response.status_code == 200, response.json
    assert counts(db_session) == (0, 0)  # no orphaned consumption
    assert percentage_amount(db_session, shift) == [D("0.00")]


def test_material_added_later_by_crud_is_kept_on_edit(client, jwt_token_admin, db_session, imported, pw, make_material):
    shift, result, norm_row = imported
    detail_id = result["shift_report_detail_id"]
    extra = make_material(pw)
    response = client.post(
        "/shift_report_materials/add",
        json={"shift_report": shift, "shift_report_detail": detail_id, "project_material": extra, "quantity": 4},
        headers=auth(jwt_token_admin),
    )
    assert response.status_code == 200, response.json
    client.patch(f"/shift_report_details/{detail_id}/edit", json={"quantity": 1}, headers=auth(jwt_token_admin))
    assert consumption(db_session, detail_id) == sorted([(norm_row, D("7.00")), (extra, D("4.00"))])


# --- existing endpoints ------------------------------------------------------------------


def test_details_add_still_syncs_norms(
    client, jwt_token_admin, db_session, shift_id, pw, seed_work, make_material, seed_material, seed_work_material_relation
):
    norm_row = make_material(pw, material_id=seed_material["material_id"])
    body = {"shift_report": shift_id, "project_work": pw, "work": seed_work["work_id"], "quantity": 2}
    response = client.post("/shift_report_details/add", json=body, headers=auth(jwt_token_admin))
    assert response.status_code == 200, response.json
    detail_id = response.json["shift_report_detail_id"]
    assert db_session.get(ShiftReportDetails, UUID(detail_id)).manual_materials is False
    assert consumption(db_session, detail_id) == [(norm_row, D("11.00"))]
    client.patch(f"/shift_report_details/{detail_id}/edit", json={"quantity": 4}, headers=auth(jwt_token_admin))
    assert consumption(db_session, detail_id) == [(norm_row, D("22.00"))]

    many = client.post("/shift_report_details/add/many", json=[body, body], headers=auth(jwt_token_admin))
    assert many.status_code == 200 and len(many.json["shift_report_detail_ids"]) == 2


def test_api_key_needs_import_permission(client, db_session, shift_id, pw):
    from app.database.models import ApiKeys, KeyPermissionTypeRelations, PermissionTypes
    from app.domain.api_keys import hash_api_key
    from app.utils.api_key_permissions import (
        API_KEY_PERMISSIONS,
        set_api_key_permissions,
    )

    assert ("shift-reports-import", "POST /shift_reports/import") in API_KEY_PERMISSIONS
    set_api_key_permissions()
    raw_key = str(uuid4())
    key = ApiKeys(api_key_id=uuid4(), name="import-key", api_key_hashed=hash_api_key(raw_key))
    db_session.add(key)
    db_session.commit()
    assert post(client, None, shift_id, item(pw), headers={"API-Key": raw_key}).status_code == 403

    permission = db_session.query(PermissionTypes).filter_by(code="shift-reports-import").one()
    db_session.add(KeyPermissionTypeRelations(api_key_id=key.api_key_id, permission_type_id=permission.permission_type_id))
    db_session.commit()
    assert post(client, None, shift_id, item(pw), headers={"API-Key": raw_key}).status_code == 200


def test_swagger_contract(client):
    swagger = client.get("/swagger.json").json
    assert "post" in swagger["paths"]["/shift_reports/import"]
    model = swagger["definitions"]["ShiftReportImport"]
    assert set(model["required"]) == {"shift_report", "items"}
    assert model["properties"]["items"]["minItems"] == 1
    assert "measurement_unit" in swagger["definitions"]["ProjectMaterial"]["properties"]


# --- material selection data ----------------------------------------------------------------


def test_project_materials_of_a_work_expose_selection_fields(client, jwt_token_admin, pw, make_work, make_material, seed_project):
    rows = {make_material(pw, unit="шт."), make_material(pw)}
    make_material(make_work())
    response = client.get(
        "/project_materials/all", query_string={"project": seed_project["project_id"], "project_work": pw},
        headers=auth(jwt_token_admin),
    )
    assert response.status_code == 200, response.json
    listed = response.json["project_materials"]
    assert {row["project_material_id"] for row in listed} == rows
    assert {row["measurement_unit"] for row in listed} == {"шт.", "м"}
    assert all(row["material"] and row["material_name"].startswith("M-") and row["quantity"] == 10 for row in listed)
