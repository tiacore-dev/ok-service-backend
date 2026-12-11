from __future__ import annotations

from dataclasses import dataclass

from app.domain.works import Work

from .dto import WorkListQuery
from .ports import WorkRepository


@dataclass(slots=True)
class ListWorksUseCase:
    repository: WorkRepository

    def execute(self, query: WorkListQuery) -> tuple[int, list[Work]]:
        """Return the total matching count (before offset/limit) and the page."""
        return self.repository.count_works(query), self.repository.list_works(query)
