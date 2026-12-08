from __future__ import annotations

from dataclasses import dataclass
from uuid import uuid4

from app.domain.materials import Material

from ..time_utils import utc_epoch_milliseconds
from .dto import CreateMaterialCommand
from .ports import MaterialRepository


@dataclass(slots=True)
class CreateMaterialUseCase:
    repository: MaterialRepository

    def execute(self, command: CreateMaterialCommand) -> Material:
        material = Material(
            material_id=uuid4(),
            name=command.name,
            measurement_unit=command.measurement_unit,
            created_by=command.created_by,
            created_at=utc_epoch_milliseconds(),
            deleted=False,
            category_id=command.category_id,
        )
        return self.repository.create_material(material)
