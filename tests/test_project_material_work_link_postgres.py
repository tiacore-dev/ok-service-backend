"""OK-176: project material -> project work link survives edits; linked work
cannot be deleted. Runs against TEST_DATABASE_URL (PostgreSQL)."""

import threading
import time
from uuid import UUID, uuid4

import pytest


@pytest.fixture
def headers(jwt_token):
    return {"Authorization": f"Bearer {jwt_token}"}


@pytest.fixture
def make_work(db_session, seed_work, seed_user):
    from app.database.models import ProjectWorks

    def make(project_id):
        record = ProjectWorks(
            project_work_id=uuid4(),
            work=UUID(seed_work["work_id"]),
            project=UUID(project_id),
            quantity=1,
            created_by=seed_user["user_id"],
            signed=False,
        )
        db_session.add(record)
        db_session.commit()
        return str(record.project_work_id)

    return make


@pytest.fixture
def other_project(db_session, seed_project, seed_user):
    from app.database.models import Projects

    project = Projects(
        name="Other",
        object=UUID(seed_project["object"]),
        created_by=seed_user["user_id"],
        status="in_progress",
    )
    db_session.add(project)
    db_session.commit()
    return str(project.project_id)


@pytest.fixture
def add_material(client, headers, seed_project, seed_material):
    def add(**extra):
        payload = {
            "project": seed_project["project_id"],
            "material": seed_material["material_id"],
            "project_material_name": "Pipe",
            "quantity": 2,
            "price": 3,
            **extra,
        }
        return client.post("/project_materials/add", json=payload, headers=headers)

    return add


def _view(client, headers, material_id):
    response = client.get(f"/project_materials/{material_id}/view", headers=headers)
    assert response.status_code == 200
    return response.json["project_material"]


def _edit(client, headers, material_id, payload):
    return client.patch(
        f"/project_materials/{material_id}/edit", json=payload, headers=headers
    )


def _listed(client, headers, material_id):
    response = client.get("/project_materials/all", headers=headers)
    return next(
        item
        for item in response.json["project_materials"]
        if item["project_material_id"] == material_id
    )


def test_create_with_and_without_link(
    client, headers, add_material, make_work, seed_project
):
    work_id = make_work(seed_project["project_id"])
    linked = add_material(project_work=work_id).json["project_material_id"]
    unlinked = add_material().json["project_material_id"]
    explicit_null = add_material(project_work=None).json["project_material_id"]
    assert _view(client, headers, linked)["project_work"] == work_id
    assert _view(client, headers, unlinked)["project_work"] is None
    assert _view(client, headers, explicit_null)["project_work"] is None


@pytest.mark.parametrize(
    "payload",
    [{"price": 9}, {"quantity": 5}, {"project_material_name": "New"}, {"price": None}],
)
def test_unrelated_edit_keeps_link(
    client, headers, add_material, make_work, seed_project, payload
):
    work_id = make_work(seed_project["project_id"])
    material_id = add_material(project_work=work_id).json["project_material_id"]
    assert _edit(client, headers, material_id, payload).status_code == 200
    assert _view(client, headers, material_id)["project_work"] == work_id
    assert _listed(client, headers, material_id)["project_work"] == work_id


def test_assign_replace_and_clear_link(
    client, headers, add_material, make_work, seed_project
):
    first = make_work(seed_project["project_id"])
    second = make_work(seed_project["project_id"])
    material_id = add_material().json["project_material_id"]
    for expected in (first, second, None):
        response = _edit(client, headers, material_id, {"project_work": expected})
        assert response.status_code == 200
        assert _view(client, headers, material_id)["project_work"] == expected
        assert _listed(client, headers, material_id)["project_work"] == expected


