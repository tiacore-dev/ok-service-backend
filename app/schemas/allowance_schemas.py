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


class AllowanceEditSchema(Schema):
    class Meta:
        unknown = "exclude"

    name = fields.String(required=False, validate=validate.Length(min=1, max=255))
    type = fields.String(required=False, validate=_TYPE)
    value = fields.Decimal(required=False, allow_nan=False)
    # false archives the allowance: it stays on historical shifts only.
    is_active = fields.Boolean(required=False)


class AllowanceFilterSchema(Schema):
    class Meta:
        unknown = "exclude"

    offset = fields.Int(required=False, load_default=0, validate=validate.Range(min=0))
    limit = fields.Int(required=False, load_default=1000, validate=validate.Range(min=1))
    name = fields.String(required=False)
    type = fields.String(required=False, validate=_TYPE)
    is_active = fields.Boolean(required=False)
    project_id = fields.UUID(required=False)


class ProjectAllowancesSchema(Schema):
    class Meta:
        unknown = "exclude"

    allowance_ids = fields.List(fields.UUID(), required=True)
