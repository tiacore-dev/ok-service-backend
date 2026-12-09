from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest

from app.domain.projects import (
    Project,
    ProjectForbiddenError,
    ProjectNotFoundError,
    ProjectValidationError,
)
from app.adapters.projects import SQLAlchemyProjectRepository, project_dict_to_entity
from app.database.managers.projects_managers import ProjectsManager
from app.use_cases.projects import (
    CreateProjectCommand,
    CreateProjectUseCase,
    GetProjectStatsUseCase,
    GetAllProjectLeadersStatsUseCase,
    GetProjectUseCase,
    HardDeleteProjectUseCase,
    ListProjectsUseCase,
    ProjectActor,
    ProjectLeaderStatsListQuery,
    ProjectListQuery,
    SoftDeleteProjectUseCase,
    UpdateProjectCommand,
    UpdateProjectUseCase,
    UpdateProjectStatusUseCase,
)
from app.domain.projects import ProjectStatus


@dataclass
class FakeProjectRepository:
    project: Project | None = None
    created: Project | None = None
    updated: Project | None = None
    deleted: UUID | None = None
    listed_query: ProjectListQuery | None = None
    listed_actor: ProjectActor | None = None
    stats: dict[str, dict[str, object]] | None = None
    stats_by_materials: dict[str, dict[str, object]] | None = None
    project_work_signed: list[bool] | None = None
    acceptance_statuses: list[str] | None = None
    object_status: str | None = None
    leader_stats_query: ProjectLeaderStatsListQuery | None = None

    def create_project(self, project: Project) -> Project:
        self.created = project
        self.project = project
        return project

    def get_project(self, project_id: UUID) -> Project | None:
        return self.project if self.project and self.project.project_id == project_id else None

    def get_object_status(self, object_id: UUID) -> str | None:
        return self.object_status

    def get_project_record(self, project_id: UUID) -> dict[str, object] | None:
        if self.project is None or self.project.project_id != project_id:
            return None
        return {"project_id": str(self.project.project_id), "name": self.project.name}

    def update_project(self, project: Project) -> Project | None:
        self.updated = project
        self.project = project
        return project

    def update_project_status(
        self,
        project_id: UUID,
        expected_status: ProjectStatus,
        status: ProjectStatus,
    ) -> Project | None:
        if self.project is None or self.project.project_id != project_id:
            return None
        if self.project.status != expected_status:
            return None
        if status is ProjectStatus.CLOSED and any(
            not signed for signed in self.project_work_signed or []
        ):
            raise ProjectValidationError(
                "Project cannot be closed until all project works are signed"
            )
        if status is ProjectStatus.CLOSED and any(
            acceptance_status != "documents_signed"
            for acceptance_status in self.acceptance_statuses or []
        ):
            raise ProjectValidationError(
                "Project cannot be closed until all acceptances have signed documents"
            )
        self.project = self.project.with_updates(status=status)
        self.updated = self.project
        return self.project

    def delete_project(self, project_id: UUID) -> bool:
        self.deleted = project_id
        return self.project is not None and self.project.project_id == project_id

    def list_projects(self, query: ProjectListQuery, actor: ProjectActor) -> list[Project]:
        self.listed_query = query
        self.listed_actor = actor
        return [self.project] if self.project is not None else []

    def list_project_records(
        self, query: ProjectListQuery, actor: ProjectActor
    ) -> list[dict[str, object]]:
        self.listed_query = query
        self.listed_actor = actor
        return (
            [{"project_id": str(self.project.project_id), "name": self.project.name}]
            if self.project is not None
            else []
        )

    def get_project_stats(self, project_id: UUID) -> dict[str, dict[str, object]]:
        return self.stats or {str(project_id): {"project_work_quantity": 0}}

    def get_project_material_stats(self, project_id: UUID) -> dict[str, dict[str, object]]:
        return self.stats_by_materials or {
            str(project_id): {"project_work_quantity": 0}
        }

    def get_project_payroll(self, project_id: UUID) -> dict[str, float | None]:
        return {"shift_report_payroll_summ": 1750.0}

    def get_project_leader_stats(self, project_leader_id: UUID) -> dict[str, object]:
        return {"total": {}, "projects": []}

    def get_project_leader_stats_details(
        self, project_leader_id: UUID
    ) -> dict[str, object]:
        return {"total": {}, "projects": []}

    def get_all_project_leaders_fact_stats(
        self, query: ProjectLeaderStatsListQuery
    ) -> dict[str, object]:
        self.leader_stats_query = query
        return {"total": {}, "project_leaders": []}


