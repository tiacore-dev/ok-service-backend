from uuid import UUID, uuid4

from sqlalchemy import insert, select, update

from app.adapters.notifications.sqlalchemy_repository import (
    SQLAlchemyNotificationRepository,
)
from app.database.models import Users
from app.database.models.notifications import NotificationMailings, Notifications
from app.use_cases.notifications.bulk import BulkForbiddenError, BulkRecipientsError


class BulkNotificationRepository(SQLAlchemyNotificationRepository):
    def __init__(self, actor_id):
        super().__init__()
        self.actor_id = actor_id
        self.mailing_id: UUID | None = None

    def _validate_creation(self, session, recipient_user_ids):
        ids = set(recipient_user_ids) | {self.actor_id}
        users = session.scalars(
            select(Users).where(Users.user_id.in_(ids)).order_by(Users.user_id).with_for_update()
        ).all()
        by_id = {user.user_id: user for user in users}
        actor = by_id.get(self.actor_id)
        if actor is None or actor.deleted or not actor.is_active or actor.role != "admin":
            raise BulkForbiddenError()
        if any(uid not in by_id or by_id[uid].deleted or not by_id[uid].is_active
               for uid in recipient_user_ids):
            raise BulkRecipientsError()

    def _create_in_session(self, session, notification, recipient_user_ids):
        result = super()._create_in_session(session, notification, recipient_user_ids)
        if self.was_replay:
            self.mailing_id = session.scalar(
                select(Notifications.mailing_id)
                .where(Notifications.notification_id == result.notification_id)
            )
            return result
        # Inserted only after the notification won its idempotency key, so a
        # replay or a rolled-back attempt never leaves an orphan mailing.
        self.mailing_id = uuid4()
        session.execute(insert(NotificationMailings).values(
            mailing_id=self.mailing_id,
            notification_type=result.notification_type,
            title=result.title,
            text=result.text,
            created_by=result.created_by,
            created_at=result.created_at,
        ))
        session.execute(
            update(Notifications)
            .where(Notifications.notification_id == result.notification_id)
            .values(mailing_id=self.mailing_id)
        )
        return result
