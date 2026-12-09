from flask_restx import Model, fields, reqparse

from app.routes.models.place_models import place_model
from app.schemas.object_schemas import ObjectCreateSchema, ObjectEditSchema
from app.utils.helpers import generate_swagger_model
from app.web.attachments.contract import attachment_view_model
from app.web.fields import EmptyPreservingNested, NestedMap

object_create_model = generate_swagger_model(ObjectCreateSchema(), "ObjectCreate")
object_edit_model = generate_swagger_model(ObjectEditSchema(), "ObjectEdit")
object_status_item_model = Model(
    "ObjectStatusItem",
    {
        "value": fields.String(required=True),
        "label": fields.String(required=True),
    },
)
object_statuses_response = Model(
    "ObjectStatusesResponse",
    {
        "msg": fields.String(required=True),
        "statuses": fields.List(fields.Nested(object_status_item_model), required=True),
    },
)


object_model = Model(
    "Object",
    {
        "object_id": fields.String(required=True, description="ID of the object"),
        "name": fields.String(required=True, description="Name of the object"),
        "address": fields.String(required=False, description="Address of the object"),
        "description": fields.String(
            required=False, description="Description of the object"
        ),
        "city": fields.String(required=False, description="City of the object"),
        "status": fields.String(required=False, description="Status of the object"),
        "manager": fields.String(required=False, description="Manager of the object"),
        "lng": fields.Float(required=False, description="Longitude of the object"),
        "ltd": fields.Float(required=False, description="Latitude of the object"),
        "contract_start_date": fields.Date(required=False),
        "contract_end_date": fields.Date(required=False),
        "order_number": fields.String(required=False),
        "monthly_ks_closing_date": fields.Integer(required=False),
        "created_at": fields.Integer(
            required=True, description="Unix epoch milliseconds: object creation time"
        ),
        "created_by": fields.String(required=False, description="Creator of object"),
        "deleted": fields.Boolean(required=True, description="Deletion status"),
    },
)

object_msg_model = Model(
    "ObjectMessage",
    {
        "msg": fields.String(required=True, description="Response message"),
        "object_id": fields.String(description="ID of object"),
    },
)

object_view_model = Model(
    "ObjectView",
    {
        **object_model,
        "places": fields.List(
            fields.Nested(place_model),
            required=True,
            description="List of places linked to the object",
        ),
        "attachments": fields.List(
            fields.Nested(attachment_view_model),
            required=True,
            description="Attachments linked to the object",
        ),
    },
)

object_response = Model(
    "ObjectResponse",
    {
        "msg": fields.String(required=True, description="Response message"),
        "object": fields.Nested(object_view_model, required=True),
    },
)

object_all_response = Model(
    "ObjectAllResponse",
    {
        "msg": fields.String(required=True, description="Response message"),
        "objects": fields.List(
            fields.Nested(object_model), description="List of objects"
        ),
    },
)

# Shift-level payroll of signed, not deleted shifts (OK-161/162). Allowances
# count only for shifts with work lines; null when there are no such shifts.
payroll_summary_fields = {
    "shift_report_payroll_base_summ": fields.Float(
        allow_null=True,
        description=(
            "Base payroll: all work lines of the shifts, works outside the plan "
            "included (shift_report_details_summ counts planned works only)"
        ),
    ),
    "shift_report_allowances_percentage_summ": fields.Float(
        allow_null=True,
        description="Percentage allowances, each from its shift's base payroll",
    ),
    "shift_report_allowances_fixed_summ": fields.Float(
        allow_null=True, description="Fixed allowances, once per shift"
    ),
    "shift_report_allowances_summ": fields.Float(
        allow_null=True, description="Percentage + fixed allowances"
    ),
    "shift_report_payroll_summ": fields.Float(
        allow_null=True,
        description="Payroll = shift_report_payroll_base_summ + shift_report_allowances_summ",
    ),
}

