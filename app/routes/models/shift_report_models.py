# Models for shift reports namespace
from flask_restx import Model, fields, reqparse

from app.schemas.shift_report_schemas import (
    ShiftReportBulkCreateSchema,
    ShiftReportCreateSchema,
    ShiftReportDetailSchema,
    ShiftReportEditSchema,
)
from app.utils.helpers import generate_swagger_model
from app.web.attachments.contract import shift_report_attachment_view_model

# 1. Создаем модель `ShiftReportDetail`
shift_report_detail_model = generate_swagger_model(
    ShiftReportDetailSchema,  # type: ignore
    "ShiftReportDetail",
)


# 3. Теперь создаем `ShiftReportCreate`, где `ShiftReportDetail` вложен
shift_report_create_model = generate_swagger_model(
    ShiftReportCreateSchema(), "ShiftReportCreate"
)
shift_report_bulk_create_model = generate_swagger_model(
    ShiftReportBulkCreateSchema(), "ShiftReportBulkCreate"
)
# The shared generator omits required/minItems metadata for list fields.
shift_report_bulk_create_model["user_ids"] = fields.List(
    fields.String(), required=True, min_items=1
)
for _model in (shift_report_create_model, shift_report_bulk_create_model):
    _model["places"] = fields.List(
        fields.String(format="uuid"),
        required=False,
        description=(
            "Place UUIDs linked to the project and not deleted; the same set is "
            "assigned to every created shift. Duplicates are ignored, "
            "omitted or [] means no places."
        ),
    )
    _model["allowances"] = fields.List(
        fields.String(format="uuid"),
        required=False,
        description=(
            "OK-161: active allowances available for the project; the same set is "
            "applied to every created shift. Duplicates are ignored. Cannot be "
            "combined with night_shift or extreme_conditions. OK-162: allowances "
            "assigned to each employee for the shift date are added automatically "
            "(once per allowance); omitted or [] does not disable them, use "
            "excluded_allowances. Roles: admin, manager; project-leader only on "
            "specifications they lead (403 otherwise)."
        ),
    )
    _model["excluded_allowances"] = fields.List(
        fields.String(format="uuid"),
        required=False,
        description=(
            "Automatic (employee period) allowances not to apply to the created "
            "shifts; the same set for every shift. Ids that would not be applied "
            "anyway are ignored. Must not overlap allowances (400). Omitted or [] "
            "keeps the automatic selection. Roles: admin, manager; project-leader "
            "only on specifications they lead (403 otherwise)."
        ),
    )
shift_report_bulk_msg_model = Model(
    "ShiftReportBulkMessage",
    {
        "msg": fields.String(required=True),
        "shift_report_ids": fields.List(fields.String(), required=True),
    },
)
shift_report_edit_model = generate_swagger_model(
    ShiftReportEditSchema(), "ShiftReportEdit"
)
shift_report_edit_model["allowances"] = fields.List(
    fields.String(format="uuid"),
    required=False,
    description=(
        "OK-161: omitted keeps the saved allowances; a list replaces the selection "
        "([] removes all). Allowances kept from the saved selection keep their "
        "saved snapshot; added ones are validated and snapshotted from the catalog. "
        "New snapshots get their amount from the current base; work lines are "
        "not repriced (only legacy night_shift/extreme_conditions changes do). "
        "Roles: admin, manager; project-leader only on a shift of a specification "
        "they lead (and on the target one when moving), 403 otherwise; user 403."
    ),
)

allowance_unavailable_error_model = Model(
    "AllowanceUnavailableError",
    {
        "msg": fields.String(required=True),
        "code": fields.String(required=True, example="ALLOWANCE_UNAVAILABLE"),
        "allowance_ids": fields.List(fields.String(format="uuid"), required=True),
    },
)

