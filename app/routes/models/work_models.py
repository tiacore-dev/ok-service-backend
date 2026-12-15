from flask_restx import Model, fields, reqparse
from app.schemas.work_schemas import WorkCreateSchema, WorkEditSchema
from app.utils.helpers import generate_swagger_model
from app.routes.models.work_category_models import work_category_model
from app.routes.models.work_price_models import work_price_model
from app.routes.models.measurement_unit_models import measurement_unit_model
from app.routes.models.work_availability_models import (
    SHIFT_REPORT_PARAM_HELP,
    availability_fields,
)

# Модель для создания проекта
work_create_model = generate_swagger_model(
    WorkCreateSchema(), "WorkCreate")
work_edit_model = generate_swagger_model(WorkEditSchema(), "WorkEdit")


# Модель для объекта работы
work_model = Model('Work', {
    "work_id": fields.String(required=True, description="ID of the work"),
    "name": fields.String(required=True, description="Name of the work"),
    "category": fields.Nested(work_category_model, description="Work category data"),
    "measurement_unit": fields.Nested(measurement_unit_model, required=False, allow_none=True),
    "created_at": fields.Integer(required=True, description="Unix epoch milliseconds: work creation time"),
    "created_by": fields.String(required=True, description="Creator of work"),
    "deleted": fields.Boolean(required=True, description="Deletion status"),
    "work_prices": fields.List(fields.Nested(work_price_model), required=False, description="List of prices"),
    **availability_fields,
})

# Модель для сообщений
work_msg_model = Model('WorkMessage', {
    "msg": fields.String(required=True, description="Response message"),
    "work_id": fields.String(description="ID of work")
})

# Модель для ответа с одной работой
work_response = Model('WorkResponse', {
    "msg": fields.String(required=True, description="Response message"),
    "work": fields.Nested(work_model, required=True)
})

# Модель для ответа со списком работ
work_all_response = Model('WorkAllResponse', {
    "msg": fields.String(required=True, description="Response message"),
    "total": fields.Integer(description="Total works matching the filters, before offset/limit"),
    "works": fields.List(fields.Nested(work_model), description="List of works")
})

# Парсер для фильтрации, сортировки и пагинации
work_filter_parser = reqparse.RequestParser()
work_filter_parser.add_argument(
    'offset', type=int, default=0, help="Offset for pagination"
)
work_filter_parser.add_argument(
    'limit', type=int, help="Page size; omit to return all matching works"
)
work_filter_parser.add_argument('name', type=str, help="Case-insensitive substring search by name")
work_filter_parser.add_argument('category', type=str, help="Filter by directly assigned work category ID; 'null' for uncategorized works")
work_filter_parser.add_argument('measurement_unit', type=str, help="Filter by measurement unit ID")
work_filter_parser.add_argument(
    'deleted', type=lambda x: x.lower() in ['true', '1'], help="Filter by deletion status")
work_filter_parser.add_argument(
    'shift_report', type=str, required=False, help=SHIFT_REPORT_PARAM_HELP
)
work_filter_parser.add_argument(
    'sort_by', type=str, required=False,
    help="Field for sorting; category sorts by category name, price0..price4 by the price of that grade"
)
work_filter_parser.add_argument(
    'sort_order', type=str, required=False, choices=['asc', 'desc'], help='Order of sorting'
)
