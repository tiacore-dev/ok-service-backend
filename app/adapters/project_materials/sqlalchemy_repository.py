from __future__ import annotations

from dataclasses import dataclass, field, replace
from uuid import UUID

from app.adapters._typing import normalize_result
from app.adapters.statistics import ProjectMaterialStatistics
from app.database.managers.materials_manager import (
    MaterialsManager,
    ProjectMaterialsManager,
)
from app.database.managers.projects_managers import ProjectsManager
from app.domain.project_materials import ProjectMaterial
from app.use_cases.project_materials.dto import ProjectMaterialListQuery
from app.use_cases.project_materials.ports import ProjectMaterialRepository

from .mappers import (
    project_material_dict_to_entity,
    project_material_entity_to_create_payload,
)


@dataclass(slots=True)
class SQLAlchemyProjectMaterialRepository(ProjectMaterialRepository):
    manager: ProjectMaterialsManager = field(default_factory=ProjectMaterialsManager)
    projects_manager: ProjectsManager = field(default_factory=ProjectsManager)
    statistics: ProjectMaterialStatistics | None = None
    materials_manager: MaterialsManager = field(default_factory=MaterialsManager)

    def _with_material_names(
        self, entities: list[ProjectMaterial]
    ) -> list[ProjectMaterial]:
        # One IN query per page, so the client never preloads the catalog.
        names = self.materials_manager.get_names_and_units(
            item.material for item in entities
        )
        result = []
        for item in entities:
            name, unit = names.get(item.material, (None, None))
            result.append(replace(item, material_name=name, measurement_unit=unit))
        return result

    def _recalculate(self, *project_ids: UUID | None) -> None:
        if self.statistics is not None:
            self.statistics.recalculate_many(
                {project_id for project_id in project_ids if project_id is not None}
            )

    def create_project_material(
        self, project_material: ProjectMaterial
    ) -> ProjectMaterial:
        created = self.manager.add(
            **project_material_entity_to_create_payload(project_material)
        )
        record = normalize_result(created)
        if record is None:
            raise ValueError("Project material creation did not return a record")
        entity = project_material_dict_to_entity(record)
        self._recalculate(entity.project)
        return entity

    def get_project_material(self, project_material_id: UUID) -> ProjectMaterial | None:
        record = normalize_result(self.manager.get_by_id(project_material_id))
        if record is None:
            return None
        return self._with_material_names([project_material_dict_to_entity(record)])[0]

    def update_project_material(
        self, project_material: ProjectMaterial
    ) -> ProjectMaterial | None:
        current = self.get_project_material(project_material.project_material_id)
        updated = self.manager.update(
            record_id=project_material.project_material_id,
            project_material_name=project_material.project_material_name,
            project=project_material.project,
            material=project_material.material,
            quantity=project_material.quantity,
            price=project_material.price,
            summ=project_material.summ,
            project_work=project_material.project_work,
        )
        record = normalize_result(updated)
        if record is None:
            return None
        entity = project_material_dict_to_entity(record)
        self._recalculate(current.project if current else None, entity.project)
        return entity

    def delete_project_material(self, project_material_id: UUID) -> bool:
        current = self.get_project_material(project_material_id)
        deleted = self.manager.delete(project_material_id)
        if deleted is not None:
            self._recalculate(current.project if current else None)
        return deleted is not None

    def list_project_materials(
        self, query: ProjectMaterialListQuery
    ) -> list[ProjectMaterial]:
        records = self.manager.get_all_filtered(
            offset=query.offset,
            limit=query.limit,
            sort_by=query.sort_by,
            sort_order=query.sort_order,
            project=query.project,
            project_material_name=query.project_material_name,
            material=query.material,
            project_work=query.project_work,
        )
        return self._with_material_names(
            [project_material_dict_to_entity(record) for record in records]
        )

    def get_project_ids_by_leader(self, user_id: UUID) -> list[UUID]:
        projects = self.projects_manager.get_projects_by_leader(user_id)
        return [UUID(str(project["project_id"])) for project in projects]
