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
    "project_id", type=str, help="Only allowances available for this project (specification)"
)