def test_work_of_another_specification_is_rejected(
    client, headers, add_material, make_work, seed_project, other_project, db_session
):
    from app.database.models import ProjectMaterials

    foreign = make_work(other_project)
    response = add_material(project_work=foreign)
    assert response.status_code == 400
    assert "another specification" in response.json["msg"]
    assert db_session.query(ProjectMaterials).count() == 0

    own = make_work(seed_project["project_id"])
    material_id = add_material(project_work=own).json["project_material_id"]
    response = _edit(client, headers, material_id, {"project_work": foreign})
    assert response.status_code == 400
    assert _view(client, headers, material_id)["project_work"] == own

    # Moving the material to another spec with the old link is rejected too.
    response = _edit(client, headers, material_id, {"project": other_project})
    assert response.status_code == 400
    assert _view(client, headers, material_id)["project"] == seed_project["project_id"]


def test_editing_work_fields_keeps_material_links(
    client, headers, add_material, make_work, seed_project
):
    work_id = make_work(seed_project["project_id"])
    material_id = add_material(project_work=work_id).json["project_material_id"]
    for payload in (
        {"price": 7},
        {"project_work_name": "Renamed"},
        {"quantity": 4},
        {"signed": True},
    ):
        response = client.patch(
            f"/project_works/{work_id}/edit", json=payload, headers=headers
        )
        assert response.status_code == 200, payload
        record = _view(client, headers, material_id)
        assert record["project_work"] == work_id, payload
        assert record["quantity"] == 2.0, payload
        assert record["price"] == 3.0, payload


def test_delete_linked_work_returns_409_then_succeeds_after_unlink(
    client, headers, add_material, make_work, seed_project, db_session
):
    from app.database.models import ProjectMaterials, ProjectWorks

    work_id = make_work(seed_project["project_id"])
    material_id = add_material(project_work=work_id).json["project_material_id"]

    response = client.delete(f"/project_works/{work_id}/delete/hard", headers=headers)
    assert response.status_code == 409
    assert "Unlink them" in response.json["msg"]
    db_session.expire_all()
    assert db_session.get(ProjectWorks, UUID(work_id)) is not None
    assert str(db_session.get(ProjectMaterials, UUID(material_id)).project_work) == work_id

    assert _edit(client, headers, material_id, {"project_work": None}).status_code == 200
    response = client.delete(f"/project_works/{work_id}/delete/hard", headers=headers)
    assert response.status_code == 200
    db_session.expire_all()
    assert db_session.get(ProjectWorks, UUID(work_id)) is None
    assert db_session.get(ProjectMaterials, UUID(material_id)).project_work is None


def test_soft_delete_keeps_link(client, headers, add_material, make_work, seed_project):
    work_id = make_work(seed_project["project_id"])
    material_id = add_material(project_work=work_id).json["project_material_id"]
    response = client.patch(f"/project_works/{work_id}/delete/soft", headers=headers)
    assert response.status_code == 200
    assert _view(client, headers, material_id)["project_work"] == work_id


def _run_blocked(target):
    """Run target in a thread; return (thread, outcome) once it is waiting."""
    outcome = {}

    def run():
        from app.database.db_globals import Session

        try:
            outcome["result"] = target()
        except Exception as error:  # noqa: BLE001 - the test inspects it
            outcome["error"] = error
        finally:
            Session.remove()

    thread = threading.Thread(target=run)
    thread.start()
    time.sleep(0.5)
    assert thread.is_alive(), outcome  # blocked on the row lock
    return thread, outcome


def _material_kwargs(seed_project, seed_material, seed_user, work_id):
    return {
        "project_material_id": uuid4(),
        "project": UUID(seed_project["project_id"]),
        "material": UUID(seed_material["material_id"]),
        "quantity": 1,
        "created_by": UUID(seed_user["user_id"]),
        "project_work": UUID(work_id),
    }


def test_link_waits_for_concurrent_delete_and_is_rejected(
    make_work, seed_project, seed_material, seed_user, db_session
):
    from sqlalchemy.orm import Session as OrmSession

    from app.database.db_globals import engine
    from app.database.managers.materials_manager import ProjectMaterialsManager
    from app.database.managers.projects_managers import ProjectWorksManager
    from app.database.models import ProjectMaterials
    from app.domain.project_materials import ProjectMaterialValidationError

    work_id = make_work(seed_project["project_id"])
    with OrmSession(bind=engine) as deleter:
        assert ProjectWorksManager(session=deleter).delete(UUID(work_id))
        thread, outcome = _run_blocked(
            lambda: ProjectMaterialsManager().add(
                **_material_kwargs(seed_project, seed_material, seed_user, work_id)
            )
        )
        deleter.commit()
    thread.join(5)
    assert isinstance(outcome.get("error"), ProjectMaterialValidationError)
    assert db_session.query(ProjectMaterials).count() == 0


