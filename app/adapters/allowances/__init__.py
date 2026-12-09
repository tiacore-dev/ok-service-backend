from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.adapters._typing import require_uuid, to_uuid
from app.database.managers.allowances_manager import AllowancesManager
from app.domain.allowances import Allowance
from app.use_cases.allowances import (
    AllowanceListQuery,
    AllowanceRepository,
    UpdateAllowanceCommand,
)


def allowance_dict_to_entity(payload: dict[str, Any]) -> Allowance:
    return Allowance(
        allowance_id=require_uuid(payload["allowance_id"], "allowance_id"),
        name=str(payload["name"]),
        type=str(payload["type"]),
        value=Decimal(payload["value"]),
        is_active=bool(payload["is_active"]),
        created_by=require_uuid(payload["created_by"], "created_by"),
        created_at=int(payload["created_at"]),
        updated_by=to_uuid(payload.get("updated_by")),
        updated_at=payload.get("updated_at"),
    )


def allowance_entity_to_response(allowance: Allowance) -> dict[str, Any]:
    return {
        "allowance_id": str(allowance.allowance_id),
        "name": allowance.name,
        "type": allowance.type,
        "value": allowance.value,
        "is_active": allowance.is_active,
        "created_by": str(allowance.created_by),
        "created_at": allowance.created_at,
        "updated_by": str(allowance.updated_by) if allowance.updated_by else None,
        "updated_at": allowance.updated_at,
    }


@dataclass(slots=True)
class SQLAlchemyAllowanceRepository(AllowanceRepository):
    manager: AllowancesManager = field(default_factory=AllowancesManager)

    def create_allowance(self, allowance: Allowance) -> Allowance:
        return allowance_dict_to_entity(
            self.manager.add_allowance(
                allowance_id=allowance.allowance_id,
                name=allowance.name,
                type=allowance.type,
                value=allowance.value,
                is_active=allowance.is_active,
                created_by=allowance.created_by,
                created_at=allowance.created_at,
            )
        )

    def get_allowance(self, allowance_id: UUID) -> Allowance | None:
        record = self.manager.get_by_id(allowance_id)
        return None if record is None else allowance_dict_to_entity(record)

    def update_allowance(self, command: UpdateAllowanceCommand) -> Allowance | None:
        record = self.manager.update_allowance(
            command.allowance_id,
            name=command.name,
            type=command.type,
            value=command.value,
            is_active=command.is_active,
            updated_by=command.updated_by,
        )
        return None if record is None else allowance_dict_to_entity(record)

    def list_allowances(self, query: AllowanceListQuery) -> list[Allowance]:
        return [
            allowance_dict_to_entity(record)
            for record in self.manager.list_allowances(
                offset=query.offset,
                limit=query.limit,
                name=query.name,
                type=query.type,
                is_active=query.is_active,
                project_id=query.project_id,
            )
        ]

    def set_project_allowances(
        self, project_id: UUID, allowance_ids: list[UUID], created_by: UUID
    ) -> list[UUID]:
        return self.manager.set_project_allowances(project_id, allowance_ids, created_by)


__all__ = [
    "SQLAlchemyAllowanceRepository",
    "allowance_dict_to_entity",
    "allowance_entity_to_response",
]
