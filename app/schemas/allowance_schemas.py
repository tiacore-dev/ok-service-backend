from marshmallow import Schema, fields, validate

from app.domain.allowances import ALLOWANCE_TYPES

_TYPE = validate.OneOf(ALLOWANCE_TYPES, error="Field 'type' must be 'percentage' or 'fixed'.")


class AllowanceCreateSchema(Schema):
    class Meta:
        unknown = "exclude"

    name = fields.String(
        required=True,
        validate=validate.Length(min=1, max=255),
        error_messages={"required": "Field 'name' is required."},
    )
    type = fields.String(required=True, validate=_TYPE)
    # Percent units for "percentage" (25 means +25%), money for "fixed"; may be negative.
    value = fields.Decimal(required=True, allow_nan=False)
    is_active = fields.Boolean(required=False, load_default=True)
    # OK-182: available on every specification (not auto-applied).
    is_default = fields.Boolean(required=False, load_default=False)


class AllowanceEditSchema(Schema):
    class Meta:
        unknown = "exclude"

    name = fields.String(required=False, validate=validate.Length(min=1, max=255))
    type = fields.String(required=False, validate=_TYPE)
    value = fields.Decimal(required=False, allow_nan=False)
    # false archives the allowance: it stays on historical shifts only.
    is_active = fields.Boolean(required=False)
    # Omitted keeps the stored value.
    is_default = fields.Boolean(required=False)


class AllowanceFilterSchema(Schema):
    class Meta:
        unknown = "exclude"

    offset = fields.Int(required=False, load_default=0, validate=validate.Range(min=0))
    limit = fields.Int(required=False, load_default=1000, validate=validate.Range(min=1))
    name = fields.String(required=False)
    type = fields.String(required=False, validate=_TYPE)
    is_active = fields.Boolean(required=False)
    project_id = fields.UUID(required=False)
    available_for_project_id = fields.UUID(required=False)


class ProjectAllowancesSchema(Schema):
    class Meta:
        unknown = "exclude"

    allowance_ids = fields.List(fields.UUID(), required=True)


# OK-162: employee allowance periods. Dates are epoch ms (docs/time-contract.md).


class EmployeeAllowanceCreateSchema(Schema):
    class Meta:
        unknown = "exclude"

    user = fields.UUID(required=True, error_messages={"required": "Field 'user' is required."})
    allowance_id = fields.UUID(required=True)
    start_date = fields.Int(required=True, strict=True)
    end_date = fields.Int(required=True, strict=True)


class EmployeeAllowanceEditSchema(Schema):
    class Meta:
        unknown = "exclude"

    start_date = fields.Int(required=False, strict=True)
    end_date = fields.Int(required=False, strict=True)


class EmployeeAllowanceFilterSchema(Schema):
    class Meta:
        unknown = "exclude"

    offset = fields.Int(required=False, load_default=0, validate=validate.Range(min=0))
    limit = fields.Int(required=False, load_default=1000, validate=validate.Range(min=1))
    user = fields.UUID(required=False)
    allowance_id = fields.UUID(required=False)
    cancelled = fields.Boolean(required=False)
    date_from = fields.Int(required=False)
    date_to = fields.Int(required=False)
