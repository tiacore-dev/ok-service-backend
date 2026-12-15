"""Allowance catalog, specification availability (OK-161) and employee periods (OK-162)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Protocol
from uuid import UUID, uuid4

from app.domain.allowances import (
    Allowance,
    AllowanceForbiddenError,
    AllowanceNotFoundError,
    AllowanceValidationError,
    EmployeeAllowance,
)

from ..time_utils import utc_epoch_milliseconds


@dataclass(frozen=True, slots=True)
class CreateAllowanceCommand:
    name: str
    type: str
    value: Decimal
    created_by: UUID
    is_active: bool = True
    is_default: bool = False


@dataclass(frozen=True, slots=True)
class UpdateAllowanceCommand:
    allowance_id: UUID
    updated_by: UUID
    name: str | None = None
    type: str | None = None
    value: Decimal | None = None
    is_active: bool | None = None
    is_default: bool | None = None


@dataclass(frozen=True, slots=True)
class AllowanceListQuery:
    offset: int = 0
    limit: int | None = 1000
    name: str | None = None
    type: str | None = None
    is_active: bool | None = None
    project_id: UUID | None = None
    available_for_project_id: UUID | None = None


class AllowanceRepository(Protocol):
    def create_allowance(self, allowance: Allowance) -> Allowance: ...

    def get_allowance(self, allowance_id: UUID) -> Allowance | None: ...

    def update_allowance(self, command: UpdateAllowanceCommand) -> Allowance | None: ...

    def list_allowances(self, query: AllowanceListQuery) -> list[Allowance]: ...

    def set_project_allowances(
        self, project_id: UUID, allowance_ids: list[UUID], created_by: UUID
    ) -> list[UUID]: ...

    def get_project_leader_id(self, project_id: UUID) -> UUID | None: ...


@dataclass(slots=True)
class AllowanceUseCases:
    repository: AllowanceRepository

    def create(self, command: CreateAllowanceCommand) -> Allowance:
        return self.repository.create_allowance(
            Allowance(
                allowance_id=uuid4(),
                name=command.name,
                type=command.type,
                value=command.value,
                is_active=command.is_active,
                is_default=command.is_default,
                created_by=command.created_by,
                created_at=utc_epoch_milliseconds(),
            )
        )

    def get(self, allowance_id: UUID) -> Allowance:
        allowance = self.repository.get_allowance(allowance_id)
        if allowance is None:
            raise AllowanceNotFoundError("Allowance not found")
        return allowance

    def list(self, query: AllowanceListQuery) -> list[Allowance]:
        return self.repository.list_allowances(query)

    def update(self, command: UpdateAllowanceCommand) -> Allowance:
        """Change the catalog; snapshots already applied to shifts never change."""
        if command.name is not None:
            name = command.name.strip()
            if not name or len(name) > 255:
                raise AllowanceValidationError(
                    "Field 'name' must be a non-empty string of at most 255 characters."
                )
            command = replace(command, name=name)
        updated = self.repository.update_allowance(command)
        if updated is None:
            raise AllowanceNotFoundError("Allowance not found")
        return updated

    def ensure_project_access(self, project_id: UUID, role: str, user_id: UUID) -> None:
        """Explicit specification links: admin and manager any, a leader only his own.

        Selection for shifts (`available_for_project_id`) is not checked here.
        """
        if role in {"admin", "manager"}:
            return
        if role == "project-leader" and self.repository.get_project_leader_id(project_id) == user_id:
            return
        raise AllowanceForbiddenError("Forbidden")

    def set_project_allowances(
        self, project_id: UUID, allowance_ids: list[UUID], actor_id: UUID
    ) -> list[UUID]:
        return self.repository.set_project_allowances(
            project_id, sorted(set(allowance_ids), key=str), actor_id
        )


@dataclass(frozen=True, slots=True)
class CreateEmployeeAllowanceCommand:
    user_id: UUID
    allowance_id: UUID
    start_date: int
    end_date: int
    created_by: UUID


@dataclass(frozen=True, slots=True)
class UpdateEmployeeAllowanceCommand:
    employee_allowance_id: UUID
    updated_by: UUID
    start_date: int | None = None
    end_date: int | None = None


@dataclass(frozen=True, slots=True)
class EmployeeAllowanceListQuery:
    offset: int = 0
    limit: int | None = 1000
    user_id: UUID | None = None
    allowance_id: UUID | None = None
    cancelled: bool | None = None
    date_from: int | None = None
    date_to: int | None = None


@dataclass(frozen=True, slots=True)
class EmployeeAllowanceView:
    """Assignment with its catalog allowance and employee name, read in one query."""

    assignment: EmployeeAllowance
    allowance: Allowance
    user_name: str


class EmployeeAllowanceRepository(Protocol):
    def create(self, assignment: EmployeeAllowance) -> EmployeeAllowanceView: ...

    def get(self, employee_allowance_id: UUID) -> EmployeeAllowanceView | None: ...

    def update_period(self, command: UpdateEmployeeAllowanceCommand) -> EmployeeAllowanceView: ...

    def cancel(self, employee_allowance_id: UUID, actor_id: UUID) -> EmployeeAllowanceView: ...

    def list(self, query: EmployeeAllowanceListQuery) -> list[EmployeeAllowanceView]: ...


@dataclass(slots=True)
class EmployeeAllowanceUseCases:
    """Allowance periods of employees; they never change already created shifts."""

    repository: EmployeeAllowanceRepository

    def create(self, command: CreateEmployeeAllowanceCommand) -> EmployeeAllowanceView:
        # The entity validates the period; the repository checks employee and
        # allowance under locks. Specification availability is checked per shift.
        return self.repository.create(
            EmployeeAllowance(
                employee_allowance_id=uuid4(),
                user_id=command.user_id,
                allowance_id=command.allowance_id,
                start_date=command.start_date,
                end_date=command.end_date,
                created_by=command.created_by,
                created_at=utc_epoch_milliseconds(),
            )
        )

    def get(self, employee_allowance_id: UUID) -> EmployeeAllowanceView:
        view = self.repository.get(employee_allowance_id)
        if view is None:
            raise AllowanceNotFoundError("Employee allowance not found")
        return view

    def list(self, query: EmployeeAllowanceListQuery) -> list[EmployeeAllowanceView]:
        return self.repository.list(query)

    def update(self, command: UpdateEmployeeAllowanceCommand) -> EmployeeAllowanceView:
        if command.start_date is None and command.end_date is None:
            raise AllowanceValidationError("Nothing to update: give start_date or end_date.")
        return self.repository.update_period(command)

    def cancel(self, employee_allowance_id: UUID, actor_id: UUID) -> EmployeeAllowanceView:
        return self.repository.cancel(employee_allowance_id, actor_id)


__all__ = [
    "AllowanceListQuery",
    "AllowanceRepository",
    "AllowanceUseCases",
    "CreateAllowanceCommand",
    "CreateEmployeeAllowanceCommand",
    "EmployeeAllowanceListQuery",
    "EmployeeAllowanceRepository",
    "EmployeeAllowanceUseCases",
    "EmployeeAllowanceView",
    "UpdateAllowanceCommand",
    "UpdateEmployeeAllowanceCommand",
]
