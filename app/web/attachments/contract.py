from flask_restx import Model, fields


attachment_view_model = Model(
    "AttachmentView",
    {
        "attachment_id": fields.String(required=True),
        "name": fields.String(required=True),
        "file_size": fields.Integer(required=True),
        "checksum": fields.String(required=True),
        "meta": fields.Raw(required=True),
        "created_at": fields.Integer(required=True),
        "created_by": fields.String(required=True),
    },
)

attachment_uploader_model = Model(
    "AttachmentUploader",
    {
        "id": fields.String(required=True, description="Uploader user_id"),
        "login": fields.String(
            required=True, allow_null=True, description="Null if the user is unavailable"
        ),
        "name": fields.String(
            required=True, allow_null=True, description="Null if the user is unavailable"
        ),
    },
)

shift_report_attachment_view_model = Model(
    "ShiftReportAttachmentView",
    {
        **attachment_view_model,
        "created_at": fields.Integer(
            required=True, description="Unix epoch milliseconds (UTC): upload time"
        ),
        "created_by": fields.Nested(
            attachment_uploader_model, required=True, description="Uploader"
        ),
    },
)
