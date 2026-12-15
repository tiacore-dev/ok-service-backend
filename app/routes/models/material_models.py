from flask_restx import Model, fields, reqparse

from app.routes.models.measurement_unit_models import measurement_unit_model
from app.schemas.material_schemas import MaterialCreateSchema, MaterialEditSchema
from app.utils.helpers import generate_swagger_model

material_create_model = generate_swagger_model(MaterialCreateSchema(), "MaterialCreate")
material_edit_model = generate_swagger_model(MaterialEditSchema(), "MaterialEdit")

material_category_path_item_model = Model(
    "MaterialCategoryPathItem",
    {
        "id": fields.String(required=True, description="ID of the material category"),
        "name": fields.String(required=True, description="Name of the material category"),
    },
)

material_model = Model(
    "Material",
    {
        "material_id": fields.String(required=True, description="ID of the material"),
        "name": fields.String(required=True, description="Name of the material"),
        "measurement_unit": fields.Nested(
            measurement_unit_model, required=False, allow_none=True
        ),
        "created_at": fields.Integer(
            required=True, description="Unix epoch milliseconds"
        ),
        "created_by": fields.String(required=True, description="Creator of material"),
        "deleted": fields.Boolean(required=True, description="Deletion status"),
        "category_id": fields.String(
            required=False, description="ID of the material category; null if uncategorized"
        ),
        "category_path": fields.List(
            fields.Nested(material_category_path_item_model),
            description="Category hierarchy from root to the assigned category; [] if uncategorized",
        ),
    },
)

material_msg_model = Model(
    "MaterialMessage",
    {
        "msg": fields.String(required=True, description="Response message"),
        "material_id": fields.String(description="ID of material"),
    },
)

material_response = Model(
    "MaterialResponse",
    {
        "msg": fields.String(required=True, description="Response message"),
        "material": fields.Nested(material_model, required=True),
    },
)

material_all_response = Model(
    "MaterialAllResponse",
    {
        "msg": fields.String(required=True, description="Response message"),
        "total": fields.Integer(
            description="Total materials matching the filters, before offset/limit"
        ),
        "materials": fields.List(
            fields.Nested(material_model), description="List of materials"
        ),
    },
)

material_filter_parser = reqparse.RequestParser()
material_filter_parser.add_argument(
    "offset", type=int, default=0, help="Offset for pagination"
)
material_filter_parser.add_argument(
    "limit", type=int, help="Page size; omit to return all matching materials"
)
material_filter_parser.add_argument(
    "name", type=str, help="Case-insensitive substring search by name"
)
material_filter_parser.add_argument(
    "measurement_unit", type=str, help="Filter by measurement unit"
)
material_filter_parser.add_argument(
    "category_id", type=str, help="Filter by directly assigned material category; 'null' for uncategorized materials"
)
material_filter_parser.add_argument(
    "deleted",
    type=lambda x: x.lower() in ["true", "1"],
    help="Filter by deletion status",
)
material_filter_parser.add_argument(
    "sort_by", type=str, required=False, help="Field for sorting; measurement_unit sorts by unit name"
)
material_filter_parser.add_argument(
    "sort_order", type=str, required=False, choices=["asc", "desc"], help="Sort order"
)