def _project() -> Project:
    return Project(
        project_id=uuid4(),
        name="New project",
        object=uuid4(),
        project_leader=uuid4(),
        night_shift_available=False,
        extreme_conditions_available=True,
        created_by=uuid4(),
        created_at=1,
        deleted=False,
    )


def test_all_project_leader_stats_allows_admin_manager_and_project_leader():
    repository = FakeProjectRepository()
    query = ProjectLeaderStatsListQuery(
        offset=5, limit=2, search="ivan", date_from=100, date_to=200
    )

    for role in ("admin", "manager", "project-leader"):
        result = GetAllProjectLeadersStatsUseCase(repository).execute(
            query, ProjectActor(role, uuid4())
        )
        assert result == {"total": {}, "project_leaders": []}
    assert repository.leader_stats_query == query

    with pytest.raises(ProjectForbiddenError):
        GetAllProjectLeadersStatsUseCase(repository).execute(
            query, ProjectActor("user", uuid4())
        )


def test_all_project_leader_stats_rejects_reversed_date_range():
    with pytest.raises(ValueError, match="date_from"):
        GetAllProjectLeadersStatsUseCase(FakeProjectRepository()).execute(
            ProjectLeaderStatsListQuery(date_from=200, date_to=100),
            ProjectActor("manager", uuid4()),
        )


def test_project_leader_fact_stats_month_helpers_use_novosibirsk_yyyy_mm_keys():
    novosibirsk = ZoneInfo("Asia/Novosibirsk")
    date_from = int(datetime(2025, 1, 1, tzinfo=novosibirsk).timestamp() * 1000)
    date_to = int(
        datetime(2025, 12, 31, 23, 59, 59, 999000, tzinfo=novosibirsk).timestamp() * 1000
    )

    assert ProjectsManager._month_key(date_from) == "2025-01"
    assert ProjectsManager._month_keys(date_from, date_to) == (
        "2025-01", "2025-02", "2025-03", "2025-04", "2025-05", "2025-06",
        "2025-07", "2025-08", "2025-09", "2025-10", "2025-11", "2025-12",
    )


def test_project_leader_fact_stats_keep_novosibirsk_calendar_date_in_month():
    date = int(
        datetime(2025, 7, 1, tzinfo=ZoneInfo("Asia/Novosibirsk")).timestamp() * 1000
    )

    assert ProjectsManager._month_key(date) == "2025-07"


def test_project_starts_pending_and_status_can_move_forward_or_back():
    project = _project()
    assert project.status is ProjectStatus.PENDING
    repository = FakeProjectRepository(project=project)
    actor = ProjectActor(role="manager", user_id=uuid4())

    updated = UpdateProjectStatusUseCase(repository).execute(
        project.project_id, ProjectStatus.IN_PROGRESS, actor
    )
    assert updated.status is ProjectStatus.IN_PROGRESS
    updated = UpdateProjectStatusUseCase(repository).execute(
        project.project_id, ProjectStatus.PENDING, actor
    )
    assert updated.status is ProjectStatus.PENDING


def test_project_status_change_requires_admin_or_manager_and_adjacent_status():
    project = _project()
    repository = FakeProjectRepository(project=project)

    with pytest.raises(ProjectForbiddenError):
        UpdateProjectStatusUseCase(repository).execute(
            project.project_id, ProjectStatus.IN_PROGRESS,
            ProjectActor(role="project-leader", user_id=uuid4()),
        )
    with pytest.raises(ValueError, match="adjacent"):
        UpdateProjectStatusUseCase(repository).execute(
            project.project_id, ProjectStatus.WORKS_COMPLETED,
            ProjectActor(role="admin", user_id=uuid4()),
        )


def test_project_status_change_is_blocked_for_waiting_object():
    project = _project()
    repository = FakeProjectRepository(project=project, object_status="waiting")

    with pytest.raises(ProjectValidationError, match="object is waiting"):
        UpdateProjectStatusUseCase(repository).execute(
            project.project_id,
            ProjectStatus.IN_PROGRESS,
            ProjectActor(role="manager", user_id=uuid4()),
        )


