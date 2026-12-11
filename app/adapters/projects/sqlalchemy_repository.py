from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from app.adapters._typing import normalize_result
from app.adapters.statistics import (
    ProjectMaterialStatistics,
    ProjectWorkStatistics,
    merge_material_stats,
    summarize_material_stats,
)
from app.database.managers.allowances_manager import AllowancesManager
from app.database.managers.projects_managers import ProjectsManager, payroll_fields
from app.domain.projects import Project, ProjectStatus
from app.use_cases.projects.dto import ProjectActor, ProjectListQuery, ProjectStatsMap
from app.use_cases.projects.dto import ProjectLeaderStatsListQuery
from app.use_cases.projects.ports import ProjectRepository

from .mappers import project_dict_to_entity, project_entity_to_create_payload


@dataclass(slots=True)
class SQLAlchemyProjectRepository(ProjectRepository):
    manager: ProjectsManager = field(default_factory=ProjectsManager)
    statistics: ProjectWorkStatistics | None = None
    material_statistics: ProjectMaterialStatistics | None = None

    def create_project(self, project: Project) -> Project:
        created = self.manager.add(**project_entity_to_create_payload(project))
        record = normalize_result(created)
        if record is None:
            raise ValueError("Project creation did not return a record")
        return project_dict_to_entity(record)

    def get_project(self, project_id: UUID) -> Project | None:
        record = normalize_result(self.manager.get_by_id(project_id))
        if record is None:
            return None
        return project_dict_to_entity(record)

    def get_object_status(self, object_id: UUID) -> str | None:
        return self.manager.get_object_status(object_id)

    def get_project_record(self, project_id: UUID) -> dict[str, object] | None:
        return normalize_result(self.manager.get_by_id(project_id))

    def update_project(self, project: Project) -> Project | None:
        updated = self.manager.update(
            record_id=project.project_id,
            name=project.name,
            object=project.object,
            project_leader=project.project_leader,
            night_shift_available=project.night_shift_available,
            extreme_conditions_available=project.extreme_conditions_available,
            payroll_plan=project.payroll_plan,
            deleted=project.deleted,
            status=project.status,
            # the entity holds the full state, so None here means a cleared plan
            nullable_fields=("payroll_plan",),
        )
        record = normalize_result(updated)
        if record is None:
            return None
        return project_dict_to_entity(record)

    def delete_project(self, project_id: UUID) -> bool:
        deleted = self.manager.delete(project_id)
        if deleted is not None and self.statistics is not None:
            self.statistics.delete_project_stats(project_id)
        if deleted is not None and self.material_statistics is not None:
            self.material_statistics.delete_project_stats(project_id)
        return deleted is not None

    def list_projects(
        self, query: ProjectListQuery, actor: ProjectActor
    ) -> list[Project]:
        return [
            project_dict_to_entity(record)
            for record in self.list_project_records(query, actor)
        ]

    def list_project_records(
        self, query: ProjectListQuery, actor: ProjectActor
    ) -> list[dict[str, object]]:
        return self.manager.get_all_filtered_with_status(
            user={"role": actor.role, "user_id": str(actor.user_id)},
            offset=query.offset,
            limit=query.limit,
            sort_by=query.sort_by,
            sort_order=query.sort_order,
            name=query.name,
            deleted=query.deleted,
            object=query.object,
            project_leader=query.project_leader,
            created_by=query.created_by,
            created_at=query.created_at,
            status=query.status.value if query.status is not None else None,
        )

    def get_project_stats(self, project_id: UUID) -> ProjectStatsMap:
        if self.statistics is None:
            return {}
        return self.statistics.get_project_stats(project_id)

    def get_project_material_stats(self, project_id: UUID) -> ProjectStatsMap:
        if self.material_statistics is None:
            return {}
        return self.material_statistics.get_project_material_stats(project_id)

    def get_project_payroll(self, project_id: UUID) -> dict[str, float | None]:
        return payroll_fields(AllowancesManager().payroll_sums([project_id]).get(project_id))

    def _add_material_statistics(
        self, payload: dict[str, object], *, detailed: bool
    ) -> dict[str, object]:
        material_totals: dict[str, dict[str, object]] = {}
        material_summary = {
            "project_material_quantity": 0.0,
            "project_material_summ": 0.0,
            "shift_report_material_quantity": 0.0,
            "shift_report_material_summ_by_estimate": 0.0,
        }
        projects = payload.get("projects", [])
        if not isinstance(projects, list):
            return payload
        for project in projects:
            if not isinstance(project, dict):
                continue
            project_id = UUID(str(project["project_id"]))
            material_stats = self.get_project_material_stats(project_id)
            project["material_stats"] = material_stats
            if detailed:
                merge_material_stats(material_totals, material_stats)
            else:
                summary = summarize_material_stats(material_stats)
                for field, value in summary.items():
                    material_summary[field] += value
        payload["material_totals"] = material_totals if detailed else material_summary
        return payload

    def get_project_leader_stats(self, project_leader_id: UUID) -> dict[str, object]:
        return self._add_material_statistics(
            self.manager.get_project_leader_stats(project_leader_id), detailed=False
        )

    def get_project_leader_stats_details(self, project_leader_id: UUID) -> dict[str, object]:
        return self._add_material_statistics(
            self.manager.get_project_leader_stats_details(project_leader_id), detailed=True
        )

    def get_all_project_leaders_fact_stats(
        self, query: ProjectLeaderStatsListQuery
    ) -> dict[str, object]:
        return self.manager.get_all_project_leaders_fact_stats(
            offset=query.offset,
            limit=query.limit,
            search=query.search,
            date_from=query.date_from,
            date_to=query.date_to,
            project_leader_ids=query.project_leader_ids,
        )

    def update_project_status(
        self, project_id: UUID, expected_status: ProjectStatus, status: ProjectStatus
    ) -> Project | None:
        updated = self.manager.update_status_if_current(
            project_id, expected_status, status
        )
        record = normalize_result(updated)
        return project_dict_to_entity(record) if record is not None else None
