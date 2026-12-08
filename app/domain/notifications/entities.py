from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class Notification:
    notification_id: UUID
    notification_type: str
    title: str
    text: str
    created_at: int
    idempotency_key: str
    created_by: UUID | None = None
    link: str | None = None
    related_entity_type: str | None = None
    related_entity_id: str | None = None


@dataclass(frozen=True, slots=True)
class NotificationView:
    notification_id: UUID
    notification_type: str
    title: str
    text: str
    created_at: int
    notification_recipient_id: UUID
    user_id: UUID
    viewed: bool
    viewed_at: int | None
    link: str | None = None
    related_entity_type: str | None = None
    related_entity_id: str | None = None
    browser_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class NotificationRecipient:
    notification_recipient_id: UUID
    notification_id: UUID
    user_id: UUID
    viewed: bool
    viewed_at: int | None
    browser_id: UUID | None


@dataclass(frozen=True, slots=True)
class MailingSummary:
    """A manual mailing with read counters derived from all of its recipients."""

    mailing_id: UUID
    notification_type: str
    title: str
    text: str
    created_at: int
    author_id: UUID | None
    author_name: str | None
    total_count: int
    read_count: int

    @property
    def unread_count(self) -> int:
        return self.total_count - self.read_count


@dataclass(frozen=True, slots=True)
class MailingRecipient:
    notification_id: UUID
    user_id: UUID
    user_name: str
    viewed: bool
    viewed_at: int | None


@dataclass(frozen=True, slots=True)
class MailingFilters:
    search: str | None = None
    recipient_id: UUID | None = None
    # Inclusive Unix-millisecond bounds on the mailing's created_at.
    date_from: int | None = None
    date_to: int | None = None
