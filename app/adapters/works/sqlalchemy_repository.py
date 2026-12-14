from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.adapters._typing import normalize_result
from app.database.managers.works_managers import WorksManager
from app.database.models import Works
from app.domain.works import Work
from app.use_cases.works.dto import WorkListQuery
from app.use_cases.works.ports import WorkRepository

from .mappers import work_dict_to_entity, work_entity_to_create_payload


@dataclass(slots=True)
class SQLAlchemyWorkRepository(WorkRepository):
    manager: WorksManager = field(default_factory=WorksManager)

    def create_work(self, work: Work) -> Work:
        created = self.manager.add(**work_entity_to_create_payload(work))
        record = normalize_result(created)
        if record is None:
            raise ValueError("Work creation did not return a record")
        return work_dict_to_entity(record)

    def get_work(self, work_id: UUID) -> Work | None:
        record = normalize_result(self.manager.get_by_id(work_id))
        if record is None:
            return None
        return work_dict_to_entity(record)

    def update_work(self, work: Work) -> Work | None:
        payload = work_entity_to_create_payload(work)
        updated = self.manager.update(
            record_id=work.work_id,
            name=work.name,
            category=payload["category"],
            measurement_unit=payload["measurement_unit"],
            deleted=work.deleted,
        )
        record = normalize_result(updated)
        if record is None:
            return None
        return work_dict_to_entity(record)

    def delete_work(self, work_id: UUID) -> bool:
        deleted = self.manager.delete(work_id)
        return deleted is not None

    @staticmethod
    def _filters(query: WorkListQuery) -> dict[str, Any]:
        return {
            "name": query.name,
            "measurement_unit": query.measurement_unit,
            "deleted": query.deleted,
            "category": query.category,
            "conditions": (Works.category.is_(None),) if query.category_is_null else None,
        }

    def list_works(self, query: WorkListQuery) -> list[Work]:
        records = self.manager.get_all_filtered(
            offset=query.offset,
            limit=query.limit,
            sort_by=query.sort_by,
            sort_order=query.sort_order,
            **self._filters(query),
        )
        return [work_dict_to_entity(record) for record in records]

    def count_works(self, query: WorkListQuery) -> int:
        return self.manager.count_filtered(**self._filters(query))
