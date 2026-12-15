"""OK-163: work_progress document data against an isolated PostgreSQL schema."""

import json
import os
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import scoped_session, sessionmaker

from app.adapters.objects.sqlalchemy_repository import SQLAlchemyObjectRepository
from app.adapters.statistics import RedisProjectMaterialStatistics
from app.adapters.template_generation.data_repository import (
    MarshmallowDocumentDataSerializer,
    SQLAlchemyDocumentDataRepository,
)
from app.database import db_globals
from app.database.db_setup import Base
from app.database.models import (
    Acceptances,
    Materials,
    Objects,
    ObjectStatuses,
    ProjectMaterials,
    Projects,
    ProjectWorks,
    Roles,
    ShiftReportDetails,
    ShiftReportMaterials,
    ShiftReports,
    Users,
    WorkAcceptanceRelations,
    Works,
)
from app.domain.projects.statuses import ProjectStatus
from app.domain.templates import TemplateTypes
from app.use_cases.objects.dto import ObjectStatsListQuery
from app.use_cases.template_generation.build_data import BuildDocumentData
from app.use_cases.template_generation.dto import GenerationParameters

UI_PAGE = 10


class DictRedis:
    def __init__(self):
        self.data = {}

    def get(self, name):
        return self.data.get(name)

    def set(self, name, value):
        self.data[name] = value

    def delete(self, *names):
        for name in names:
            self.data.pop(name, None)


@pytest.fixture
def progress_db(monkeypatch):
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not configured")
    admin_engine = create_engine(url, connect_args={"connect_timeout": 3})
    schema = f"test_progress_{uuid4().hex}"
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
            session.add_all(
                [
                    Roles(role_id="admin", name="Admin"),
                    ObjectStatuses(object_status_id="active", name="Действующий"),
                ]
            )
            session.flush()
            user_id = uuid4()
            session.add(
                Users(
                    user_id=user_id,
                    login="progress",
                    name="Progress",
                    password_hash="private",
                    role="admin",
                    created_by=user_id,
                )
            )
            session.flush()
            work = Works(name="Work", created_by=user_id)
            material = Materials(name="Material", created_by=user_id)
            # More objects than one UI page; names sort as "Object 00".."Object 11".
            objects = [
                Objects(
                    name=f"Object {index:02}",
                    created_by=user_id,
                    status="active" if index == 0 else None,
                )
                for index in range(UI_PAGE + 2)
            ]
            deleted_object = Objects(name="Deleted", created_by=user_id, deleted=True)
            session.add_all([work, material, *objects, deleted_object])
            session.flush()
            # Object 00: one project with plan, fact, materials and acceptance;
            # one planned-only project; one deleted project.
            active = Projects(
                name="Active",
                object=objects[0].object_id,
                created_by=user_id,
                payroll_plan=8000,
                status=ProjectStatus.IN_PROGRESS,
                created_at=1,
            )
            planned = Projects(
                name="Planned",
                object=objects[0].object_id,
                created_by=user_id,
                created_at=2,
            )
            removed = Projects(
                name="Removed",
                object=objects[0].object_id,
                created_by=user_id,
                deleted=True,
            )
            hidden = Projects(
                name="Hidden", object=deleted_object.object_id, created_by=user_id
            )
            # The last object, beyond the first UI page, also has a fact.
            far = Projects(name="Far", object=objects[-1].object_id, created_by=user_id)
            session.add_all([active, planned, removed, hidden, far])
            session.flush()
            positions = {
                project.project_id: ProjectWorks(
                    project=project.project_id,
                    work=work.work_id,
                    quantity=10,
                    price=Decimal("3.5"),
                    created_by=user_id,
                )
                for project in (active, planned, removed, hidden, far)
            }
            project_material = ProjectMaterials(
                project=active.project_id,
                material=material.material_id,
                quantity=10,
                price=Decimal(2),
                summ=20,  # stored plan amount, as the statistics read it
                created_by=user_id,
            )
            session.add_all([*positions.values(), project_material])
            session.flush()
            for project, signed in (
                (active, True),
                (active, False),
                (removed, True),
                (hidden, True),
                (far, True),
            ):
                report = ShiftReports(
                    user=user_id,
                    project=project.project_id,
                    date=1,
                    signed=signed,
                    created_by=user_id,
                )
                session.add(report)
                session.flush()
                session.add(
                    ShiftReportDetails(
                        shift_report=report.shift_report_id,
                        project_work=positions[project.project_id].project_work_id,
                        work=work.work_id,
                        quantity=4,
                        summ=100,
                        created_by=user_id,
                    )
                )
                if project is active:
                    session.add(
                        ShiftReportMaterials(
                            shift_report=report.shift_report_id,
                            project_material=project_material.project_material_id,
                            quantity=3,
                            created_by=user_id,
                        )
                    )
            acceptance = Acceptances(
                date=1, project_id=active.project_id, status="documents_signed"
            )
            session.add(acceptance)
            session.flush()
            session.add(
                WorkAcceptanceRelations(
                    acceptance_id=acceptance.id, work_id=work.work_id, quantity=2
                )
            )
            session.commit()
            ids = {
                "objects": [obj.object_id for obj in objects],
                "deleted_object": deleted_object.object_id,
                "active": active.project_id,
                "planned": planned.project_id,
                "removed": removed.project_id,
                "work": work.work_id,
                "material": material.material_id,
            }
        yield ids
    finally:
        engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin_engine.dispose()


