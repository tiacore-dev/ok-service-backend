"""OK-164: concurrent category writes are serialized by the tree lock (real PostgreSQL).

The first operation is paused right after it takes the advisory lock; the test
then proves the second operation is blocked, releases the first and checks the
second one re-validated against the committed state.
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

from app.database.managers import materials_manager
from app.database.models import MaterialCategories, Materials
from tests.test_material_categories import (
    _h,
    add_category,
    add_material,
    delete_category,
    edit_category,
    edit_material,
)


def _first_holds_lock(monkeypatch, first, second):
    original = materials_manager.lock_material_category_tree
    locked, release = threading.Event(), threading.Event()

    def holding(session):
        original(session)
        if not locked.is_set():
            locked.set()
            release.wait(5)

    monkeypatch.setattr(materials_manager, "lock_material_category_tree", holding)
    with ThreadPoolExecutor(2) as pool:
        first_future = pool.submit(first)
        assert locked.wait(5)
        second_future = pool.submit(second)
        time.sleep(0.3)
        assert not second_future.done(), "second operation must wait for the lock"
        release.set()
        return first_future.result(10).status_code, second_future.result(10).status_code


def test_opposing_moves_cannot_create_cycle(client, jwt_token, db_session, monkeypatch):
    a = add_category(client, jwt_token, "A")
    b = add_category(client, jwt_token, "B")

    statuses = _first_holds_lock(
        monkeypatch,
        lambda: edit_category(client, jwt_token, a, {"parent_id": b}),
        lambda: edit_category(client, jwt_token, b, {"parent_id": a}),
    )

    assert statuses == (200, 400)
    db_session.expire_all()
    assert db_session.get(MaterialCategories, UUID(a)).parent_id == UUID(b)
    assert db_session.get(MaterialCategories, UUID(b)).parent_id is None


def test_delete_then_concurrent_assignment(client, jwt_token, db_session, monkeypatch):
    category = add_category(client, jwt_token, "Target")
    material = add_material(client, jwt_token, "Pipe")

    statuses = _first_holds_lock(
        monkeypatch,
        lambda: delete_category(client, jwt_token, category, "hard"),
        lambda: edit_material(client, jwt_token, material, {"category_id": category}),
    )

    assert statuses == (200, 400)
    db_session.expire_all()
    assert db_session.get(Materials, UUID(material)).category_id is None


def test_assignment_then_concurrent_delete(client, jwt_token, db_session, monkeypatch):
    category = add_category(client, jwt_token, "Target")
    material = add_material(client, jwt_token, "Pipe")

    statuses = _first_holds_lock(
        monkeypatch,
        lambda: edit_material(client, jwt_token, material, {"category_id": category}),
        lambda: delete_category(client, jwt_token, category, "soft"),
    )

    assert statuses == (200, 409)
    db_session.expire_all()
    assert db_session.get(MaterialCategories, UUID(category)).deleted is False
    assert db_session.get(Materials, UUID(material)).category_id == UUID(category)


def test_soft_delete_then_concurrent_child_creation(client, jwt_token, db_session, monkeypatch):
    category = add_category(client, jwt_token, "Target")

    def create_child():
        return client.post(
            "/material_categories/add",
            json={"name": "Child", "parent_id": category},
            headers=_h(jwt_token),
        )

    statuses = _first_holds_lock(
        monkeypatch, lambda: delete_category(client, jwt_token, category, "soft"), create_child
    )

    assert statuses == (200, 400)
    assert db_session.query(MaterialCategories).filter_by(name="Child").count() == 0


def test_child_creation_then_concurrent_delete(client, jwt_token, db_session, monkeypatch):
    category = add_category(client, jwt_token, "Target")

    def create_child():
        return client.post(
            "/material_categories/add",
            json={"name": "Child", "parent_id": category},
            headers=_h(jwt_token),
        )

    statuses = _first_holds_lock(
        monkeypatch, create_child, lambda: delete_category(client, jwt_token, category, "hard")
    )

    assert statuses == (200, 409)
    db_session.expire_all()
    assert db_session.get(MaterialCategories, UUID(category)) is not None
