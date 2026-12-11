"""Add compact catalog references to serialized rows (OK-184).

Rows keep every existing field; ``*_info`` keys are added next to them.
Lookups are batched for the whole page: at most six queries (seven with an
API key) whatever the number of rows.
"""

from __future__ import annotations

from typing import Any

from flask import g

from app.adapters._typing import to_uuid
from app.database.managers.catalog_refs_manager import CatalogRefsManager

# An API key sees a reference only with the permission of the catalog it comes from.
WORKS = "GET /works/all"
MATERIALS = "GET /materials/all"
PROJECT_WORKS = "GET /project_works/all"
PROJECT_MATERIALS = "GET /project_materials/all"


def _granted(manager: CatalogRefsManager) -> set[str] | None:
    """None means "everything": JWT users may read all catalogs."""
    if not getattr(g, "auth_via_api_key", False):
        return None
    return manager.api_key_permissions(to_uuid(g.api_key_id))


def with_catalog_refs(
    rows: list[dict[str, Any]],
    *,
    work: str | None = None,
    material: str | None = None,
    project_work: str | None = None,
    project_material: str | None = None,
) -> list[dict[str, Any]]:
    """Each keyword names the row key that holds the referenced id.

    Adds ``work_info`` / ``material_info`` / ``project_work_info`` /
    ``project_material_info``; a missing or inaccessible reference is ``None``.
    """
    manager = CatalogRefsManager()
    granted = _granted(manager)

    def allowed(permission: str) -> bool:
        return granted is None or permission in granted

    def ids(key: str | None):
        return [to_uuid(row.get(key)) for row in rows] if key else []

    project_works = (
        manager.project_works(ids(project_work)) if allowed(PROJECT_WORKS) else {}
    )
    project_materials = (
        manager.project_materials(ids(project_material))
        if allowed(PROJECT_MATERIALS)
        else {}
    )
    works = (
        manager.works([*ids(work), *(item[1] for item in project_works.values())])
        if allowed(WORKS)
        else {}
    )
    materials = (
        manager.materials(
            [*ids(material), *(item[1] for item in project_materials.values())]
        )
        if allowed(MATERIALS)
        else {}
    )

    for row in rows:
        if work:
            row["work_info"] = works.get(to_uuid(row.get(work)))
        if material:
            row["material_info"] = materials.get(to_uuid(row.get(material)))
        if project_work:
            found = project_works.get(to_uuid(row.get(project_work)))
            row["project_work_info"] = None if found is None else {
                "project_work_id": str(row[project_work]),
                "project_work_name": found[0],
                "work": str(found[1]),
                "work_info": works.get(to_uuid(found[1])),
            }
        if project_material:
            found = project_materials.get(to_uuid(row.get(project_material)))
            row["project_material_info"] = None if found is None else {
                "project_material_id": str(row[project_material]),
                "project_material_name": found[0],
                "material": str(found[1]),
                "planned_quantity": float(found[2]),
                "project_work": str(found[3]) if found[3] is not None else None,
                "material_info": materials.get(to_uuid(found[1])),
            }
    return rows
