from __future__ import annotations

from typing import Protocol
from uuid import UUID

from app.domain.notifications import (
    MailingFilters,
    MailingRecipient,
    MailingSummary,
    Notification,
    NotificationRecipient,
    NotificationView,
)


class NotificationCreationRepository(Protocol):
    def create_notification(
        self,
        notification: Notification,
        recipient_user_ids: tuple[UUID, ...],
    ) -> Notification: ...


class NotificationRepository(NotificationCreationRepository, Protocol):

    def list_history(
        self, user_id: UUID, offset: int, limit: int
    ) -> list[NotificationView]: ...

    def list_unviewed(
        self, user_id: UUID, offset: int, limit: int
    ) -> list[NotificationView]: ...

    def count_unviewed(self, user_id: UUID) -> int: ...

    def get_for_user(
        self, notification_id: UUID, user_id: UUID
    ) -> NotificationView | None: ...

    def mark_viewed(
        self, notification_id: UUID, user_id: UUID, browser_id: UUID
    ) -> NotificationRecipient | None: ...


class MailingJournalRepository(Protocol):
    def list_mailings(
        self, filters: MailingFilters, offset: int, limit: int
    ) -> list[MailingSummary]: ...

    def get_mailing(self, mailing_id: UUID) -> MailingSummary | None: ...

    def mailing_exists(self, mailing_id: UUID) -> bool: ...

    def list_recipients(
        self, mailing_id: UUID, offset: int, limit: int
    ) -> list[MailingRecipient]: ...
