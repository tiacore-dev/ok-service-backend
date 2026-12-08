from __future__ import annotations

from dataclasses import dataclass, replace

from app.domain.materials import Material, MaterialNotFoundError

from .dto import UpdateMaterialCommand
from .ports import MaterialRepository


@dataclass(slots=True)
class UpdateMaterialUseCase:
    repository: MaterialRepository

    def execute(self, command: UpdateMaterialCommand) -> Material:
        current = self.repository.get_material(command.material_id)
        if current is None:
            raise MaterialNotFoundError("Material not found")

        name = command.name
        measurement_unit = command.measurement_unit
        deleted = command.deleted

        if (
            name is None
            and measurement_unit is None
            and deleted is None
            and not command.category_id_is_set
        ):
            return current

        updated = current.with_updates(
            name=name,
            measurement_unit=measurement_unit,
            deleted=deleted,
        )
        if command.category_id_is_set:
            updated = replace(updated, category_id=command.category_id)
        result = self.repository.update_material(
            updated, update_category=command.category_id_is_set
        )
        if result is None:
            raise MaterialNotFoundError("Material not found")
        return result