def test_project_cannot_be_closed_until_all_project_works_are_signed():
    project = _project().with_updates(status=ProjectStatus.WORKS_COMPLETED)
    repository = FakeProjectRepository(
        project=project, project_work_signed=[True, False]
    )

    with pytest.raises(ProjectValidationError, match="all project works are signed"):
        UpdateProjectStatusUseCase(repository).execute(
            project.project_id,
            ProjectStatus.CLOSED,
            ProjectActor(role="manager", user_id=uuid4()),
        )


def test_project_cannot_be_closed_until_all_acceptances_are_signed():
    project = _project().with_updates(status=ProjectStatus.WORKS_COMPLETED)
    repository = FakeProjectRepository(
        project=project,
        project_work_signed=[True],
        acceptance_statuses=["presented", "documents_signed"],
    )

    with pytest.raises(ProjectValidationError, match="all acceptances"):
        UpdateProjectStatusUseCase(repository).execute(
            project.project_id,
            ProjectStatus.CLOSED,
            ProjectActor(role="manager", user_id=uuid4()),
        )


def test_create_project_use_case_forces_project_leader_for_project_leader_role():
    repository = FakeProjectRepository()
    actor = ProjectActor(role="project-leader", user_id=uuid4())
    command = CreateProjectCommand(
        name="Project A",
        object=uuid4(),
        project_leader=uuid4(),
        created_by=uuid4(),
    )

    result = CreateProjectUseCase(repository=repository).execute(command, actor)

    assert result == repository.created
    assert result.project_leader == actor.user_id
    assert result.created_by == command.created_by


def test_create_project_use_case_rejects_empty_name():
    repository = FakeProjectRepository()
    actor = ProjectActor(role="admin", user_id=uuid4())

    with pytest.raises(ProjectValidationError, match="Project name is required"):
        CreateProjectUseCase(repository=repository).execute(
            CreateProjectCommand(name="   ", object=uuid4(), created_by=uuid4()),
            actor,
        )


def test_update_project_use_case_rejects_foreign_project_for_project_leader():
    project = _project()
    repository = FakeProjectRepository(project=project)
    actor = ProjectActor(role="project-leader", user_id=uuid4())

    with pytest.raises(ProjectForbiddenError, match="User cannot edit not his shift report"):
        UpdateProjectUseCase(repository=repository).execute(
            UpdateProjectCommand(project_id=project.project_id, name="Edited"),
            actor,
        )


def test_update_project_use_case_updates_project_name():
    project = _project()
    repository = FakeProjectRepository(project=project)
    actor = ProjectActor(role="admin", user_id=uuid4())

    result = UpdateProjectUseCase(repository=repository).execute(
        UpdateProjectCommand(project_id=project.project_id, name="Edited"),
        actor,
    )

    assert result.name == "Edited"
    assert repository.updated is not None


def test_update_project_use_case_rejects_empty_name():
    project = _project()
    repository = FakeProjectRepository(project=project)
    actor = ProjectActor(role="admin", user_id=uuid4())

    with pytest.raises(ProjectValidationError, match="Project name is required"):
        UpdateProjectUseCase(repository=repository).execute(
            UpdateProjectCommand(project_id=project.project_id, name="   "),
            actor,
        )


def test_soft_delete_project_use_case_rejects_foreign_project_for_project_leader():
    project = _project()
    repository = FakeProjectRepository(project=project)
    actor = ProjectActor(role="project-leader", user_id=uuid4())

    with pytest.raises(ProjectForbiddenError, match="Forbidden"):
        SoftDeleteProjectUseCase(repository=repository).execute(project.project_id, actor)


def test_hard_delete_project_use_case_deletes_project():
    project = _project()
    repository = FakeProjectRepository(project=project)
    actor = ProjectActor(role="admin", user_id=uuid4())

    result = HardDeleteProjectUseCase(repository=repository).execute(project.project_id, actor)

    assert result is True
    assert repository.deleted == project.project_id


def test_get_project_use_case_raises_for_missing_project():
    repository = FakeProjectRepository()

    with pytest.raises(ProjectNotFoundError):
        GetProjectUseCase(repository=repository).execute(
            uuid4(), ProjectActor(role="admin", user_id=uuid4())
        )


