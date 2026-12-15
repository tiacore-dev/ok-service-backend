from __future__ import annotations

from typing import Any

from app.adapters._typing import require_uuid, to_uuid
from app.domain.materials import Material


def _measurement_unit_id(value: Any):
    if isinstance(value, dict):
        return require_uuid(value.get("measurement_unit_id"), "measurement_unit_id")
    return value


def material_dict_to_entity(payload: dict[str, Any]) -> Material:
    return Material(
        material_id=require_uuid(payload["material_id"], "material_id"),
        name=str(payload["name"]),
        measurement_unit=payload.get("measurement_unit"),
        created_by=require_uuid(payload["created_by"], "created_by"),
        created_at=int(payload["created_at"]),
        deleted=bool(payload["deleted"]),
        category_id=to_uuid(payload.get("category_id")),
        category_path=tuple(payload.get("category_path", ())),
    )


def material_entity_to_create_payload(material: Material) -> dict[str, Any]:
    return {
        "material_id": material.material_id,
        "name": material.name,
        "measurement_unit": _measurement_unit_id(material.measurement_unit),
        "created_by": material.created_by,
        "created_at": material.created_at,
        "deleted": material.deleted,
        "category_id": material.category_id,
    }


def material_entity_to_response(material: Material) -> dict[str, Any]:
    return {
        "material_id": str(material.material_id),
        "name": material.name,
        "measurement_unit": material.measurement_unit,
        "created_by": str(material.created_by),
        "created_at": material.created_at,
        "deleted": material.deleted,
        "category_id": str(material.category_id) if material.category_id else None,
        "category_path": [
            {"id": str(category_id), "name": name}
            for category_id, name in material.category_path
        ],
    }
