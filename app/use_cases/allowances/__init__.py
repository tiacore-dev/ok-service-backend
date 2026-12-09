"""Allowance catalog and specification availability scenarios (OK-161)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Protocol
from uuid import UUID, uuid4

from app.domain.allowances import (
    Allowance,
    AllowanceNotFoundError,
    AllowanceValidationError,
)

from ..time_utils import utc_epoch_milliseconds


@dataclass(frozen=True, slots=True)
class CreateAllowanceCommand:
    name: str
    type: str
    value: Decimal
    created_by: UUID
    is_active: bool = True


@dataclass(frozen=True, slots=True)
class UpdateAllowanceCommand:
    allowance_id: UUID
    updated_by: UUID
    name: str | None = None
    type: str | None = None
    value: Decimal | None = None
    is_active: bool | None = None


@dataclass(frozen=True, slots=True)
class AllowanceListQuery:
    offset: int = 0
    limit: int | None = 1000
    name: str | None = None
    type: str | None = None
    is_active: bool | None = None
    project_id: UUID | None = None


class AllowanceRepository(Protocol):
    def create_allowance(self, allowance: Allowance) -> Allowance: ...

    def get_allowance(self, allowance_id: UUID) -> Allowance | None: ...

    def update_allowance(self, command: UpdateAllowanceCommand) -> Allowance | None: ...

    def list_allowances(self, query: AllowanceListQuery) -> list[Allowance]: ...

    def set_project_allowances(
        self, project_id: UUID, allowance_ids: list[UUID], created_by: UUID
    ) -> list[UUID]: ...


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

    def set_project_allowances(
        self, project_id: UUID, allowance_ids: list[UUID], actor_id: UUID
    ) -> list[UUID]:
        return self.repository.set_project_allowances(
            project_id, sorted(set(allowance_ids), key=str), actor_id
        )


__all__ = [
    "AllowanceListQuery",
    "AllowanceRepository",
    "AllowanceUseCases",
    "CreateAllowanceCommand",
    "UpdateAllowanceCommand",
]