shift_report_allowance_model = Model(
    "ShiftReportAllowance",
    {
        "shift_report_allowance_id": fields.String(required=True),
        "allowance_id": fields.String(required=True, description="Catalog allowance"),
        "name": fields.String(required=True, description="Name when applied"),
        "type": fields.String(required=True, enum=["percentage", "fixed"]),
        "value": fields.Float(required=True, description="Rate (%) or fixed value when applied"),
        "amount": fields.Float(
            required=True,
            description=(
                "Money of the allowance in the shift payroll: fixed value, or "
                "round(base × value / 100, 0.01) for percentage. Never null"
            ),
        ),
        "source": fields.String(
            required=False,
            enum=["manual", "automatic"],
            description=(
                "OK-162: automatic = taken from an employee allowance period when the "
                "shift was created; manual = selected by the client (all OK-161 snapshots)"
            ),
        ),
    },
)

shift_report_user_model = Model(
    "ShiftReportUser",
    {
        "id": fields.String(required=True),
        "login": fields.String(required=False),
        "name": fields.String(required=False),
    },
)

shift_report_updater_model = Model(
    "ShiftReportUpdater",
    {
        "id": fields.String(required=True),
        "login": fields.String(required=False),
        "name": fields.String(required=False),
    },
)


shift_report_model = Model(
    "ShiftReport",
    {
        "shift_report_id": fields.String(
            required=True, description="ID of the shift report"
        ),
        "user": fields.String(required=True, description="User details"),
        "date": fields.Integer(required=True, description="Report date as Unix epoch milliseconds"),
        "date_start": fields.Integer(
            required=False, description="Shift start Unix epoch milliseconds (nullable)"
        ),
        "date_end": fields.Integer(
            required=False, description="Shift end Unix epoch milliseconds (nullable)"
        ),
        "project": fields.String(required=True, description="Project details"),
        "project_name": fields.String(required=False, description="Project name"),
        "object_name": fields.String(required=False, description="Object name"),
        "lng_start": fields.Float(
            required=False, description="Longitude of the shift start"
        ),
        "ltd_start": fields.Float(
            required=False, description="Latitude of the shift start"
        ),
        "lng_end": fields.Float(
            required=False, description="Longitude of the shift end"
        ),
        "ltd_end": fields.Float(
            required=False, description="Latitude of the shift end"
        ),
        "distance_start": fields.Float(
            required=False, description="Distance at the shift start"
        ),
        "distance_end": fields.Float(
            required=False, description="Distance at the shift end"
        ),
        "start_browser_id": fields.String(
            required=False,
            allow_null=True,
            description="Browser UUID captured at shift start",
        ),
        "modified_browser_id": fields.String(
            required=False,
            allow_null=True,
            description="Browser UUID captured at the last successful edit",
        ),
        "finish_browser_id": fields.String(
            required=False,
            allow_null=True,
            description="Browser UUID captured at shift finish",
        ),
        "signed": fields.Boolean(required=True, description="Is the report signed"),
        "deleted": fields.Boolean(
            required=True, description="Deletion status of the shift report"
        ),
        "leave_id": fields.String(
            required=False, allow_null=True, description="Leave that cancelled the shift"
        ),
        "number": fields.Integer(required=True, description="Number of shift report"),
        "created_at": fields.Integer(
            required=True, description="Unix epoch milliseconds: report creation time"
        ),
        "created_by": fields.String(
            required=True, description="Creator of shift report"
        ),
        "signed_by": fields.Nested(
            shift_report_user_model, required=False, allow_null=True
        ),
        "signed_at": fields.Integer(required=False, allow_null=True, description="Unix epoch milliseconds"),
        "updated_by": fields.Nested(
            shift_report_updater_model, required=False, allow_null=True
        ),
        "updated_at": fields.Integer(required=False, allow_null=True, description="Unix epoch milliseconds"),
        "night_shift": fields.Boolean(required=True, description="Night shift"),
        "extreme_conditions": fields.Boolean(
            required=True, description="Extreme conditions"
        ),
        "short_shift": fields.Boolean(required=True, description="Short shift"),
        "comment": fields.String(
            required=False, description="Comment for the shift report"
        ),
        "shift_report_details_sum": fields.Float(
            required=False,
            description=(
                "Base payroll: sum of the work lines (summ). Catalog allowances are "
                "not inside it; legacy night_shift/extreme_conditions are."
            ),
        ),
        "shift_report_details_summ_by_estimate": fields.Float(
            required=False,
            description="Actual shift work sum calculated using the estimate price",
        ),
        "allowances": fields.List(
            fields.Nested(shift_report_allowance_model),
            required=False,
            description=(
                "OK-161: allowance snapshots applied to the shift. In "
                "GET /shift_reports/{id}/view this and the allowance/payroll sums "
                "are null for a project leader of another specification."
            ),
        ),
        "shift_report_allowances_percentage_sum": fields.Float(
            required=False,
            description=(
                "Percentage allowances: each = round(base × value / 100, 0.01) from the "
                "same base shift_report_details_sum; 0 while the shift has no work lines."
            ),
        ),
        "shift_report_allowances_fixed_sum": fields.Float(
            required=False,
            description=(
                "Fixed allowances added once to the shift payroll (0 while the "
                "shift has no work lines)."
            ),
        ),
        "shift_report_allowances_sum": fields.Float(
            required=False,
            description="Percentage + fixed allowances of the shift.",
        ),
        "shift_report_payroll_sum": fields.Float(
            required=False,
            description=(
                "Shift payroll = shift_report_details_sum + shift_report_allowances_sum. "
                "Same status rules as shift_report_details_sum."
            ),
        ),
    },
)