def build(**parameters):
    repository = SQLAlchemyDocumentDataRepository(
        RedisProjectMaterialStatistics(DictRedis())
    )
    return BuildDocumentData(repository, MarshmallowDocumentDataSerializer()).execute(
        TemplateTypes.WORK_PROGRESS, GenerationParameters(**parameters)
    )


def screen():
    return SQLAlchemyObjectRepository(
        material_statistics=RedisProjectMaterialStatistics(DictRedis())
    )


def test_full_selection_matches_work_progress_screen(progress_db):
    data = build()
    assert json.loads(json.dumps(data, allow_nan=False)) == data
    page: dict[str, Any] = screen().get_all_objects_stats(
        ObjectStatsListQuery(offset=0, limit=UI_PAGE, search=None)
    )
    assert len(page["objects"]) == UI_PAGE
    # The document covers every object of the selection, not just the first page.
    assert len(data["objects"]) == page["total_count"] == UI_PAGE + 2
    full: dict[str, Any] = screen().get_all_objects_stats(
        ObjectStatsListQuery(offset=0, limit=1000, search=None)
    )
    assert data["total"] == full["total"]
    assert data["material_totals"] == full["material_totals"]
    assert [
        (obj["object_id"], obj["name"], obj["stats"], obj["material_totals"])
        for obj in data["objects"]
    ] == [
        (item["object_id"], item["name"], item["stats"], item["material_totals"])
        for item in full["objects"]
    ]
    assert data["objects"][-1]["stats"]["shift_report_details_quantity"] == 4
    for obj in data["objects"]:
        detail: dict[str, Any] = screen().get_object_stats(UUID(obj["object_id"]))
        assert [(p["project_id"], p["name"], p["stats"]) for p in obj["projects"]] == [
            (p["project_id"], p["name"], p["stats"]) for p in detail["projects"]
        ]


def test_project_hierarchy_statuses_payroll_and_separate_sections(progress_db):
    data = build()
    first = data["objects"][0]
    assert (first["status"], first["status_label"]) == ("active", "Действующий")
    assert (data["objects"][1]["status"], data["objects"][1]["status_label"]) == (
        None,
        None,
    )
    assert [p["name"] for p in first["projects"]] == ["Active", "Planned"]
    active, planned = first["projects"]
    assert (active["status"], active["status_label"]) == ("in_progress", "В работе")
    assert active["payroll_plan"] == 8000
    assert active["stats"] == {
        "project_work_quantity": 10,
        "project_work_summ": 35,
        "shift_report_details_quantity": 4,  # unsigned shift is excluded
        "shift_report_details_summ": 100,  # actual payroll
        "shift_report_details_summ_by_estimate": 14,
        "presented_quantity": 2,
        "presented_summ": 7,
        "accepted_quantity": 2,
        "accepted_summ": 7,
        # Shift-level payroll of signed shifts: base lines, no allowances here.
        "shift_report_payroll_base_summ": 100,
        "shift_report_allowances_percentage_summ": 0,
        "shift_report_allowances_fixed_summ": 0,
        "shift_report_allowances_summ": 0,
        "shift_report_payroll_summ": 100,
    }
    assert active["material_totals"] == {
        "project_material_quantity": 10,
        "project_material_summ": 20,
        "shift_report_material_quantity": 3,
        "shift_report_material_summ_by_estimate": 6,
    }
    assert [row["work_id"] for row in active["works"]] == [str(progress_db["work"])]
    assert [row["material_id"] for row in active["materials"]] == [
        str(progress_db["material"])
    ]
    assert active["materials"][0]["material_name"] == "Material"
    # Planned-only specification is kept: zero fact, null acceptance, null payroll plan.
    assert (planned["status"], planned["payroll_plan"]) == ("pending", None)
    assert planned["stats"]["project_work_quantity"] == 10
    assert planned["stats"]["shift_report_details_quantity"] == 0
    assert planned["stats"]["accepted_summ"] is None
    assert planned["materials"] == []
    assert planned["material_totals"]["project_material_summ"] == 0
    # Object without specifications stays with null work totals, like the screen.
    assert data["objects"][1]["projects"] == []
    assert set(data["objects"][1]["stats"].values()) == {None}


def test_filters_visibility_and_empty_selection(progress_db):
    first = progress_db["objects"][0]
    by_search = build(search="object 0")
    assert [obj["name"] for obj in by_search["objects"]] == [
        f"Object {index:02}" for index in range(10)
    ]
    assert by_search["parameters"] == {
        "search": "object 0",
        "objects": [],
        "projects": [],
    }
    by_object = build(objects=(first, progress_db["deleted_object"]))
    # A deleted object is resolved for the parameters but never printed.
    assert [obj["object_id"] for obj in by_object["objects"]] == [str(first)]
    assert [obj["object_id"] for obj in by_object["parameters"]["objects"]] == [
        str(first),
        str(progress_db["deleted_object"]),
    ]
    by_project = build(projects=(progress_db["planned"], progress_db["removed"]))
    assert [obj["object_id"] for obj in by_project["objects"]] == [str(first)]
    assert [p["name"] for p in by_project["objects"][0]["projects"]] == ["Planned"]
    assert by_project["objects"][0]["stats"]["shift_report_details_quantity"] == 0
    assert build(projects=(progress_db["removed"],))["objects"] == []
    empty = build(search="missing")
    assert empty["objects"] == []
    assert set(empty["total"].values()) == {None}
    assert set(empty["material_totals"].values()) == {0}
    with pytest.raises(ValueError, match="Не найдены"):
        build(objects=(uuid4(),))
    with pytest.raises(ValueError, match="Не найдены"):
        build(projects=(uuid4(),))