work_stats_summary_model = Model(
    "WorkStatsSummary",
    {
        "project_work_quantity": fields.Float(allow_null=True),
        "project_work_summ": fields.Float(allow_null=True),
        "shift_report_details_quantity": fields.Float(allow_null=True),
        "shift_report_details_summ": fields.Float(allow_null=True),
        "shift_report_details_summ_by_estimate": fields.Float(allow_null=True),
        "presented_quantity": fields.Float(allow_null=True),
        "presented_summ": fields.Float(allow_null=True),
        "accepted_quantity": fields.Float(allow_null=True),
        "accepted_summ": fields.Float(allow_null=True),
        **payroll_summary_fields,
    },
)
material_stats_summary_model = Model(
    "MaterialStatsSummary",
    {
        "project_material_quantity": fields.Float(required=True),
        "project_material_summ": fields.Float(required=True),
        "shift_report_material_quantity": fields.Float(required=True),
        "shift_report_material_summ_by_estimate": fields.Float(required=True),
    },
)
material_stats_item_model = Model(
    "MaterialStatsItem",
    {
        **material_stats_summary_model,
        "material_name": fields.String(allow_null=True),
    },
)
work_stats_item_model = Model(
    "WorkStatsItem",
    {
        **{
            # Per-work rows: allowances belong to shifts, not to works.
            name: field
            for name, field in work_stats_summary_model.items()
            if name not in payroll_summary_fields
        },
        "project_work_name": fields.String(allow_null=True),
    },
)
object_project_stats_model = Model(
    "ObjectProjectStats",
    {
        "project_id": fields.String(required=True),
        "name": fields.String(required=True),
        "stats": EmptyPreservingNested(work_stats_summary_model, required=True),
        "material_stats": NestedMap(material_stats_item_model, required=True),
    },
)
object_project_stats_details_model = Model(
    "ObjectProjectStatsDetails",
    {
        "project_id": fields.String(required=True),
        "name": fields.String(required=True),
        "stats": NestedMap(
            work_stats_item_model, required=True
        ),
        "material_stats": NestedMap(
            material_stats_item_model, required=True
        ),
    },
)
object_stats_payload = Model(
    "ObjectStatsPayload",
    {
        "total": EmptyPreservingNested(work_stats_summary_model, required=True),
        "material_totals": fields.Nested(material_stats_summary_model, required=True),
        "projects": fields.List(
            fields.Nested(object_project_stats_model), required=True
        ),
    },
)
object_stats_response = Model(
    "ObjectStatsResponse",
    {
        "msg": fields.String(required=True),
        "stats": fields.Nested(object_stats_payload, required=True),
    },
)

object_stats_details_payload = Model(
    "ObjectStatsDetailsPayload",
    {
        "total": NestedMap(
            work_stats_item_model, required=True
        ),
        "material_totals": NestedMap(
            material_stats_item_model, required=True
        ),
        "projects": fields.List(
            fields.Nested(object_project_stats_details_model), required=True
        ),
    },
)
object_stats_details_response = Model(
    "ObjectStatsDetailsResponse",
    {
        "msg": fields.String(required=True),
        "stats": fields.Nested(object_stats_details_payload, required=True),
    },
)

stats_collection_filter_parser = reqparse.RequestParser()
stats_collection_filter_parser.add_argument("offset", type=int, default=0)
stats_collection_filter_parser.add_argument("limit", type=int, default=10)
stats_collection_filter_parser.add_argument("search", type=str, required=False)

project_leader_fact_stats_filter_parser = reqparse.RequestParser()
project_leader_fact_stats_filter_parser.add_argument("offset", type=int, default=0)
project_leader_fact_stats_filter_parser.add_argument("limit", type=int, default=10)
project_leader_fact_stats_filter_parser.add_argument("search", type=str, required=False)
project_leader_fact_stats_filter_parser.add_argument(
    "date_from", type=int, required=False
)
project_leader_fact_stats_filter_parser.add_argument(
    "date_to", type=int, required=False
)
project_leader_fact_stats_filter_parser.add_argument(
    "project_leader_ids", type=str, action="append", required=False
)

object_stats_collection_item = Model(
    "ObjectStatsCollectionItem",
    {
        "object_id": fields.String(required=True),
        "name": fields.String(required=True),
        "stats": fields.Nested(work_stats_summary_model, required=True),
        "material_totals": fields.Nested(material_stats_summary_model, required=True),
    },
)
project_leader_fact_item = Model(
    "ProjectLeaderFactStats",
    {
        "shift_report_details_quantity": fields.Float(required=True),
        "shift_report_details_summ": fields.Float(required=True),
        "shift_report_details_summ_by_estimate": fields.Float(required=True),
        "shift_report_allowances_percentage_summ": fields.Float(
            required=True, description="Shift-level percentage allowances"
        ),
        "shift_report_allowances_fixed_summ": fields.Float(
            required=True, description="Fixed allowances, once per shift"
        ),
        "shift_report_allowances_summ": fields.Float(
            required=True, description="Percentage + fixed allowances"
        ),
        "shift_report_payroll_summ": fields.Float(
            required=True,
            description="Payroll = shift_report_details_summ + shift_report_allowances_summ",
        ),
    },
)
project_leader_material_fact_item = Model(
    "ProjectLeaderMaterialFactStats",
    {
        "shift_report_material_quantity": fields.Float(required=True),
        "shift_report_material_summ_by_estimate": fields.Float(required=True),
    },
)


