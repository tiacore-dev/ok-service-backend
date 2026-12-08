"""Read-only administrative mailing journal; never changes recipient read state."""
from __future__ import annotations

from dataclasses import dataclass, replace
from uuid import UUID

from app.domain.notifications import (
    MailingFilters,
    MailingRecipient,
    MailingSummary,
    NotificationQueryValidationError,
)

from .ports import MailingJournalRepository
from .read_notifications import DEFAULT_LIMIT, _validate_page


@dataclass(slots=True)
class MailingJournalUseCase:
    repository: MailingJournalRepository

    def list(
        self, filters: MailingFilters, offset: int = 0, limit: int = DEFAULT_LIMIT
    ) -> list[MailingSummary]:
        _validate_page(offset, limit)
        if (filters.date_from is not None and filters.date_to is not None
                and filters.date_from > filters.date_to):
            raise NotificationQueryValidationError("date_from must not be after date_to")
        search = (filters.search or "").strip() or None
        return self.repository.list_mailings(replace(filters, search=search), offset, limit)

    def get(self, mailing_id: UUID) -> MailingSummary | None:
        return self.repository.get_mailing(mailing_id)

    def recipients(
        self, mailing_id: UUID, offset: int = 0, limit: int = DEFAULT_LIMIT
    ) -> list[MailingRecipient] | None:
        _validate_page(offset, limit)
        if not self.repository.mailing_exists(mailing_id):
            return None
        return self.repository.list_recipients(mailing_id, offset, limit)
