from flask_restx import Model, fields, reqparse

allowance_create_model = Model(
    "AllowanceCreate",
    {
        "name": fields.String(required=True, max_length=255, example="Ночная смена"),
        "type": fields.String(required=True, enum=["percentage", "fixed"]),
        "value": fields.Float(
            required=True,
            example=25,
            description=(
                "percentage: percent of the base work payroll (25 = +25%); "
                "fixed: money added once per shift (max 2 decimals). Negative values allowed."
            ),
        ),
        "is_active": fields.Boolean(required=False, default=True),
        "is_default": fields.Boolean(
            required=False, default=False,
            description="Selectable on every project (specification) without a link; not applied automatically by itself",
        ),
    },
)

allowance_edit_model = Model(
    "AllowanceEdit",
    {
        "name": fields.String(required=False, max_length=255),
        "type": fields.String(required=False, enum=["percentage", "fixed"]),
        "value": fields.Float(required=False),
        "is_active": fields.Boolean(
            required=False,
            description="false archives: not selectable for new shifts, kept on old ones",
        ),
        "is_default": fields.Boolean(
            required=False, description="Omitted keeps the current value. " + "Selectable on every project (specification) without a link; not applied automatically by itself",
        ),
    },
)

allowance_model = Model(
    "Allowance",
    {
        "allowance_id": fields.String(required=True),
        "name": fields.String(required=True),
        "type": fields.String(required=True, enum=["percentage", "fixed"]),
        "value": fields.Float(required=True),
        "is_active": fields.Boolean(required=True),
        "is_default": fields.Boolean(required=True, description="Selectable on every project (specification) without a link; not applied automatically by itself"),
        "created_at": fields.Integer(required=True, description="Unix epoch milliseconds"),
        "created_by": fields.String(required=True),
        "updated_at": fields.Integer(required=False, allow_null=True, description="Unix epoch milliseconds"),
        "updated_by": fields.String(required=False, allow_null=True),
    },
)

allowance_msg_model = Model(
    "AllowanceMessage",
    {"msg": fields.String(required=True), "allowance_id": fields.String()},
)

allowance_response = Model(
    "AllowanceResponse",
    {"msg": fields.String(), "allowance": fields.Nested(allowance_model, required=True)},
)

allowance_all_response = Model(
    "AllowanceAllResponse",
    {"msg": fields.String(), "allowances": fields.List(fields.Nested(allowance_model))},
)

project_allowances_model = Model(
    "ProjectAllowances",
    {
        "allowance_ids": fields.List(
            fields.String(format="uuid"),
            required=True,
            description="Full set of allowances available for new shifts of the project; [] clears it",
        )
    },
)

project_allowances_response = Model(
    "ProjectAllowancesResponse",
    {
        "msg": fields.String(),
        "project_id": fields.String(),
        "allowance_ids": fields.List(fields.String(format="uuid")),
    },
)

allowance_filter_parser = reqparse.RequestParser()
allowance_filter_parser.add_argument("offset", type=int, default=0)
allowance_filter_parser.add_argument("limit", type=int, default=1000)
allowance_filter_parser.add_argument("name", type=str, help="Name contains (case-insensitive)")
allowance_filter_parser.add_argument("type", type=str, choices=("percentage", "fixed"))
allowance_filter_parser.add_argument("is_active", type=bool, help="true: active, false: archived")
allowance_filter_parser.add_argument(
    "project_id", type=str,
    help="Only allowances explicitly linked to this project (the link editor list)",
)
allowance_filter_parser.add_argument(
    "available_for_project_id", type=str,
    help="Only allowances selectable on this project: is_default or linked (combine with is_active=true)",
)

# OK-162: employee allowance periods.

employee_allowance_create_model = Model(
    "EmployeeAllowanceCreate",
    {
        "user": fields.String(required=True, format="uuid", description="Employee (not deleted)"),
        "allowance_id": fields.String(required=True, format="uuid", description="Active catalog allowance"),
        "start_date": fields.Integer(
            required=True, example=1796058000000,
            description="Unix epoch ms; first business day (Asia/Novosibirsk), inclusive",
        ),
        "end_date": fields.Integer(
            required=True, example=1796403600000,
            description="Unix epoch ms; last business day (Asia/Novosibirsk), inclusive; >= start_date",
        ),
    },
)

employee_allowance_edit_model = Model(
    "EmployeeAllowanceEdit",
    {
        "start_date": fields.Integer(required=False, description="Unix epoch ms"),
        "end_date": fields.Integer(required=False, description="Unix epoch ms"),
    },
)

employee_allowance_model = Model(
    "EmployeeAllowance",
    {
        "employee_allowance_id": fields.String(required=True),
        "user": fields.String(required=True, description="Employee id"),
        "user_name": fields.String(required=True),
        "allowance_id": fields.String(required=True),
        "start_date": fields.Integer(required=True, description="Unix epoch ms, inclusive day"),
        "end_date": fields.Integer(required=True, description="Unix epoch ms, inclusive day"),
        "cancelled": fields.Boolean(required=True),
        "cancelled_at": fields.Integer(required=False, allow_null=True),
        "cancelled_by": fields.String(required=False, allow_null=True),
        "created_at": fields.Integer(required=True),
        "created_by": fields.String(required=True),
        "updated_at": fields.Integer(required=False, allow_null=True),
        "updated_by": fields.String(required=False, allow_null=True),
        "allowance": fields.Nested(
            allowance_model, required=True,
            description="Current catalog row (name, type, current value, is_active)",
        ),
    },
)

# Error bodies go through the same marshal: null payload, field errors kept.
_error_field = fields.Raw(description="Validation errors by field (400 only)")

employee_allowance_response = Model(
    "EmployeeAllowanceResponse",
    {
        "msg": fields.String(),
        "employee_allowance": fields.Nested(
            employee_allowance_model, allow_null=True, description="null on error"
        ),
        "error": _error_field,
    },
)

employee_allowance_all_response = Model(
    "EmployeeAllowanceAllResponse",
    {
        "msg": fields.String(),
        "employee_allowances": fields.List(
            fields.Nested(employee_allowance_model), description="null on error"
        ),
        "error": _error_field,
    },
)

employee_allowance_filter_parser = reqparse.RequestParser()
employee_allowance_filter_parser.add_argument("offset", type=int, default=0)
employee_allowance_filter_parser.add_argument("limit", type=int, default=1000)
employee_allowance_filter_parser.add_argument("user", type=str, help="Employee id")
employee_allowance_filter_parser.add_argument("allowance_id", type=str)
employee_allowance_filter_parser.add_argument("cancelled", type=bool, help="true: cancelled, false: in force")
employee_allowance_filter_parser.add_argument(
    "date_from", type=int, help="Epoch ms: periods ending on or after it (overlap, as in /leaves/all)"
)
employee_allowance_filter_parser.add_argument(
    "date_to", type=int, help="Epoch ms: periods starting on or before it"
)
