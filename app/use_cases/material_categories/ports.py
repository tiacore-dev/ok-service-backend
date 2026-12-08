from __future__ import annotations

from typing import Protocol
from uuid import UUID

from app.domain.material_categories import MaterialCategory

from .dto import MaterialCategoryListQuery


class MaterialCategoryRepository(Protocol):
    """Writes validate the hierarchy and persist atomically under one lock."""

    def create_material_category(self, material_category: MaterialCategory) -> MaterialCategory: ...

    def get_material_category(self, material_category_id: UUID) -> MaterialCategory | None: ...

    def update_material_category(
        self,
        material_category_id: UUID,
        *,
        name: str | None,
        parent_id: UUID | None,
        move: bool,
    ) -> MaterialCategory | None: ...

    def delete_material_category(
        self, material_category_id: UUID, *, hard: bool
    ) -> MaterialCategory | None: ...

    def list_material_categories(
        self, query: MaterialCategoryListQuery
    ) -> list[MaterialCategory]: ...
