from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.adapters._typing import require_uuid, to_uuid
from app.database.managers.materials_manager import MaterialCategoriesManager
from app.domain.material_categories import MaterialCategory
from app.use_cases.material_categories.dto import MaterialCategoryListQuery
from app.use_cases.material_categories.ports import MaterialCategoryRepository


def material_category_dict_to_entity(payload: dict[str, Any]) -> MaterialCategory:
    return MaterialCategory(
        material_category_id=require_uuid(
            payload["material_category_id"], "material_category_id"
        ),
        name=str(payload["name"]),
        created_by=require_uuid(payload["created_by"], "created_by"),
        created_at=int(payload["created_at"]),
        deleted=bool(payload.get("deleted", False)),
        parent_id=to_uuid(payload.get("parent_id")),
    )


def material_category_entity_to_response(category: MaterialCategory) -> dict[str, Any]:
    return {
        "material_category_id": str(category.material_category_id),
        "name": category.name,
        "created_by": str(category.created_by),
        "created_at": category.created_at,
        "deleted": category.deleted,
        "parent_id": str(category.parent_id) if category.parent_id is not None else None,
    }


def _entity_or_none(record: dict[str, Any] | None) -> MaterialCategory | None:
    return None if record is None else material_category_dict_to_entity(record)


@dataclass(slots=True)
class SQLAlchemyMaterialCategoryRepository(MaterialCategoryRepository):
    manager: MaterialCategoriesManager = field(default_factory=MaterialCategoriesManager)

    def create_material_category(self, material_category: MaterialCategory) -> MaterialCategory:
        return material_category_dict_to_entity(
            self.manager.add_category(
                material_category_id=material_category.material_category_id,
                name=material_category.name,
                created_by=material_category.created_by,
                created_at=material_category.created_at,
                deleted=material_category.deleted,
                parent_id=material_category.parent_id,
            )
        )

    def get_material_category(self, material_category_id: UUID) -> MaterialCategory | None:
        return _entity_or_none(self.manager.get_by_id(material_category_id))

    def update_material_category(
        self,
        material_category_id: UUID,
        *,
        name: str | None,
        parent_id: UUID | None,
        move: bool,
    ) -> MaterialCategory | None:
        return _entity_or_none(
            self.manager.update_category(
                material_category_id, name=name, parent_id=parent_id, move=move
            )
        )

    def delete_material_category(
        self, material_category_id: UUID, *, hard: bool
    ) -> MaterialCategory | None:
        return _entity_or_none(self.manager.delete_category(material_category_id, hard=hard))

    def list_material_categories(
        self, query: MaterialCategoryListQuery
    ) -> list[MaterialCategory]:
        records = self.manager.get_all_filtered(
            offset=query.offset,
            limit=query.limit,
            sort_by=query.sort_by,
            sort_order=query.sort_order,
            name=query.name,
            deleted=query.deleted,
        )
        return [material_category_dict_to_entity(record) for record in records]


__all__ = [
    "SQLAlchemyMaterialCategoryRepository",
    "material_category_dict_to_entity",
    "material_category_entity_to_response",
]
