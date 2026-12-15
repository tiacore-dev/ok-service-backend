import json
import os
from typing import cast
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token
from flask_restx import Api
from sqlalchemy import create_engine, text
from sqlalchemy.orm import scoped_session, sessionmaker

from app.adapters.projects import (
    SQLAlchemyProjectRepository,
    project_dict_to_entity,
    project_entity_to_response,
)
from app.database import db_globals
from app.database.db_setup import Base
from app.database.models import Objects, Projects, Roles, Users
from app.domain.projects import Project, ProjectStatus
from app.schemas.project_schemas import ProjectCreateSchema, ProjectEditSchema
from app.web.projects import routes


def test_project_schemas_expose_nullable_payroll_plan():
    assert "payroll_plan" in ProjectCreateSchema().fields

    data = cast(
        dict[str, object],
        ProjectEditSchema().load({"payroll_plan": 125000.50}),
    )

    assert data["payroll_plan"] == 125000.50
    cleared_data = cast(
        dict[str, object], ProjectEditSchema().load({"payroll_plan": None})
    )
    assert cleared_data["payroll_plan"] is None


def test_project_mapper_preserves_payroll_plan():
    project = project_dict_to_entity(
        {
            "project_id": str(uuid4()),
            "name": "Project",
            "object": str(uuid4()),
            "project_leader": None,
            "night_shift_available": False,
            "extreme_conditions_available": False,
            "payroll_plan": 125000.50,
            "created_by": None,
            "created_at": 1,
            "deleted": False,
            "status": ProjectStatus.PENDING.value,
        }
    )

    assert project.payroll_plan == 125000.50
    assert project_entity_to_response(project)["payroll_plan"] == 125000.50


# --- OK-146: explicit null clears payroll_plan, omitted field keeps it ---

LEADER = uuid4()


def _entity(payroll_plan: float | None) -> Project:
    return Project(
        project_id=uuid4(),
        name="Project",
        object=uuid4(),
        project_leader=LEADER,
        night_shift_available=False,
        extreme_conditions_available=False,
        created_by=None,
        created_at=1,
        payroll_plan=payroll_plan,
    )


class _FakeRepository:
    def __init__(self, project: Project):
        self.project = project

    def get_project(self, project_id: UUID) -> Project | None:
        return self.project if project_id == self.project.project_id else None

    def update_project(self, project: Project) -> Project:
        self.project = project
        return project


def _web(monkeypatch, repository) -> Flask:
    app = Flask(__name__)
    app.config.update(
        TESTING=True, JWT_SECRET_KEY="test-secret-key-with-at-least-32-bytes"
    )
    JWTManager(app)
    Api(app).add_namespace(routes.project_ns)
    app.extensions["redis"] = Mock()
    monkeypatch.setattr(routes, "_repository", lambda: repository)
    return app


def _patch(app: Flask, project_id: UUID, body: dict, role="admin", user_id=None):
    with app.app_context():
        token = create_access_token(
            identity=json.dumps({"user_id": str(user_id or uuid4()), "role": role})
        )
    return app.test_client().patch(
        f"/projects/{project_id}/edit",
        json=body,
        headers={"Authorization": f"Bearer {token}"},
    )


@pytest.mark.parametrize(
    "before,body,after",
    [
        (None, {"payroll_plan": 15000}, 15000.0),
        (500.0, {"payroll_plan": 0}, 0.0),
        (15000.0, {"payroll_plan": None}, None),
        (0.0, {"payroll_plan": None}, None),
        (None, {"payroll_plan": None}, None),
        (15000.0, {"name": "Renamed"}, 15000.0),
        (0.0, {"night_shift_available": True}, 0.0),
    ],
)
def test_edit_route_payroll_plan_presence(monkeypatch, before, body, after):
    repository = _FakeRepository(_entity(before))
    app = _web(monkeypatch, repository)

    response = _patch(app, repository.project.project_id, body)

    assert response.status_code == 200, response.get_json()
    assert repository.project.payroll_plan == after
    assert project_entity_to_response(repository.project)["payroll_plan"] == after


def test_edit_route_keeps_numeric_validation_and_authorization(monkeypatch):
    repository = _FakeRepository(_entity(15000.0))
    app = _web(monkeypatch, repository)
    project_id = repository.project.project_id

    assert _patch(app, project_id, {"payroll_plan": "abc"}).status_code == 400
    assert _patch(app, project_id, {}).status_code == 400
    assert _patch(app, project_id, {"payroll_plan": None}, role="user").status_code == 403
    foreign = _patch(app, project_id, {"payroll_plan": None}, role="project-leader")
    assert foreign.status_code == 403
    assert repository.project.payroll_plan == 15000.0

    own = _patch(
        app, project_id, {"payroll_plan": None}, role="project-leader", user_id=LEADER
    )
    assert own.status_code == 200
    assert repository.project.payroll_plan is None


@pytest.fixture
def project_db(monkeypatch):
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not configured")
    admin_engine = create_engine(url, connect_args={"connect_timeout": 3})
    schema = f"test_payroll_plan_{uuid4().hex}"
    with admin_engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(
        url, connect_args={"connect_timeout": 3, "options": f"-csearch_path={schema}"}
    )
    try:
        Base.metadata.create_all(engine)
        factory = scoped_session(sessionmaker(bind=engine))
        monkeypatch.setattr(db_globals, "Session", factory)
        with factory() as session:
            session.add(Roles(role_id="admin", name="Admin"))
            session.flush()
            user_id = uuid4()
            session.add(
                Users(
                    user_id=user_id,
                    login="payroll",
                    name="Payroll",
                    password_hash="private",
                    role="admin",
                    created_by=user_id,
                )
            )
            session.flush()
            obj = Objects(name="Object", created_by=user_id)
            session.add(obj)
            session.flush()
            project = Projects(
                name="Project", object=obj.object_id, created_by=user_id,
                payroll_plan=15000,
            )
            session.add(project)
            session.commit()
            project_id = project.project_id
        yield project_id
        factory.remove()
    finally:
        engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin_engine.dispose()


def test_edit_route_persists_payroll_plan_in_postgres(monkeypatch, project_db):
    repository = SQLAlchemyProjectRepository()
    app = _web(monkeypatch, repository)
    project_id = UUID(str(project_db))

    def stored():
        project = repository.get_project(project_id)
        assert project is not None
        return project.payroll_plan

    steps = [
        ({"name": "Renamed"}, 15000.0),
        ({"payroll_plan": None}, None),
        ({"payroll_plan": None}, None),
        ({"payroll_plan": 0}, 0.0),
        ({"night_shift_available": True}, 0.0),
        ({"payroll_plan": None}, None),
        ({"payroll_plan": 15000}, 15000.0),
    ]
    for body, expected in steps:
        response = _patch(app, project_id, body)
        assert response.status_code == 200, (body, response.get_json())
        assert stored() == expected, body

    _patch(app, project_id, {"payroll_plan": None})
    record = repository.get_project_record(project_id)
    assert record is not None and record["payroll_plan"] is None
    assert record["name"] == "Renamed" and record["night_shift_available"] is True


def test_swagger_documents_payroll_plan_clearing():
    from app.web.projects.models import project_edit_model

    assert "null clears" in project_edit_model["payroll_plan"].description
