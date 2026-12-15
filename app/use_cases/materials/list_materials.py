from __future__ import annotations

from dataclasses import dataclass

from app.domain.materials import Material

from .dto import MaterialListQuery
from .ports import MaterialRepository


@dataclass(slots=True)
class ListMaterialsUseCase:
    repository: MaterialRepository

    def execute(self, query: MaterialListQuery) -> tuple[int, list[Material]]:
        """Return the total matching count (before offset/limit) and the page."""
        return self.repository.count_materials(query), self.repository.list_materials(query)
