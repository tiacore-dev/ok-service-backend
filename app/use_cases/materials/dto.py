from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class CreateMaterialCommand:
    name: str
    created_by: UUID
    measurement_unit: UUID | None = None
    category_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class UpdateMaterialCommand:
    material_id: UUID
    name: str | None = None
    measurement_unit: UUID | None = None
    deleted: bool | None = None
    # Omitted keeps the category; set with ``None`` removes it.
    category_id: UUID | None = None
    category_id_is_set: bool = False


@dataclass(frozen=True, slots=True)
class MaterialListQuery:
    offset: int = 0
    limit: int | None = None
    sort_by: str = "created_at"
    sort_order: str = "desc"
    name: str | None = None
    measurement_unit: UUID | None = None
    deleted: bool | None = None
    category_id: UUID | None = None
    category_id_is_null: bool = False
