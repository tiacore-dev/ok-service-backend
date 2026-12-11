from flask_restx import Model, fields, reqparse

from app.schemas.project_schemas import ProjectCreateSchema, ProjectEditSchema
from app.domain.projects import ProjectStatus
from app.utils.helpers import generate_swagger_model
from app.routes.models.place_models import place_model
from app.web.attachments.contract import attachment_view_model
from app.web.fields import NestedMap
from app.web.objects.models import payroll_summary_fields

project_create_model = generate_swagger_model(ProjectCreateSchema(), "ProjectCreate")
project_edit_model = generate_swagger_model(ProjectEditSchema(), "ProjectEdit")
project_edit_model["payroll_plan"] = fields.Float(
    required=False,
    description="Planned payroll: a number (0 allowed) sets it, null clears it, "
    "omitted keeps the current value",
)
project_status_model = Model(
    "ProjectStatusUpdate",
    {
        "status": fields.String(
            required=True, enum=[item.value for item in ProjectStatus]
        )
    },
)
project_status_item_model = Model(
    "ProjectStatusItem",
    {
        "value": fields.String(required=True),
        "label": fields.String(required=True),
    },
)
project_statuses_response = Model(
    "ProjectStatusesResponse",
    {
        "msg": fields.String(required=True),
        "statuses": fields.List(
            fields.Nested(project_status_item_model), required=True
        ),
    },
)

project_model = Model(
    "Project",
    {
        "project_id": fields.String(required=False, description="ID of the project"),
        "name": fields.String(required=False, description="Name of the project; may be null in legacy records"),
        "object": fields.String(required=False, description="Object data associated with the project; may be null in legacy records"),
        "project_leader": fields.String(required=False, description="User data of the project leader"),
        "night_shift_available": fields.Boolean(required=False, description="If night shifts are available"),
        "extreme_conditions_available": fields.Boolean(required=False, description="If extreme conditions are available"),
        "payroll_plan": fields.Float(required=False, allow_null=True, description="Planned payroll; null when not set"),
        "created_at": fields.Integer(required=False, description="Unix epoch milliseconds: project creation time"),
        "created_by": fields.String(required=False, description="Creator of project"),
        "deleted": fields.Boolean(required=False, description="Deletion status"),
        "status": fields.String(
            required=True, enum=[item.value for item in ProjectStatus]
        ),
    },
)

project_msg_model = Model(
    "ProjectMessage",
    {
        "msg": fields.String(required=True, description="Response message"),
        "project_id": fields.String(description="ID of project"),
    },
)

project_view_model = Model(
    "ProjectView",
    {
        **project_model,
        "places": fields.List(fields.Nested(place_model), required=True),
        "attachments": fields.List(fields.Nested(attachment_view_model), required=True),
    },
)

project_response = Model(
    "ProjectResponse",
    {
        "msg": fields.String(required=True, description="Response message"),
        "project": fields.Nested(project_view_model, required=True),
    },
)

project_all_response = Model(
    "ProjectAllResponse",
    {
        "msg": fields.String(required=True, description="Response message"),
        "projects": fields.List(fields.Nested(project_model), description="List of projects"),
    },
)

project_stats_model = Model(
    "ProjectStats",
    {
        "project_work_quantity": fields.Float(required=True),
        "project_work_summ": fields.Float(required=True),
        "shift_report_details_quantity": fields.Float(required=True),
        "shift_report_details_summ": fields.Float(required=True),
        "shift_report_details_summ_by_estimate": fields.Float(required=True),
        "presented_quantity": fields.Float(required=False, allow_null=True),
        "presented_summ": fields.Float(required=False, allow_null=True),
        "accepted_quantity": fields.Float(required=False, allow_null=True),
        "accepted_summ": fields.Float(required=False, allow_null=True),
        "project_work_name": fields.String(required=False),
    },
)

project_material_stats_model = Model(
    "ProjectMaterialStats",
    {
        "project_material_quantity": fields.Float(required=True),
        "project_material_summ": fields.Float(required=True),
        "shift_report_material_quantity": fields.Float(required=True),
        "shift_report_material_summ_by_estimate": fields.Float(required=True),
        "material_name": fields.String(required=False, allow_null=True),
    },
)

project_payroll_model = Model("ProjectPayrollSummary", payroll_summary_fields)

project_stats_response = Model(
    "ProjectStatsResponse",
    {
        "msg": fields.String(required=True, description="Response message"),
        "stats": NestedMap(
            project_stats_model,
            required=True,
            description="Statistics grouped by work_id",
        ),
        "material_stats": NestedMap(
            project_material_stats_model,
            required=True,
            description="Statistics grouped by material_id",
        ),
        "payroll": fields.Nested(
            project_payroll_model,
            required=True,
            description="Shift-level payroll breakdown of signed, not deleted shifts",
        ),
    },
)

project_filter_parser = reqparse.RequestParser()
project_filter_parser.add_argument("offset", type=int, default=0, help="Offset for pagination")
project_filter_parser.add_argument("limit", type=int, default=10, help="Limit for pagination")
project_filter_parser.add_argument("sort_by", type=str, required=False, help="Поле для сортировки")
project_filter_parser.add_argument("sort_order", type=str, required=False, choices=["asc", "desc"], help="Порядок сортировки")
project_filter_parser.add_argument("object", type=str, required=False, help="Filter by object ID")
project_filter_parser.add_argument("project_leader", type=str, required=False, help="Filter by project leader ID")
project_filter_parser.add_argument("created_by", type=str, required=False, help="Filter by creator ID")
project_filter_parser.add_argument("name", type=str, help="Filter by name")
project_filter_parser.add_argument("created_at", type=int, required=False, help="Filter by Unix epoch milliseconds")
project_filter_parser.add_argument(
    "night_shift_available",
    type=lambda x: x.lower() in ["true", "1"],
    required=False,
    help="Flag filter",
)
project_filter_parser.add_argument(
    "status",
    type=str,
    required=False,
    choices=[item.value for item in ProjectStatus],
    help="Filter by specification status",
)
project_filter_parser.add_argument(
    "extreme_conditions_available",
    type=lambda x: x.lower() in ["true", "1"],
    required=False,
    help="Flag filter",
)
project_filter_parser.add_argument(
    "deleted",
    type=lambda x: x.lower() in ["true", "1"],
    required=False,
    help="Flag filter",
)