shift_report_msg_model = Model(
    "ShiftReportMessage",
    {
        "msg": fields.String(required=True, description="Response message"),
        "shift_report_id": fields.String(description="ID of shift report"),
        "browser_id": fields.String(description="Browser UUID used for the operation"),
        "detail": fields.Raw(
            required=False, description="Additional details (e.g., validation errors)"
        ),
    },
)

shift_report_view_model = Model(
    "ShiftReportView",
    {
        **shift_report_model,
        "places": fields.List(
            fields.Raw,
            required=True,
            description="Places selected for this shift with relation comment",
        ),
        "attachments": fields.List(
            fields.Nested(shift_report_attachment_view_model),
            required=True,
            description="Attachments linked to this shift report",
        ),
    },
)

shift_report_response = Model(
    "ShiftReportResponse",
    {
        "msg": fields.String(required=True, description="Response message"),
        "shift_report": fields.Nested(shift_report_view_model, required=True),
    },
)

shift_report_all_response = Model(
    "ShiftReportAllResponse",
    {
        "msg": fields.String(required=True, description="Response message"),
        "shift_reports": fields.List(
            fields.Nested(shift_report_model), description="List of shift reports"
        ),
        "total": fields.Integer(description="Total count of shift reports"),
        "detail": fields.Raw(
            required=False, description="Additional details (e.g., validation errors)"
        ),
    },
)

