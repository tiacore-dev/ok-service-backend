from marshmallow import (
    Schema,
    ValidationError,
    fields,
    pre_load,
    validate,
    validates,
    validates_schema,
)

from app.schemas.shift_report_material_schemas import validate_positive_quantity
from app.schemas.validators import (
    validate_project_exists,
    validate_project_work_exists,
    validate_user_exists,
    validate_work_exists,
)


class ShiftReportDetailSchema(Schema):
    """Схема для валидации деталей отчета"""

    work = fields.String(
        required=True,
        error_messages={"required": "Field 'work' is required."},
        validate=[validate_work_exists],
    )

    quantity = fields.Float(
        required=True, error_messages={"required": "Field 'quantity' is required."}
    )

    summ = fields.Float(required=False)

    project_work = fields.String(
        required=True,
        error_messages={"required": "Field 'project_work' is required."},
        validate=[validate_project_work_exists],
    )


class ShiftReportCreateSchema(Schema):
    """Схема для валидации создания shift_report"""

    class Meta:
        unknown = "exclude"  # Исключать лишние поля

    user = fields.String(
        required=True,
        error_messages={"required": "Field 'user' is required."},
        validate=[validate_user_exists],
    )

    date = fields.Int(
        required=True, error_messages={"required": "Field 'date' is required."}
    )

    project = fields.String(
        required=True,
        error_messages={"required": "Field 'project' is required."},
        validate=[validate_project_exists],
    )

    date_start = fields.Int(required=False, allow_none=True)
    date_end = fields.Int(required=False, allow_none=True)
    lng_start = fields.Float(required=False, allow_none=True)
    ltd_start = fields.Float(required=False, allow_none=True)
    lng_end = fields.Float(required=False, allow_none=True)
    ltd_end = fields.Float(required=False, allow_none=True)

    distance_start = fields.Float(required=False, allow_none=True)
    distance_end = fields.Float(required=False, allow_none=True)

    signed = fields.Boolean(required=False)

    night_shift = fields.Boolean(required=False)

    extreme_conditions = fields.Boolean(required=False)
    short_shift = fields.Boolean(required=False)

    comment = fields.String(required=False, allow_none=True)

    details = fields.List(fields.Nested(ShiftReportDetailSchema), required=False)

    # Omitted and [] both mean no places; null is rejected like other lists.
    places = fields.List(fields.UUID(), required=False)
    # OK-161: catalog allowances; duplicates are ignored.
    allowances = fields.List(fields.UUID(), required=False)
    # Automatic (employee period) allowances not to apply; unknown ids are no-ops.
    excluded_allowances = fields.List(fields.UUID(), required=False)

    @validates_schema
    def validate_excluded_allowances(self, data, **kwargs):
        if set(data.get("allowances") or ()) & set(data.get("excluded_allowances") or ()):
            raise ValidationError(
                "An allowance cannot be both selected and excluded.",
                "excluded_allowances",
            )

    @validates("date")
    def validate_date(self, value):
        """Проверяем, что дата — корректный Unix timestamp"""
        if value < 0:
            raise ValidationError("Field 'date' must be a positive Unix timestamp.")

    @validates_schema
    def validate_date_range(self, data, **kwargs):
        """Убеждаемся, что временные значения заданы корректно"""
        for field_name in ["date_start", "date_end"]:
            if (
                field_name in data
                and data[field_name] is not None
                and data[field_name] < 0
            ):
                raise ValidationError(
                    f"Field '{field_name}' must be a positive Unix timestamp.",
                    field_name,
                )

        date_start = data.get("date_start")
        date_end = data.get("date_end")
        if date_start is not None and date_end is not None and date_end < date_start:
            raise ValidationError(
                "Field 'date_end' must be greater than or equal to 'date_start'.",
                "date_end",
            )


class ShiftReportBulkCreateSchema(ShiftReportCreateSchema):
    class Meta(ShiftReportCreateSchema.Meta):
        exclude = ("user",)

    user_ids = fields.List(
        fields.UUID(validate=lambda value: validate_user_exists(str(value))),
        required=True,
        validate=validate.Length(min=1),
    )


