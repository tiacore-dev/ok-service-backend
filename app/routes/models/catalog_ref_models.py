"""Compact catalog references shared by list/view responses (OK-184)."""

from flask_restx import Model, fields

catalog_ref_unit_model = Model(
    "CatalogRefMeasurementUnit",
    {
        "id": fields.String(required=True, description="Measurement unit ID"),
        "name": fields.String(required=True, description="Measurement unit name"),
    },
)

catalog_ref_category_model = Model(
    "CatalogRefCategory",
    {
        "id": fields.String(required=True, description="Category ID"),
        "name": fields.String(required=True, description="Category name"),
    },
)


def _catalog_item(name, what):
    return Model(
        name,
        {
            "id": fields.String(required=True, description=f"Catalog {what} ID"),
            "name": fields.String(
                required=True, description=f"Current catalog {what} name"
            ),
            "measurement_unit": fields.Nested(
                catalog_ref_unit_model, allow_null=True, description="Unit, or null"
            ),
            "category_path": fields.List(
                fields.Nested(catalog_ref_category_model),
                description="Root-to-leaf categories; empty if uncategorized",
            ),
        },
    )


work_info_model = _catalog_item("WorkInfo", "work")
material_info_model = _catalog_item("MaterialInfo", "material")

project_work_info_model = Model(
    "ProjectWorkInfo",
    {
        "project_work_id": fields.String(required=True),
        "project_work_name": fields.String(
            allow_null=True, description="Specification's own work name"
        ),
        "work": fields.String(required=True, description="Catalog work ID"),
        "work_info": fields.Nested(work_info_model, allow_null=True),
    },
)

project_material_info_model = Model(
    "ProjectMaterialInfo",
    {
        "project_material_id": fields.String(required=True),
        "project_material_name": fields.String(
            allow_null=True, description="Specification's own material name"
        ),
        "material": fields.String(required=True, description="Catalog material ID"),
        "planned_quantity": fields.Float(
            description="Planned quantity of the specification row, "
            "not the actual consumption of this record"
        ),
        "project_work": fields.String(
            allow_null=True, description="Linked project work ID, or null"
        ),
        "material_info": fields.Nested(material_info_model, allow_null=True),
    },
)

catalog_ref_models = (
    catalog_ref_unit_model,
    catalog_ref_category_model,
    work_info_model,
    material_info_model,
    project_work_info_model,
    project_material_info_model,
)


def register_catalog_ref_models(namespace):
    for model in catalog_ref_models:
        namespace.models[model.name] = model