def test_delete_waits_for_concurrent_link_and_is_rejected(
    make_work, seed_project, seed_material, seed_user, db_session
):
    from sqlalchemy.orm import Session as OrmSession

    from app.database.db_globals import engine
    from app.database.managers.materials_manager import ProjectMaterialsManager
    from app.database.managers.projects_managers import ProjectWorksManager
    from app.database.models import ProjectMaterials, ProjectWorks
    from app.domain.project_works import ProjectWorkInUseError

    work_id = make_work(seed_project["project_id"])
    with OrmSession(bind=engine) as linker:
        ProjectMaterialsManager(session=linker).add(
            **_material_kwargs(seed_project, seed_material, seed_user, work_id)
        )
        thread, outcome = _run_blocked(
            lambda: ProjectWorksManager().delete(UUID(work_id))
        )
        linker.commit()
    thread.join(5)
    assert isinstance(outcome.get("error"), ProjectWorkInUseError)
    db_session.expire_all()
    assert db_session.get(ProjectWorks, UUID(work_id)) is not None
    assert db_session.query(ProjectMaterials).count() == 1


def _wait_for_lock_wait(timeout=5.0):
    """Poll until some backend waits on a row lock (no fixed sleep)."""
    from sqlalchemy import text

    from app.database.db_globals import engine

    deadline = time.monotonic() + timeout
    with engine.connect() as probe:
        while time.monotonic() < deadline:
            waiting = probe.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE datname = current_database() AND wait_event_type = 'Lock'"
                )
            ).scalar()
            if waiting:
                return
            time.sleep(0.02)
    raise AssertionError("no backend started waiting on a lock")


def test_material_project_edit_does_not_deadlock_with_work_material_sync(
    make_work, other_project, seed_project, seed_material, seed_user, db_session
):
    """Work edit locks work -> materials; material edit must not lock material -> work."""
    from sqlalchemy import select
    from sqlalchemy.orm import Session as OrmSession

    from app.database.db_globals import engine
    from app.database.managers.materials_manager import ProjectMaterialsManager
    from app.database.managers.projects_managers import ProjectWorksManager
    from app.database.models import ProjectMaterials, ProjectWorks
    from app.domain.project_materials import ProjectMaterialValidationError

    work_id = make_work(seed_project["project_id"])
    kwargs = _material_kwargs(seed_project, seed_material, seed_user, work_id)
    ProjectMaterialsManager().add(**kwargs)
    material_id = kwargs["project_material_id"]

    with OrmSession(bind=engine) as editor:
        # First statement of ProjectMaterialsManager.update: the material row lock.
        editor.execute(
            select(ProjectMaterials)
            .where(ProjectMaterials.project_material_id == material_id)
            .with_for_update()
        )
        outcome = {}

        def edit_work():
            from app.database.db_globals import Session

            try:
                outcome["result"] = ProjectWorksManager().update(UUID(work_id), quantity=5)
            except Exception as error:  # noqa: BLE001 - the test inspects it
                outcome["error"] = error
            finally:
                Session.remove()

        thread = threading.Thread(target=edit_work)
        thread.start()
        _wait_for_lock_wait()  # work row locked, waiting for the material row
        with pytest.raises(ProjectMaterialValidationError):
            ProjectMaterialsManager(session=editor).update(
                material_id,
                project=UUID(other_project),
                project_work=UUID(work_id),
            )
        editor.rollback()
    thread.join(10)
    assert not thread.is_alive()
    assert "error" not in outcome, outcome
    db_session.expire_all()
    assert db_session.get(ProjectWorks, UUID(work_id)).quantity == 5
