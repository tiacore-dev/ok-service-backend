"""Work price consistency, stage 1 (real PostgreSQL).

Duplicate active (work, grade) prices are rejected on write, existing ones stay
editable, and payroll never picks one of several conflicting active prices.
See docs/work-price-consistency.md.
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.database.managers import works_managers
from app.domain.work_prices import PriceResolution, resolve_work_price


def _h(token):
    return {"Authorization": f"Bearer {token}"}


def _prices(db_session, work_id):
    from app.database.models import WorkPrices

    db_session.expire_all()
    return sorted(
        (row.category, row.price, row.deleted)
        for row in db_session.query(WorkPrices).filter_by(work=UUID(str(work_id)))
    )


@pytest.fixture
def new_work(db_session, seed_user):
    from app.database.models import Works

    def make():
        work = Works(work_id=uuid4(), name=f"W {uuid4().hex[:6]}", created_by=UUID(seed_user["user_id"]))
        db_session.add(work)
        db_session.commit()
        return str(work.work_id)

    return make


@pytest.fixture
def put_price(db_session, seed_user):
    """Insert directly: reproduces legacy duplicates the API now refuses."""
    from app.database.models import WorkPrices

    def put(work, category, price, deleted=False):
        row = WorkPrices(work=UUID(str(work)), category=category, price=price,
                         created_by=UUID(seed_user["user_id"]), deleted=deleted)
        db_session.add(row)
        db_session.commit()
        return str(row.work_price_id)

    return put


def _add(client, token, work, category=1, price=100):
    return client.post("/work_prices/add", json={"work": work, "category": category, "price": price},
                       headers=_h(token))


def _edit(client, token, price_id, body):
    return client.patch(f"/work_prices/{price_id}/edit", json=body, headers=_h(token))


# --- resolution (pure) ---------------------------------------------------------

@pytest.mark.parametrize(("prices", "status", "price"), [
    ([], PriceResolution.MISSING, None),
    ([Decimal("12.5")], PriceResolution.AMOUNT, Decimal("12.5")),
    ([Decimal(7), Decimal("7.00")], PriceResolution.AMOUNT, Decimal(7)),
    ([Decimal(0)], PriceResolution.AMOUNT, Decimal(0)),
    ([Decimal(-1)], PriceResolution.UNAVAILABLE, Decimal(-1)),
    ([Decimal(-1), Decimal(-1)], PriceResolution.UNAVAILABLE, Decimal(-1)),
    ([Decimal(0), Decimal(3048)], PriceResolution.CONFLICT, None),
    ([Decimal(50), Decimal(-1)], PriceResolution.CONFLICT, None),
])
def test_resolve_work_price(prices, status, price):
    resolved = resolve_work_price(prices)

    assert (resolved.status, resolved.price) == (status, price)


# --- writes ----------------------------------------------------------------------

def test_duplicate_creation_is_rejected(client, jwt_token, db_session, new_work):
    work = new_work()
    assert _add(client, jwt_token, work).status_code == 200

    response = _add(client, jwt_token, work, price=200)

    assert response.status_code == 409
    assert _prices(db_session, work) == [(1, Decimal(100), False)]
    assert _add(client, jwt_token, work, category=2).status_code == 200


def test_creation_next_to_a_deleted_price_is_allowed(client, jwt_token, db_session, new_work, put_price):
    work = new_work()
    put_price(work, 1, 50, deleted=True)

    assert _add(client, jwt_token, work).status_code == 200
    assert _prices(db_session, work) == [(1, Decimal(50), True), (1, Decimal(100), False)]


def _first_holds_lock(monkeypatch, first, second):
    original = works_managers.lock_works
    locked, release = threading.Event(), threading.Event()

    def holding(session, work_ids):
        original(session, work_ids)
        if not locked.is_set():
            locked.set()
            release.wait(5)

    monkeypatch.setattr(works_managers, "lock_works", holding)
    with ThreadPoolExecutor(2) as pool:
        first_future = pool.submit(first)
        assert locked.wait(5)
        second_future = pool.submit(second)
        time.sleep(0.3)
        assert not second_future.done(), "second write must wait for the work lock"
        release.set()
        return first_future.result(10).status_code, second_future.result(10).status_code


def test_concurrent_duplicate_creation(client, jwt_token, db_session, new_work, monkeypatch):
    work = new_work()

    statuses = _first_holds_lock(
        monkeypatch,
        lambda: _add(client, jwt_token, work, price=100),
        lambda: _add(client, jwt_token, work, price=200),
    )

    assert statuses == (200, 409)
    assert _prices(db_session, work) == [(1, Decimal(100), False)]


def test_concurrent_moves_into_one_pair(client, jwt_token, db_session, new_work, put_price, monkeypatch):
    w1, w2, target = new_work(), new_work(), new_work()
    p1, p2 = put_price(w1, 1, 10), put_price(w2, 1, 20)

    statuses = _first_holds_lock(
        monkeypatch,
        lambda: _edit(client, jwt_token, p1, {"work": target}),
        lambda: _edit(client, jwt_token, p2, {"work": target}),
    )

    assert statuses == (200, 409)
    assert _prices(db_session, target) == [(1, Decimal(10), False)]
    assert _prices(db_session, w2) == [(1, Decimal(20), False)]


def test_opposite_moves_do_not_deadlock(client, jwt_token, db_session, new_work, put_price, monkeypatch):
    w1, w2 = new_work(), new_work()
    p1, p2 = put_price(w1, 1, 10), put_price(w2, 2, 20)

    statuses = _first_holds_lock(
        monkeypatch,
        lambda: _edit(client, jwt_token, p1, {"work": w2}),
        lambda: _edit(client, jwt_token, p2, {"work": w1}),
    )

    assert statuses == (200, 200)
    assert _prices(db_session, w1) == [(2, Decimal(20), False)]
    assert _prices(db_session, w2) == [(1, Decimal(10), False)]


def test_moves_to_an_occupied_pair_are_rejected(client, jwt_token, db_session, new_work, put_price):
    w1, w2 = new_work(), new_work()
    occupied = put_price(w1, 1, 10)
    moving = put_price(w2, 2, 20)
    put_price(w2, 1, 30)

    assert _edit(client, jwt_token, moving, {"category": 1}).status_code == 409
    assert _edit(client, jwt_token, moving, {"work": w1, "category": 1}).status_code == 409
    assert _edit(client, jwt_token, occupied, {"work": w2}).status_code == 409
    assert _prices(db_session, w1) == [(1, Decimal(10), False)]
    assert _prices(db_session, w2) == [(1, Decimal(30), False), (2, Decimal(20), False)]
    # A free pair is fine.
    assert _edit(client, jwt_token, moving, {"category": 3}).status_code == 200


def test_restoration_conflicts(client, jwt_token, db_session, new_work, put_price):
    work = new_work()
    deleted = put_price(work, 1, 10, deleted=True)
    active = put_price(work, 1, 20)

    assert _edit(client, jwt_token, deleted, {"deleted": False}).status_code == 409
    assert _prices(db_session, work) == [(1, Decimal(10), True), (1, Decimal(20), False)]

    assert client.patch(f"/work_prices/{active}/delete/soft", headers=_h(jwt_token)).status_code == 200
    assert _edit(client, jwt_token, deleted, {"deleted": False}).status_code == 200
    assert _prices(db_session, work) == [(1, Decimal(10), False), (1, Decimal(20), True)]


def test_existing_duplicates_stay_editable(client, jwt_token, db_session, new_work, put_price):
    work = new_work()
    zero, high = put_price(work, 1, 0), put_price(work, 1, 3048)

    # Same set of amounts or fewer: allowed. A third amount: rejected.
    assert _edit(client, jwt_token, high, {"price": 3100}).status_code == 200
    assert _edit(client, jwt_token, zero, {"price": 3100}).status_code == 200
    assert _edit(client, jwt_token, zero, {"price": 3200}).status_code == 409
    assert _prices(db_session, work) == [(1, Decimal(3100), False), (1, Decimal(3100), False)]


def test_identical_duplicates_cannot_become_conflicting(client, jwt_token, db_session, new_work, put_price):
    work = new_work()
    first = put_price(work, 1, 7)
    put_price(work, 1, 7)

    assert _edit(client, jwt_token, first, {"price": 8}).status_code == 409
    assert _edit(client, jwt_token, first, {"price": 7}).status_code == 200
    assert _prices(db_session, work) == [(1, Decimal(7), False), (1, Decimal(7), False)]


def test_existing_duplicates_can_be_deactivated_or_moved_out(client, jwt_token, db_session, new_work, put_price):
    work, free = new_work(), new_work()
    a, b, c = put_price(work, 1, 0), put_price(work, 1, 3048), put_price(work, 1, 3048)

    assert client.patch(f"/work_prices/{a}/delete/soft", headers=_h(jwt_token)).status_code == 200
    assert _edit(client, jwt_token, b, {"deleted": True}).status_code == 200
    assert _edit(client, jwt_token, c, {"work": free}).status_code == 200
    assert _prices(db_session, work) == [(1, Decimal(0), True), (1, Decimal(3048), True)]
    assert _prices(db_session, free) == [(1, Decimal(3048), False)]
    assert client.delete(f"/work_prices/{a}/delete/hard", headers=_h(jwt_token)).status_code == 200


def test_duplicate_can_move_to_a_free_pair(client, jwt_token, db_session, new_work, put_price):
    work = new_work()
    put_price(work, 1, 0)
    dup = put_price(work, 1, 3048)

    assert _edit(client, jwt_token, dup, {"category": 2}).status_code == 200
    assert _prices(db_session, work) == [(1, Decimal(0), False), (2, Decimal(3048), False)]


# --- payroll -----------------------------------------------------------------------

@pytest.fixture
def shift(db_session, seed_shift_report, seed_user, new_work):
    """A shift of a grade-0 performer and a project work for a fresh work."""
    from app.database.managers.projects_managers import ProjectWorksManager

    work = new_work()
    project_work = ProjectWorksManager(session=db_session).add(
        project=UUID(seed_shift_report["project"]), work=UUID(work), quantity=10,
        created_by=UUID(seed_user["user_id"]),
    )
    db_session.commit()
    return SimpleNamespace(id=seed_shift_report["shift_report_id"], work=work,
                           project_work=str(project_work["project_work_id"]))


def _add_detail(client, token, shift, quantity=2):
    return client.post("/shift_report_details/add", json={
        "shift_report": shift.id, "project_work": shift.project_work,
        "work": shift.work, "quantity": quantity,
    }, headers=_h(token))


def _detail(db_session, detail_id):
    from app.database.models import ShiftReportDetails

    db_session.expire_all()
    detail = db_session.get(ShiftReportDetails, UUID(str(detail_id)))
    return detail.quantity, detail.summ


@pytest.mark.parametrize(("rows", "summ"), [
    ([(10, False)], Decimal("20.00")),
    ([(10, False), (10, False)], Decimal("20.00")),  # identical duplicates
    ([(10, False), (999, True)], Decimal("20.00")),  # deleted row never counts
    ([(999, True)], Decimal("0.00")),  # only deleted: missing, unchanged rule (0)
    ([(0, False)], Decimal("0.00")),  # explicit zero
])
def test_detail_pricing(client, jwt_token, db_session, shift, put_price, rows, summ):
    for value, deleted in rows:
        put_price(shift.work, 0, value, deleted=deleted)

    response = _add_detail(client, jwt_token, shift)

    assert response.status_code == 200
    assert _detail(db_session, response.json["shift_report_detail_id"])[1] == summ


def test_unavailable_price_is_still_rejected(client, jwt_token, shift, put_price):
    put_price(shift.work, 0, -1)

    response = _add_detail(client, jwt_token, shift)

    assert response.status_code == 409
    assert response.json["code"] == "WORK_UNAVAILABLE_FOR_PERFORMER_CATEGORY"


def test_conflicting_prices_reject_new_detail(client, jwt_token, db_session, shift, put_price):
    from app.database.models import ShiftReportDetails

    put_price(shift.work, 0, 0)
    put_price(shift.work, 0, 3048)

    response = _add_detail(client, jwt_token, shift)

    assert response.status_code == 409
    assert "Конфликт цен" in response.json["msg"]
    assert db_session.query(ShiftReportDetails).count() == 0


def test_conflicting_prices_roll_back_detail_edit(client, jwt_token, db_session, shift, put_price):
    put_price(shift.work, 0, 10)
    detail_id = _add_detail(client, jwt_token, shift).json["shift_report_detail_id"]
    put_price(shift.work, 0, 3048)  # conflict appears after the detail was priced

    response = client.patch(f"/shift_report_details/{detail_id}/edit", json={"quantity": 5},
                            headers=_h(jwt_token))

    assert response.status_code == 409
    assert _detail(db_session, detail_id) == (Decimal(2), Decimal("20.00"))


def test_conflicting_prices_roll_back_shift_flag_change(client, jwt_token, db_session, shift, put_price):
    from app.database.models import ShiftReports

    put_price(shift.work, 0, 10)
    detail_id = _add_detail(client, jwt_token, shift).json["shift_report_detail_id"]
    put_price(shift.work, 0, 3048)

    response = client.patch(f"/shift_reports/{shift.id}/edit", json={"night_shift": True},
                            headers=_h(jwt_token))

    assert response.status_code == 409
    assert _detail(db_session, detail_id) == (Decimal(2), Decimal("20.00"))
    assert db_session.get(ShiftReports, UUID(shift.id)).night_shift is False


def test_conflicting_prices_roll_back_shift_creation(client, jwt_token, db_session, shift, seed_user, put_price):
    from app.database.models import ShiftReports

    put_price(shift.work, 0, 0)
    put_price(shift.work, 0, 3048)
    before = db_session.query(ShiftReports).count()

    response = client.post("/shift_reports/add", json={
        "user": seed_user["user_id"], "date": 20240105, "project": str(
            db_session.get(ShiftReports, UUID(shift.id)).project),
        "details": [{"work": shift.work, "quantity": 1, "project_work": shift.project_work}],
    }, headers=_h(jwt_token))

    assert response.status_code == 409
    db_session.expire_all()
    assert db_session.query(ShiftReports).count() == before


# --- print templates ----------------------------------------------------------------

def test_template_work_prices_skip_deleted_rows_and_keep_duplicates():
    from app.adapters.template_generation.data_repository import work_data

    def row(category, price, deleted):
        return SimpleNamespace(work_price_id=uuid4(), category=category, price=price, deleted=deleted)

    work = SimpleNamespace(work_id=uuid4(), name="W", work_category=None, measurement_unit_ref=None,
                           work_price=[row(1, 10, False), row(1, 99, True), row(1, 3048, False)])

    assert sorted(item["price"] for item in work_data(work)["work_prices"]) == [10, 3048]