class ShiftReportEditSchema(Schema):
    class Meta:
        unknown = "exclude"  # Исключать лишние поля

    user = fields.String(
        required=False, allow_none=True, validate=[validate_user_exists]
    )
    date = fields.Int(required=False, allow_none=True)
    project = fields.String(
        required=False, allow_none=True, validate=[validate_project_exists]
    )
    date_start = fields.Int(required=False, allow_none=True)
    date_end = fields.Int(required=False, allow_none=True)
    lng_start = fields.Float(required=False, allow_none=True)
    ltd_start = fields.Float(required=False, allow_none=True)
    lng_end = fields.Float(required=False, allow_none=True)
    ltd_end = fields.Float(required=False, allow_none=True)
    distance_start = fields.Float(required=False, allow_none=True)
    distance_end = fields.Float(required=False, allow_none=True)
    signed = fields.Boolean(required=False, allow_none=True)
    night_shift = fields.Boolean(required=False, allow_none=True)
    extreme_conditions = fields.Boolean(required=False, allow_none=True)
    short_shift = fields.Boolean(required=False)
    deleted = fields.Boolean(required=False, allow_none=True)
    comment = fields.String(required=False, allow_none=True)
    # Omitted keeps the saved allowances; a list replaces them, [] removes all.
    allowances = fields.List(fields.UUID(), required=False)

    @validates_schema
    def validate_date_range(self, data, **kwargs):
        for field_name in ["date", "date_start", "date_end"]:
            if (
                field_name in data
                and data[field_name] is not None
                and data[field_name] < 0
            ):
                raise ValidationError(
                    f"Field '{field_name}' must be a positive Unix timestamp.",
                    field_name,
                )

        date_start = data.get("date_start")
        date_end = data.get("date_end")
        if date_start is not None and date_end is not None and date_end < date_start:
            raise ValidationError(
                "Field 'date_end' must be greater than or equal to 'date_start'.",
                "date_end",
            )


class ShiftReportFilterSchema(Schema):
    class Meta:
        unknown = "exclude"  # Исключать лишние поля

    offset = fields.Int(
        required=False,
        load_default=0,
        validate=validate.Range(min=0, error="Offset must be non-negative."),
    )
    limit = fields.Int(
        required=False,
        load_default=1000,
        validate=validate.Range(min=1, error="Limit must be at least 1."),
    )
    sort_by = fields.String(required=False)
    sort_order = fields.String(
        required=False,
        validate=validate.OneOf(
            ["asc", "desc"], error="Sort order must be 'asc' or 'desc'."
        ),
    )
    user = fields.List(fields.String(), required=False)
    date_from = fields.Int(required=False)
    date_to = fields.Int(required=False)
    date_start_from = fields.Int(required=False)
    date_start_to = fields.Int(required=False)
    date_end_from = fields.Int(required=False)
    date_end_to = fields.Int(required=False)
    project = fields.List(fields.String(), required=False)
    place_id = fields.List(fields.String(), required=False)
    lng_start = fields.Float(required=False)
    ltd_start = fields.Float(required=False)
    lng_end = fields.Float(required=False)
    ltd_end = fields.Float(required=False)
    distance_start = fields.Float(required=False)
    distance_end = fields.Float(required=False)
    night_shift = fields.Boolean(required=False)
    extreme_conditions = fields.Boolean(required=False)
    short_shift = fields.Boolean(required=False)
    signed = fields.Boolean(required=False)
    deleted = fields.Boolean(required=False)
    comment = fields.String(required=False)

    @pre_load
    def split_list_filters(self, data, **kwargs):
        """Normalize list-like filters (user, project) for IN queries."""
        for field_name in ["user", "project", "place_id"]:
            raw_value = data.get(field_name)
            if raw_value is None:
                continue

            values: list[str] = []
            if isinstance(raw_value, str):
                values = raw_value.split(",")
            elif isinstance(raw_value, list):
                for item in raw_value:
                    if isinstance(item, str) and "," in item:
                        values.extend(item.split(","))
                    else:
                        values.append(item)
            else:
                continue

            data[field_name] = [str(val).strip() for val in values if str(val).strip()]
        return data


class ShiftReportImportMaterialSchema(Schema):
    """OK-178: actual consumption of one project material row."""

    project_material = fields.UUID(required=True)
    quantity = fields.Float(required=True, validate=[validate_positive_quantity])


class ShiftReportImportItemSchema(Schema):
    """OK-178: one completed work and only the materials actually used for it."""

    project_work = fields.UUID(required=True)
    quantity = fields.Float(required=True, validate=[validate_positive_quantity])
    materials = fields.List(
        fields.Nested(ShiftReportImportMaterialSchema), load_default=list
    )


class ShiftReportImportSchema(Schema):
    """OK-178: `POST /shift_reports/import`. Unknown keys are rejected (RAISE)."""

    shift_report = fields.UUID(required=True)
    items = fields.List(
        fields.Nested(ShiftReportImportItemSchema),
        required=True,
        validate=validate.Length(min=1),
    )
