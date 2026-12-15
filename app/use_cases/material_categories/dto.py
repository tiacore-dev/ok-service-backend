from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class CreateMaterialCategoryCommand:
    name: str
    created_by: UUID
    parent_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class UpdateMaterialCategoryCommand:
    material_category_id: UUID
    name: str | None = None
    parent_id: UUID | None = None
    parent_id_is_set: bool = False


@dataclass(frozen=True, slots=True)
class MaterialCategoryListQuery:
    offset: int = 0
    limit: int | None = 1000
    sort_by: str = "created_at"
    sort_order: str = "desc"
    name: str | None = None
    deleted: bool | None = None