class _MonthlyStatistics(NestedMap):
    """Dictionary of monthly statistics with registered item models."""

    label = "Monthly statistics"


project_leader_fact_stats = _MonthlyStatistics(project_leader_fact_item, required=True)
project_leader_material_fact_stats = _MonthlyStatistics(
    project_leader_material_fact_item, required=True
)
project_leader_fact_project = Model(
    "ProjectLeaderFactProject",
    {
        "project_id": fields.String(required=True),
        "name": fields.String(required=True),
        "stats": project_leader_fact_stats,
        "material_stats": project_leader_material_fact_stats,
    },
)
project_leader_stats_collection_item = Model(
    "ProjectLeaderStatsCollectionItem",
    {
        "user_id": fields.String(required=True),
        "login": fields.String(required=True),
        "name": fields.String(required=True),
        "stats": project_leader_fact_stats,
        "material_stats": project_leader_material_fact_stats,
        "projects": fields.List(
            fields.Nested(project_leader_fact_project), required=True
        ),
    },
)
project_leader_stats_collection_payload = Model(
    "ProjectLeaderStatsCollectionPayload",
    {
        "total": project_leader_fact_stats,
        "material_totals": project_leader_material_fact_stats,
        "project_leaders": fields.List(
            fields.Nested(project_leader_stats_collection_item), required=True
        ),
        "total_count": fields.Integer(required=True),
    },
)
object_stats_collection_payload = Model(
    "ObjectStatsCollectionPayload",
    {
        "total": fields.Nested(work_stats_summary_model, required=True),
        "material_totals": fields.Nested(material_stats_summary_model, required=True),
        "objects": fields.List(
            fields.Nested(object_stats_collection_item), required=True
        ),
        "total_count": fields.Integer(required=True),
    },
)
object_stats_collection_response = Model(
    "ObjectStatsCollectionResponse",
    {
        "msg": fields.String(required=True),
        "stats": fields.Nested(object_stats_collection_payload, required=True),
    },
)
project_leader_stats_collection_response = Model(
    "ProjectLeaderStatsCollectionResponse",
    {
        "msg": fields.String(required=True),
        "stats": fields.Nested(project_leader_stats_collection_payload, required=True),
    },
)

object_filter_parser = reqparse.RequestParser()
object_filter_parser.add_argument(
    "offset", type=int, default=0, help="Offset for pagination"
)
object_filter_parser.add_argument(
    "limit", type=int, default=10, help="Limit for pagination"
)
object_filter_parser.add_argument(
    "sort_by", type=str, required=False, help="Поле для сортировки"
)
object_filter_parser.add_argument(
    "sort_order",
    type=str,
    required=False,
    choices=["asc", "desc"],
    help="Порядок сортировки",
)
object_filter_parser.add_argument(
    "name", type=str, required=False, help="Filter by name"
)
object_filter_parser.add_argument(
    "address", type=str, required=False, help="Filter by address"
)
object_filter_parser.add_argument(
    "status", type=str, required=False, help="Filter by object status"
)
object_filter_parser.add_argument(
    "manager", type=str, required=False, help="Filter by manager ID"
)
object_filter_parser.add_argument(
    "deleted",
    type=lambda x: x.lower() in ["true", "1"],
    required=False,
    help="Флаг для фильтрации по удаленным объектам",
)
object_filter_parser.add_argument(
    "city", type=str, required=False, help="Filter by city"
)
object_filter_parser.add_argument(
    "lng", type=float, required=False, help="Filter by longitude"
)
object_filter_parser.add_argument(
    "ltd", type=float, required=False, help="Filter by latitude"
)
object_filter_parser.add_argument(
    "order_number", type=str, required=False, help="Filter by order number"
)
object_filter_parser.add_argument(
    "created_by", type=str, required=False, help="Filter by creator ID"
)
object_filter_parser.add_argument(
    "created_at", type=int, required=False, help="Filter by Unix epoch milliseconds"
)
object_filter_parser.add_argument(
    "project_leader_ids",
    type=str,
    action="append",
    required=False,
    help=(
        "Filter by project leader IDs (OR): object has a non-deleted project "
        "led by any of them"
    ),
)
