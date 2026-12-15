from marshmallow import Schema, fields, validate
from app.schemas.validators import validate_work_category_exists


class WorkCreateSchema(Schema):
    class Meta:
        unknown = "exclude"  # Исключать лишние поля

    name = fields.String(required=True, error_messages={
                         "required": "Field 'name' is required."})
    category = fields.String(required=False, validate=[
                             validate_work_category_exists])
    measurement_unit = fields.UUID(required=False, allow_none=True)


class WorkEditSchema(Schema):
    class Meta:
        unknown = "exclude"  # Исключать лишние поля

    name = fields.String(required=False, allow_none=True)
    category = fields.String(
        required=False, allow_none=True, validate=[
            validate_work_category_exists])
    measurement_unit = fields.UUID(
        required=False, allow_none=True)
    deleted = fields.Boolean(required=False, allow_none=True)


class WorkFilterSchema(Schema):
    class Meta:
        unknown = "exclude"  # Исключать лишние поля

    offset = fields.Int(required=False, load_default=0, validate=validate.Range(
        min=0, error="Offset must be non-negative."))
    limit = fields.Int(required=False, validate=validate.Range(
        min=1, error="Limit must be at least 1."))
    name = fields.String(required=False)
    measurement_unit = fields.UUID(required=False)
    deleted = fields.Boolean(required=False)
    category = fields.UUID(required=False)
    shift_report = fields.UUID(required=False)
    # Keys not starting with "price" pass; price keys must name a grade 0-4 (work_prices.category).
    sort_by = fields.String(required=False, validate=validate.Regexp(
        r"(?!price)|price[0-4]\Z", error="Price sort key must be price0..price4."))
    sort_order = fields.String(required=False, validate=validate.OneOf(
        ["asc", "desc"], error="Sort order must be 'asc' or 'desc'."))
