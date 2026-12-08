from typing import Protocol
from uuid import UUID

from app.domain.attachments import Attachment

from .sqlalchemy_repository import SQLAlchemyAttachmentRepository


class AttachmentViewRepository(Protocol):
    def list_attachments(
        self, target_type: str, target_id: UUID
    ) -> list[Attachment]: ...


def attachment_response(attachment: Attachment, target_type: str) -> dict[str, object]:
    """Serialize attachment metadata; only shift reports expose the nested uploader."""
    created_by: object = str(attachment.created_by)
    if target_type == "shift_report":
        created_by = {
            "id": str(attachment.created_by),
            "login": attachment.created_by_login,
            "name": attachment.created_by_name,
        }
    return {
        "attachment_id": str(attachment.attachment_id),
        "name": attachment.name,
        "file_size": attachment.file_size,
        "checksum": attachment.checksum,
        "meta": attachment.meta,
        "created_at": attachment.created_at,
        "created_by": created_by,
    }


def list_attachment_view_data(
    target_type: str,
    target_id: UUID,
    repository: AttachmentViewRepository | None = None,
    storage: object | None = None,
) -> list[dict[str, object]]:
    """Build attachment metadata for an already authorized view."""
    attachment_repository = repository or SQLAlchemyAttachmentRepository()
    return [
        attachment_response(attachment, target_type)
        for attachment in attachment_repository.list_attachments(target_type, target_id)
    ]
