from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from .errors import MaterialCategoryHierarchyError, MaterialCategoryValidationError


@dataclass(frozen=True, slots=True)
class MaterialCategory:
    material_category_id: UUID
    name: str
    created_by: UUID
    created_at: int
    deleted: bool = False
    parent_id: UUID | None = None

    def __post_init__(self) -> None:
        if self.parent_id is not None and self.parent_id == self.material_category_id:
            raise MaterialCategoryHierarchyError(
                "Material category cannot be its own parent."
            )
        if not isinstance(self.name, str) or not self.name.strip():
            raise MaterialCategoryValidationError(
                "Material category name must be a non-empty string."
            )
        object.__setattr__(self, "name", self.name.strip())
