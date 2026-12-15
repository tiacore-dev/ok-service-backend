from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.adapters._typing import normalize_result, to_uuid
from app.database.managers.materials_manager import (
    MaterialCategoriesManager,
    MaterialsManager,
)
from app.database.models import Materials
from app.domain.materials import Material
from app.use_cases.materials.dto import MaterialListQuery
from app.use_cases.materials.ports import MaterialRepository

from .mappers import material_dict_to_entity, material_entity_to_create_payload


@dataclass(slots=True)
class SQLAlchemyMaterialRepository(MaterialRepository):
    manager: MaterialsManager = field(default_factory=MaterialsManager)
    category_manager: MaterialCategoriesManager = field(
        default_factory=MaterialCategoriesManager
    )

    def _to_entities(self, records: list[dict[str, Any]]) -> list[Material]:
        # One recursive query for the whole page: no per-material lookups.
        paths = self.category_manager.get_paths(
            to_uuid(record.get("category_id")) for record in records
        )
        return [
            material_dict_to_entity(
                {
                    **record,
                    "category_path": paths.get(to_uuid(record.get("category_id")), ()),
                }
            )
            for record in records
        ]

    def create_material(self, material: Material) -> Material:
        created = self.manager.add(**material_entity_to_create_payload(material))
        record = normalize_result(created)
        if record is None:
            raise ValueError("Material creation did not return a record")
        return material_dict_to_entity(record)

    def get_material(self, material_id: UUID) -> Material | None:
        record = normalize_result(self.manager.get_by_id(material_id))
        if record is None:
            return None
        return self._to_entities([record])[0]

    def update_material(
        self, material: Material, *, update_category: bool = False
    ) -> Material | None:
        # Write category_id only when asked: a stale read must not undo a concurrent move.
        category = {"category_id": material.category_id} if update_category else {}
        updated = self.manager.update(
            record_id=material.material_id,
            name=material.name,
            measurement_unit=material_entity_to_create_payload(material)["measurement_unit"],
            deleted=material.deleted,
            **category,
        )
        record = normalize_result(updated)
        if record is None:
            return None
        return material_dict_to_entity(record)

    def delete_material(self, material_id: UUID) -> bool:
        deleted = self.manager.delete(material_id)
        return deleted is not None

    @staticmethod
    def _filters(query: MaterialListQuery) -> dict[str, Any]:
        return {
            "name": query.name,
            "measurement_unit": query.measurement_unit,
            "deleted": query.deleted,
            "category_id": query.category_id,
            "conditions": (Materials.category_id.is_(None),)
            if query.category_id_is_null
            else None,
        }

    def list_materials(self, query: MaterialListQuery) -> list[Material]:
        records = self.manager.get_all_filtered(
            offset=query.offset,
            limit=query.limit,
            sort_by=query.sort_by,
            sort_order=query.sort_order,
            **self._filters(query),
        )
        return self._to_entities(records)

    def count_materials(self, query: MaterialListQuery) -> int:
        return self.manager.count_filtered(**self._filters(query))