def test_list_projects_use_case_delegates_query_and_actor():
    project = _project()
    repository = FakeProjectRepository(project=project)
    query = ProjectListQuery(name="New")
    actor = ProjectActor(role="manager", user_id=uuid4())

    result = ListProjectsUseCase(repository=repository).execute(query, actor)

    assert result == [{"project_id": str(project.project_id), "name": project.name}]
    assert repository.listed_query == query
    assert repository.listed_actor == actor


def test_project_reads_allow_user_but_stats_remain_restricted():
    project = _project()
    repository = FakeProjectRepository(project=project)
    actor = ProjectActor(role="user", user_id=uuid4())

    assert GetProjectUseCase(repository).execute(project.project_id, actor)
    assert ListProjectsUseCase(repository).execute(ProjectListQuery(), actor)
    with pytest.raises(ProjectForbiddenError):
        GetProjectStatsUseCase(repository).execute(project.project_id, actor)


def test_project_delete_is_admin_only():
    project = _project()
    repository = FakeProjectRepository(project=project)
    with pytest.raises(ProjectForbiddenError):
        SoftDeleteProjectUseCase(repository).execute(
            project.project_id, ProjectActor("manager", uuid4())
        )


def test_project_stats_use_cases_delegate_to_repository():
    project = _project()
    repository = FakeProjectRepository(
        project=project,
        stats={str(project.project_id): {"project_work_quantity": 3}},
        stats_by_materials={str(project.project_id): {"project_work_quantity": 5}},
    )

    actor = ProjectActor(role="admin", user_id=uuid4())
    assert GetProjectStatsUseCase(repository=repository).execute(project.project_id, actor) == {
        "stats": repository.stats,
        "material_stats": repository.stats_by_materials,
        "payroll": {"shift_report_payroll_summ": 1750.0},
    }


def test_project_mapper_treats_string_none_as_missing_created_by():
    project_id = uuid4()
    payload = {
        "project_id": str(project_id),
        "name": "Mapped",
        "object": str(uuid4()),
        "project_leader": None,
        "night_shift_available": False,
        "extreme_conditions_available": True,
        "created_by": "None",
        "created_at": 1,
        "deleted": False,
    }

    project = project_dict_to_entity(payload)

    assert project.project_id == project_id
    assert project.created_by is None


@pytest.mark.parametrize("invalid_status", ["", False, 0])
def test_project_mapper_rejects_invalid_falsy_status(invalid_status):
    payload = {
        "project_id": str(uuid4()),
        "name": "Project",
        "object": str(uuid4()),
        "created_at": 1,
        "status": invalid_status,
    }

    with pytest.raises(ValueError):
        project_dict_to_entity(payload)


def test_project_repository_list_keeps_invalid_legacy_records_for_reads():
    valid_project = _project()
    valid_record = {
        "project_id": str(valid_project.project_id),
        "name": valid_project.name,
        "object": str(valid_project.object),
        "project_leader": str(valid_project.project_leader),
        "night_shift_available": valid_project.night_shift_available,
        "extreme_conditions_available": valid_project.extreme_conditions_available,
        "created_by": str(valid_project.created_by),
        "created_at": valid_project.created_at,
        "deleted": valid_project.deleted,
    }
    invalid_record = {**valid_record, "project_id": str(uuid4()), "name": "   "}

    class FakeProjectsManager(ProjectsManager):
        def get_all_filtered_with_status(self, **_kwargs):
            return [invalid_record, valid_record]

    repository = SQLAlchemyProjectRepository(manager=FakeProjectsManager())

    result = repository.list_project_records(
        ProjectListQuery(),
        ProjectActor(role="admin", user_id=uuid4()),
    )

    assert result == [invalid_record, valid_record]


def test_project_repository_get_record_keeps_invalid_legacy_project():
    project_id = uuid4()
    invalid_record = {
        "project_id": str(project_id),
        "name": "   ",
        "object": str(uuid4()),
        "created_at": 1,
    }

    class FakeProjectsManager(ProjectsManager):
        def get_by_id(self, _project_id):
            return invalid_record

    repository = SQLAlchemyProjectRepository(manager=FakeProjectsManager())

    assert repository.get_project_record(project_id) == invalid_record
