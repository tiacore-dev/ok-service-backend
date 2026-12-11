"""Batched lookups for compact catalog references in list responses (OK-184).

Every method is one query (plus one recursive category query for catalog
rows), whatever the number of ids. Soft-deleted rows are returned: the
references are historical.
"""

from app.database.managers.abstract_manager import BaseDBManager
from app.database.managers.materials_manager import (
    material_category_paths,
    work_category_paths,
)
from app.database.models import (
    KeyPermissionTypeRelations,
    Materials,
    MeasurementUnits,
    PermissionTypes,
    ProjectMaterials,
    ProjectWorks,
    Works,
)


def _ids(values):
    return list({value for value in values if value is not None})


def _refs(session, model, pk, category_column, paths_of, ids):
    # Plain columns only: no ORM entity, so no eager-loaded prices or relations.
    rows = (
        session.query(
            pk, model.name, category_column,
            MeasurementUnits.measurement_unit_id, MeasurementUnits.name,
        )
        .outerjoin(
            MeasurementUnits,
            MeasurementUnits.measurement_unit_id == model.measurement_unit,
        )
        .filter(pk.in_(ids))
        .all()
    )
    paths = paths_of(session, (row[2] for row in rows))
    return {
        row_id: {
            "id": str(row_id),
            "name": name,
            "measurement_unit": (
                {"id": str(unit_id), "name": unit_name} if unit_id is not None else None
            ),
            "category_path": [
                {"id": str(item_id), "name": item_name}
                for item_id, item_name in paths.get(category_id, [])
            ],
        }
        for row_id, name, category_id, unit_id, unit_name in rows
    }


class CatalogRefsManager(BaseDBManager):
    @property
    def model(self):
        return Works

    def works(self, ids):
        """Map work id to its compact reference dict."""
        ids = _ids(ids)
        if not ids:
            return {}
        with self.session_scope() as session:
            return _refs(
                session, Works, Works.work_id, Works.category, work_category_paths, ids
            )

    def materials(self, ids):
        """Map material id to its compact reference dict."""
        ids = _ids(ids)
        if not ids:
            return {}
        with self.session_scope() as session:
            return _refs(
                session, Materials, Materials.material_id, Materials.category_id,
                material_category_paths, ids,
            )

    def project_works(self, ids):
        """Map project work id to ``(project_work_name, work_id)``."""
        ids = _ids(ids)
        if not ids:
            return {}
        with self.session_scope() as session:
            rows = (
                session.query(
                    ProjectWorks.project_work_id,
                    ProjectWorks.project_work_name,
                    ProjectWorks.work,
                )
                .filter(ProjectWorks.project_work_id.in_(ids))
                .all()
            )
            return {row_id: (name, work) for row_id, name, work in rows}

    def project_materials(self, ids):
        """Map project material id to ``(name, material, quantity, project_work)``."""
        ids = _ids(ids)
        if not ids:
            return {}
        with self.session_scope() as session:
            rows = (
                session.query(
                    ProjectMaterials.project_material_id,
                    ProjectMaterials.project_material_name,
                    ProjectMaterials.material,
                    ProjectMaterials.quantity,
                    ProjectMaterials.project_work,
                )
                .filter(ProjectMaterials.project_material_id.in_(ids))
                .all()
            )
            return {row[0]: tuple(row[1:]) for row in rows}

    def api_key_permissions(self, api_key_id):
        """Permission descriptions (``"GET /works/all"``) granted to an API key."""
        with self.session_scope() as session:
            rows = (
                session.query(PermissionTypes.description)
                .join(
                    KeyPermissionTypeRelations,
                    KeyPermissionTypeRelations.permission_type_id
                    == PermissionTypes.permission_type_id,
                )
                .filter(KeyPermissionTypeRelations.api_key_id == api_key_id)
                .all()
            )
            return {description for (description,) in rows}
