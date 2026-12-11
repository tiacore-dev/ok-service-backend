# Models for shift report details namespace
from flask_restx import Model, fields, reqparse

from app.routes.models.catalog_ref_models import work_info_model
from app.schemas.shift_report_detail_schemas import (
    ShiftReportDetailsCreateSchema,
    ShiftReportDetailsEditSchema,
)
from app.utils.helpers import generate_swagger_model

# Модель для создания проекта
shift_report_details_create_model = generate_swagger_model(
    ShiftReportDetailsCreateSchema(), "ShiftReportDetailsCreate"
)

shift_report_details_edit_model = generate_swagger_model(
    ShiftReportDetailsEditSchema(), "ShiftReportDetailsEdit"
)

project_work_brief_model = Model(
    "ProjectWorkBrief",
    {
        "project_work_id": fields.String(required=True, description="Project work ID"),
        "name": fields.String(required=False, description="Project work name"),
        "project_work_quantity": fields.Float(required=False),
        "project_work_summ": fields.Float(required=False),
        "shift_report_details_quantity": fields.Float(required=False),
        "shift_report_details_summ": fields.Float(required=False),
        "shift_report_details_summ_by_estimate": fields.Float(required=False),
        "acceptance_status": fields.String(
            required=False, enum=["not_checked", "partial", "accepted"]
        ),
    },
)

shift_report_brief_model = Model(
    "ShiftReportBrief",
    {
        "id": fields.String(required=True, description="Shift report ID"),
        "user_id": fields.String(required=True, description="User ID"),
        "date": fields.Integer(required=True, description="Shift report date as Unix epoch milliseconds"),
        "project": fields.String(required=False, allow_null=True),
    },
)

shift_report_details_model = Model(
    "ShiftReportDetails",
    {
        "shift_report_detail_id": fields.String(
            required=True, description="ID of the shift report detail"
        ),
        "shift_report": fields.Nested(
            shift_report_brief_model,
            required=True,
            description="Shift report details",
        ),
        "project_work": fields.Nested(project_work_brief_model, required=False),
        "work": fields.String(required=True, description="Work details"),
        "work_info": fields.Nested(
            work_info_model, allow_null=True, description="Current catalog work, or null"
        ),
        "quantity": fields.Float(required=True, description="Quantity of work"),
        "created_at": fields.Integer(
            required=True, description="Unix epoch milliseconds: detail creation time"
        ),
        "created_by": fields.String(
            required=True, description="Creator of shift report detail"
        ),
        "summ": fields.Float(required=True, description="Total sum of work"),
    },
)

shift_report_details_msg_model = Model(
    "ShiftReportDetailsMessage",
    {
        "msg": fields.String(required=True, description="Response message"),
        "shift_report_detail_id": fields.String(
            description="ID of shift report detail"
        ),
    },
)

shift_report_details_many_msg_model = Model(
    "ShiftReportDetailsManyMessage",
    {
        "msg": fields.String(required=True, description="Response message"),
        "shift_report_detail_ids": fields.List(
            fields.String(), description="List of shift report details"
        ),
    },
)

shift_report_details_by_report_ids = Model(
    "ShiftReportDetailsByIds",
    {
        "shift_report_ids": fields.List(
            fields.String(), description="List of shift reports to fetch details"
        ),
        "with_stat": fields.Boolean(
            required=False,
            default=False,
            description="Include project work statistics in each detail",
        ),
    },
)


shift_report_details_response = Model(
    "ShiftReportDetailsResponse",
    {
        "msg": fields.String(required=True, description="Response message"),
        "shift_report_detail": fields.Nested(shift_report_details_model, required=True),
    },
)

shift_report_details_all_response = Model(
    "ShiftReportDetailsAllResponse",
    {
        "msg": fields.String(required=True, description="Response message"),
        "shift_report_details": fields.List(
            fields.Nested(shift_report_details_model),
            description="List of shift report details",
        ),
    },
)

shift_report_details_filter_parser = reqparse.RequestParser()
shift_report_details_filter_parser.add_argument(
    "offset", type=int, default=0, help="Offset for pagination"
)
shift_report_details_filter_parser.add_argument(
    "limit", type=int, default=10, help="Limit for pagination"
)
shift_report_details_filter_parser.add_argument(
    "sort_by", type=str, required=False, help="Field for sorting"
)
shift_report_details_filter_parser.add_argument(
    "sort_order", type=str, required=False, choices=["asc", "desc"], help="Sort order"
)
shift_report_details_filter_parser.add_argument(
    "shift_report", type=str, help="Filter by shift report ID"
)
shift_report_details_filter_parser.add_argument(
    "date_from", type=int, required=False, help="Filter by shift report date Unix epoch milliseconds (from)"
)
shift_report_details_filter_parser.add_argument(
    "date_to", type=int, required=False, help="Filter by shift report date Unix epoch milliseconds (to)"
)
shift_report_details_filter_parser.add_argument(
    "project_work",
    type=str,
    action="append",
    help="Filter by project work IDs (can be passed multiple times or comma-separated)",
)
shift_report_details_filter_parser.add_argument(
    "work", type=str, help="Filter by work ID"
)
shift_report_details_filter_parser.add_argument(
    "min_quantity", type=float, required=False, help="Minimum quantity filter"
)
shift_report_details_filter_parser.add_argument(
    "max_quantity", type=float, required=False, help="Maximum quantity filter"
)
shift_report_details_filter_parser.add_argument(
    "min_summ", type=float, required=False, help="Minimum summ filter"
)
shift_report_details_filter_parser.add_argument(
    "max_summ", type=float, required=False, help="Maximum summ filter"
)
shift_report_details_filter_parser.add_argument(
    "created_by", type=str, required=False, help="Filter by creator ID"
)
shift_report_details_filter_parser.add_argument(
    "created_at", type=int, required=False, help="Filter by Unix epoch milliseconds"
)
shift_report_details_filter_parser.add_argument(
    "with_stat",
    type=bool,
    required=False,
    default=False,
    help="Include project work statistics in each detail",
)


# Ошибка: работа недоступна для категории исполнителя смены (цена `-1`)
work_unavailable_error_model = Model(
    "WorkUnavailableForPerformerCategoryError",
    {
        "msg": fields.String(
            required=True,
            description="Human-readable reason",
            example="Работа недоступна для категории исполнителя",
        ),
        "code": fields.String(
            required=True,
            enum=["WORK_UNAVAILABLE_FOR_PERFORMER_CATEGORY"],
            description="Machine-readable error code",
        ),
        "work_ids": fields.List(
            fields.String(),
            required=True,
            description="Works unavailable for the shift performer category",
        ),
    },
)