shift_report_filter_parser = reqparse.RequestParser()
shift_report_filter_parser.add_argument(
    "offset", type=int, default=0, help="Offset for pagination"
)
shift_report_filter_parser.add_argument(
    "limit", type=int, default=10, help="Limit for pagination"
)
shift_report_filter_parser.add_argument(
    "sort_by", type=str, required=False, help="Field for sorting"
)
shift_report_filter_parser.add_argument(
    "sort_order", type=str, required=False, choices=["asc", "desc"], help="Sort order"
)
shift_report_filter_parser.add_argument(
    "user",
    type=str,
    action="append",
    help="Filter by user IDs (can be passed multiple times or comma-separated)",
)
shift_report_filter_parser.add_argument("date_from", type=int, help="Filter by Unix epoch milliseconds")
shift_report_filter_parser.add_argument("date_to", type=int, help="Filter by Unix epoch milliseconds")
shift_report_filter_parser.add_argument(
    "date_start_from", type=int, required=False, help="Filter by shift start Unix epoch milliseconds (from)"
)
shift_report_filter_parser.add_argument(
    "date_start_to", type=int, required=False, help="Filter by shift start Unix epoch milliseconds (to)"
)
shift_report_filter_parser.add_argument(
    "date_end_from", type=int, required=False, help="Filter by shift end Unix epoch milliseconds (from)"
)
shift_report_filter_parser.add_argument(
    "date_end_to", type=int, required=False, help="Filter by shift end Unix epoch milliseconds (to)"
)
shift_report_filter_parser.add_argument(
    "project",
    type=str,
    action="append",
    help="Filter by project IDs (can be passed multiple times or comma-separated)",
)
shift_report_filter_parser.add_argument("place_id", type=str, action="append", help="Filter by place IDs")
shift_report_filter_parser.add_argument(
    "lng_start", type=float, required=False, help="Filter by start longitude"
)
shift_report_filter_parser.add_argument(
    "ltd_start", type=float, required=False, help="Filter by start latitude"
)
shift_report_filter_parser.add_argument(
    "lng_end", type=float, required=False, help="Filter by end longitude"
)
shift_report_filter_parser.add_argument(
    "ltd_end", type=float, required=False, help="Filter by end latitude"
)
shift_report_filter_parser.add_argument(
    "distance_start", type=float, required=False, help="Filter by start distance"
)
shift_report_filter_parser.add_argument(
    "distance_end", type=float, required=False, help="Filter by end distance"
)
shift_report_filter_parser.add_argument(
    "night_shift",
    # Интерпретация значения как логического
    type=lambda x: x.lower() in ["true", "1"],
    required=False,
    help="Флаг для фильтрации по удаленным отчетам",
)
shift_report_filter_parser.add_argument(
    "extreme_conditions",
    # Интерпретация значения как логического
    type=lambda x: x.lower() in ["true", "1"],
    required=False,
    help="Флаг для фильтрации по удаленным отчетам",
)
shift_report_filter_parser.add_argument(
    "short_shift",
    type=lambda x: x.lower() in ["true", "1"],
    required=False,
    help="Filter by short shifts",
)

shift_report_filter_parser.add_argument(
    "signed",
    # Интерпретация значения как логического
    type=lambda x: x.lower() in ["true", "1"],
    required=False,
    help="Флаг для фильтрации по согласованным отчетам",
)

shift_report_filter_parser.add_argument(
    "deleted",
    # Интерпретация значения как логического
    type=lambda x: x.lower() in ["true", "1"],
    required=False,
    help="Флаг для фильтрации по удаленным отчетам",
)
shift_report_filter_parser.add_argument(
    "comment", type=str, required=False, help="Filter by comment"
)

# OK-178: POST /shift_reports/import
shift_report_import_material_model = Model(
    "ShiftReportImportMaterial",
    {
        "project_material": fields.String(
            required=True,
            format="uuid",
            description="Project material row of the shift specification linked "
            "to the item's project_work (not a catalog material id)",
        ),
        "quantity": fields.Float(
            required=True,
            description="Actual consumption, > 0; independent of the work quantity "
            "and of the plan. For 'шт.' it is floored to an integer",
        ),
    },
)
shift_report_import_item_model = Model(
    "ShiftReportImportItem",
    {
        "project_work": fields.String(
            required=True,
            format="uuid",
            description="Project work of the shift specification; the catalog work "
            "is taken from it",
        ),
        "quantity": fields.Float(required=True, description="Completed quantity"),
        "materials": fields.List(
            fields.Nested(shift_report_import_material_model),
            required=False,
            description="Only these rows are saved; omitted or [] saves none. "
            "Norms are not applied. A project_material may appear once per item",
        ),
    },
)
shift_report_import_model = Model(
    "ShiftReportImport",
    {
        "shift_report": fields.String(
            required=True, format="uuid", description="Existing shift to fill"
        ),
        "items": fields.List(
            fields.Nested(shift_report_import_item_model), required=True, min_items=1
        ),
    },
)
shift_report_import_result_item_model = Model(
    "ShiftReportImportResultItem",
    {
        "shift_report_detail_id": fields.String(required=True),
        "shift_report_material_ids": fields.List(
            fields.String(),
            required=True,
            description="Same order as the item's materials",
        ),
    },
)
shift_report_import_msg_model = Model(
    "ShiftReportImportMessage",
    {
        "msg": fields.String(required=True),
        "shift_report_id": fields.String(required=True),
        "items": fields.List(
            fields.Nested(shift_report_import_result_item_model),
            required=True,
            description="Same order as the request items",
        ),
    },
)
