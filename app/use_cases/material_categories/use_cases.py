from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from app.domain.material_categories import (
    MaterialCategory,
    MaterialCategoryNotFoundError,
    MaterialCategoryValidationError,
)

from ..time_utils import utc_epoch_milliseconds
from .dto import (
    CreateMaterialCategoryCommand,
    MaterialCategoryListQuery,
    UpdateMaterialCategoryCommand,
)
from .ports import MaterialCategoryRepository


def _not_found() -> MaterialCategoryNotFoundError:
    return MaterialCategoryNotFoundError("Material category not found")


@dataclass(slots=True)
class CreateMaterialCategoryUseCase:
    repository: MaterialCategoryRepository

    def execute(self, command: CreateMaterialCategoryCommand) -> MaterialCategory:
        return self.repository.create_material_category(
            MaterialCategory(
                material_category_id=uuid4(),
                name=command.name,
                created_by=command.created_by,
                created_at=utc_epoch_milliseconds(),
                parent_id=command.parent_id,
            )
        )


@dataclass(slots=True)
class GetMaterialCategoryUseCase:
    repository: MaterialCategoryRepository

    def execute(self, material_category_id: UUID) -> MaterialCategory:
        category = self.repository.get_material_category(material_category_id)
        if category is None:
            raise _not_found()
        return category


@dataclass(slots=True)
class ListMaterialCategoriesUseCase:
    repository: MaterialCategoryRepository

    def execute(self, query: MaterialCategoryListQuery) -> list[MaterialCategory]:
        return self.repository.list_material_categories(query)


@dataclass(slots=True)
class UpdateMaterialCategoryUseCase:
    repository: MaterialCategoryRepository

    def execute(self, command: UpdateMaterialCategoryCommand) -> MaterialCategory:
        if command.name is not None and not command.name.strip():
            raise MaterialCategoryValidationError(
                "Material category name must be a non-empty string."
            )
        result = self.repository.update_material_category(
            command.material_category_id,
            name=command.name.strip() if command.name is not None else None,
            parent_id=command.parent_id,
            move=command.parent_id_is_set,
        )
        if result is None:
            raise _not_found()
        return result


@dataclass(slots=True)
class DeleteMaterialCategoryUseCase:
    repository: MaterialCategoryRepository

    def execute(self, material_category_id: UUID, *, hard: bool) -> MaterialCategory:
        result = self.repository.delete_material_category(material_category_id, hard=hard)
        if result is None:
            raise _not_found()
        return result
