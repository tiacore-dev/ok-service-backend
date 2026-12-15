from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from uuid import UUID

from .errors import ProjectMaterialValidationError


@dataclass(frozen=True, slots=True)
class ProjectMaterial:
    project_material_id: UUID
    project: UUID
    material: UUID
    quantity: Decimal
    created_by: UUID
    created_at: int
    project_material_name: str | None = None
    price: Decimal | None = None
    summ: Decimal | None = None
    project_work: UUID | None = None
    # Catalog name of ``material``, read-only; filled by the repository on reads.
    material_name: str | None = None
    # Unit name of the catalog material (OK-178), read-only like material_name.
    measurement_unit: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "quantity", Decimal(str(self.quantity)))
        object.__setattr__(self, "created_at", int(self.created_at))
        if self.price is not None:
            object.__setattr__(self, "price", Decimal(str(self.price)))
        if self.summ is not None:
            object.__setattr__(self, "summ", Decimal(str(self.summ)))
        if self.quantity <= 0:
            raise ProjectMaterialValidationError("Project material quantity must be positive.")

    def with_updates(self, **changes) -> "ProjectMaterial":
        return replace(self, **changes)
