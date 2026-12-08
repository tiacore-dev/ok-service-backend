"""SQL read model for the administrative mailing journal."""
from __future__ import annotations

from uuid import UUID

from sqlalchemy import exists, func, or_, select, true

from app.database import db_globals
from app.database.models import Users
from app.database.models.notifications import (
    NotificationMailings,
    NotificationRecipients,
    Notifications,
)
from app.domain.notifications import MailingFilters, MailingRecipient, MailingSummary


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class SQLAlchemyMailingJournalRepository:
    @staticmethod
    def _session():
        factory = db_globals.Session
        if factory is None:
            raise RuntimeError("Database session is not initialized")
        return factory()

    def _summaries(self, mailing_filter, offset: int | None, limit: int | None) -> list[MailingSummary]:
        m = NotificationMailings
        page = select(m).where(*mailing_filter).order_by(m.created_at.desc(), m.mailing_id.desc())
        if offset is not None:
            page = page.offset(offset).limit(limit)
        page = page.subquery()
        # Counters always cover every recipient of the mailing; filters only pick mailings.
        counts = (
            select(
                func.count(NotificationRecipients.notification_recipient_id).label("total"),
                func.count().filter(NotificationRecipients.viewed.is_(True)).label("read"),
            )
            .select_from(Notifications)
            .join(NotificationRecipients,
                  NotificationRecipients.notification_id == Notifications.notification_id)
            .where(Notifications.mailing_id == page.c.mailing_id)
            .lateral()
        )
        statement = (
            select(page, Users.name, counts.c.total, counts.c.read)
            .outerjoin(Users, Users.user_id == page.c.created_by)
            .join(counts, true())
            .order_by(page.c.created_at.desc(), page.c.mailing_id.desc())
        )
        with self._session() as session:
            return [
                MailingSummary(
                    mailing_id=row.mailing_id,
                    notification_type=row.notification_type,
                    title=row.title,
                    text=row.text,
                    created_at=row.created_at,
                    author_id=row.created_by,
                    author_name=row.name,
                    total_count=row.total,
                    read_count=row.read,
                )
                for row in session.execute(statement)
            ]

    def list_mailings(
        self, filters: MailingFilters, offset: int, limit: int
    ) -> list[MailingSummary]:
        m = NotificationMailings
        conditions = []
        if filters.search is not None:
            pattern = f"%{_escape_like(filters.search)}%"
            conditions.append(or_(m.title.ilike(pattern, escape="\\"),
                                  m.text.ilike(pattern, escape="\\")))
        if filters.recipient_id is not None:
            conditions.append(exists().where(
                Notifications.mailing_id == m.mailing_id,
                NotificationRecipients.notification_id == Notifications.notification_id,
                NotificationRecipients.user_id == filters.recipient_id,
            ))
        if filters.date_from is not None:
            conditions.append(m.created_at >= filters.date_from)
        if filters.date_to is not None:
            conditions.append(m.created_at <= filters.date_to)
        return self._summaries(conditions, offset, limit)

    def get_mailing(self, mailing_id: UUID) -> MailingSummary | None:
        found = self._summaries([NotificationMailings.mailing_id == mailing_id], None, None)
        return found[0] if found else None

    def mailing_exists(self, mailing_id: UUID) -> bool:
        statement = select(exists().where(NotificationMailings.mailing_id == mailing_id))
        with self._session() as session:
            return bool(session.scalar(statement))

    def list_recipients(
        self, mailing_id: UUID, offset: int, limit: int
    ) -> list[MailingRecipient]:
        r = NotificationRecipients
        statement = (
            select(r.notification_id, r.user_id, Users.name, r.viewed, r.viewed_at)
            .join(Notifications, Notifications.notification_id == r.notification_id)
            .join(Users, Users.user_id == r.user_id)
            .where(Notifications.mailing_id == mailing_id)
            .order_by(Users.name, r.user_id, r.notification_id)
            .offset(offset)
            .limit(limit)
        )
        with self._session() as session:
            return [
                MailingRecipient(
                    notification_id=row.notification_id,
                    user_id=row.user_id,
                    user_name=row.name,
                    viewed=row.viewed,
                    viewed_at=row.viewed_at,
                )
                for row in session.execute(statement)
            ]
