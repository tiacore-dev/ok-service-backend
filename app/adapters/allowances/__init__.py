from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.adapters._typing import require_uuid, to_uuid
from app.database.managers.allowances_manager import AllowancesManager
from app.domain.allowances import Allowance, EmployeeAllowance
from app.use_cases.allowances import (
    AllowanceListQuery,
    AllowanceRepository,
    EmployeeAllowanceListQuery,
    EmployeeAllowanceRepository,
    EmployeeAllowanceView,
    UpdateAllowanceCommand,
    UpdateEmployeeAllowanceCommand,
)


def allowance_dict_to_entity(payload: dict[str, Any]) -> Allowance:
    return Allowance(
        allowance_id=require_uuid(payload["allowance_id"], "allowance_id"),
        name=str(payload["name"]),
        type=str(payload["type"]),
        value=Decimal(payload["value"]),
        is_active=bool(payload["is_active"]),
        is_default=bool(payload["is_default"]),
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
        "is_default": allowance.is_default,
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
                is_default=allowance.is_default,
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
            is_default=command.is_default,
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
                available_for_project_id=query.available_for_project_id,
            )
        ]

    def set_project_allowances(
        self, project_id: UUID, allowance_ids: list[UUID], created_by: UUID
    ) -> list[UUID]:
        return self.manager.set_project_allowances(project_id, allowance_ids, created_by)

    def get_project_leader_id(self, project_id: UUID) -> UUID | None:
        return self.manager.get_project_leader_id(project_id)


def employee_allowance_dict_to_view(payload: dict[str, Any]) -> EmployeeAllowanceView:
    return EmployeeAllowanceView(
        assignment=EmployeeAllowance(
            employee_allowance_id=require_uuid(
                payload["employee_allowance_id"], "employee_allowance_id"
            ),
            user_id=require_uuid(payload["user_id"], "user_id"),
            allowance_id=require_uuid(payload["allowance_id"], "allowance_id"),
            start_date=int(payload["start_date"]),
            end_date=int(payload["end_date"]),
            created_by=require_uuid(payload["created_by"], "created_by"),
            created_at=int(payload["created_at"]),
            cancelled=bool(payload["cancelled"]),
            cancelled_at=payload["cancelled_at"],
            cancelled_by=to_uuid(payload["cancelled_by"]),
            updated_by=to_uuid(payload["updated_by"]),
            updated_at=payload["updated_at"],
        ),
        allowance=allowance_dict_to_entity(payload["allowance"]),
        user_name=str(payload["user_name"]),
    )


def employee_allowance_view_to_response(view: EmployeeAllowanceView) -> dict[str, Any]:
    item = view.assignment

    def text(value: UUID | None) -> str | None:
        return None if value is None else str(value)

    return {
        "employee_allowance_id": str(item.employee_allowance_id),
        "user": str(item.user_id),
        "user_name": view.user_name,
        "allowance_id": str(item.allowance_id),
        "start_date": item.start_date,
        "end_date": item.end_date,
        "cancelled": item.cancelled,
        "cancelled_at": item.cancelled_at,
        "cancelled_by": text(item.cancelled_by),
        "created_at": item.created_at,
        "created_by": str(item.created_by),
        "updated_at": item.updated_at,
        "updated_by": text(item.updated_by),
        "allowance": allowance_entity_to_response(view.allowance),
    }


@dataclass(slots=True)
class SQLAlchemyEmployeeAllowanceRepository(EmployeeAllowanceRepository):
    manager: AllowancesManager = field(default_factory=AllowancesManager)

    def create(self, assignment: EmployeeAllowance) -> EmployeeAllowanceView:
        return employee_allowance_dict_to_view(
            self.manager.add_employee_allowance(
                user_id=assignment.user_id,
                allowance_id=assignment.allowance_id,
                created_by=assignment.created_by,
                employee_allowance_id=assignment.employee_allowance_id,
                start_date=assignment.start_date,
                end_date=assignment.end_date,
                created_at=assignment.created_at,
            )
        )

    def get(self, employee_allowance_id: UUID) -> EmployeeAllowanceView | None:
        record = self.manager.get_employee_allowance(employee_allowance_id)
        return None if record is None else employee_allowance_dict_to_view(record)

    def update_period(self, command: UpdateEmployeeAllowanceCommand) -> EmployeeAllowanceView:
        return employee_allowance_dict_to_view(
            self.manager.update_employee_allowance_period(
                command.employee_allowance_id,
                updated_by=command.updated_by,
                start_date=command.start_date,
                end_date=command.end_date,
            )
        )

    def cancel(self, employee_allowance_id: UUID, actor_id: UUID) -> EmployeeAllowanceView:
        return employee_allowance_dict_to_view(
            self.manager.cancel_employee_allowance(employee_allowance_id, actor_id)
        )

    def list(self, query: EmployeeAllowanceListQuery) -> list[EmployeeAllowanceView]:
        return [
            employee_allowance_dict_to_view(record)
            for record in self.manager.list_employee_allowances(
                offset=query.offset,
                limit=query.limit,
                user_id=query.user_id,
                allowance_id=query.allowance_id,
                cancelled=query.cancelled,
                date_from=query.date_from,
                date_to=query.date_to,
            )
        ]


__all__ = [
    "SQLAlchemyAllowanceRepository",
    "SQLAlchemyEmployeeAllowanceRepository",
    "allowance_dict_to_entity",
    "allowance_entity_to_response",
    "employee_allowance_view_to_response",
]
