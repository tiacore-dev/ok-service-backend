from flask_restx import Model, fields, reqparse

from app.schemas.material_category_schemas import (
    MaterialCategoryCreateSchema,
    MaterialCategoryEditSchema,
)
from app.utils.helpers import generate_swagger_model

material_category_create_model = generate_swagger_model(
    MaterialCategoryCreateSchema(), "MaterialCategoryCreate"
)
material_category_edit_model = generate_swagger_model(
    MaterialCategoryEditSchema(), "MaterialCategoryEdit"
)

material_category_model = Model(
    "MaterialCategory",
    {
        "material_category_id": fields.String(required=True, description="ID of the material category"),
        "name": fields.String(required=True, description="Name of the material category"),
        "created_at": fields.Integer(required=True, description="Unix epoch milliseconds: creation time"),
        "created_by": fields.String(required=True, description="Creator of the material category"),
        "deleted": fields.Boolean(required=True, description="Soft deletion status"),
        "parent_id": fields.String(
            required=False, description="ID of the parent material category; null for root categories"
        ),
    },
)

material_category_response = Model(
    "MaterialCategoryResponse",
    {
        "msg": fields.String(description="Response message"),
        "material_category": fields.Nested(material_category_model, required=True),
    },
)

material_category_all_response = Model(
    "MaterialCategoryAllResponse",
    {
        "msg": fields.String(description="Response message"),
        "material_categories": fields.List(
            fields.Nested(material_category_model), description="List of material categories"
        ),
    },
)

material_category_msg_model = Model(
    "MaterialCategoryMessage",
    {
        "msg": fields.String(description="Response message"),
        "material_category_id": fields.String(description="ID of the material category"),
    },
)

material_category_filter_parser = reqparse.RequestParser()
material_category_filter_parser.add_argument("offset", type=int, default=0, help="Offset for pagination")
material_category_filter_parser.add_argument("limit", type=int, default=1000, help="Limit for pagination")
material_category_filter_parser.add_argument("sort_by", type=str, help="Field for sorting")
material_category_filter_parser.add_argument(
    "sort_order", type=str, choices=["asc", "desc"], help="Sorting order"
)
material_category_filter_parser.add_argument("name", type=str, help="Filter by name (substring)")
material_category_filter_parser.add_argument(
    "deleted", type=lambda x: x.lower() in ["true", "1"], help="Filter by deleted status"
)
