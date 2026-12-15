"""Session-bound notification and device APIs."""
from functools import wraps
from typing import TypedDict
from uuid import UUID

from flask import current_app, g, request
from flask_jwt_extended import jwt_required
from flask_restx import Namespace, Resource, fields
from marshmallow import ValidationError

from app.adapters.notifications import SQLAlchemyNotificationRepository
from app.adapters.notifications.bulk_repository import BulkNotificationRepository
from app.adapters.notifications.mailing_repository import (
    SQLAlchemyMailingJournalRepository,
)
from app.adapters.push_subscriptions import SQLAlchemyPushSubscriptionRepository
from app.database import db_globals
from app.database.models import Users
from app.decorators.api_key_or_jwt_required import api_key_or_jwt_required
from app.domain.notifications import (
    MailingFilters,
    NotificationIdempotencyConflictError,
    NotificationQueryValidationError,
    NotificationValidationError,
)
from app.use_cases.notifications import (
    CountUnviewedNotificationsUseCase,
    ListNotificationHistoryUseCase,
    MarkNotificationViewedUseCase,
)
from app.use_cases.notifications.bulk import (
    BulkForbiddenError,
    BulkNotificationUseCase,
    BulkRecipientsError,
)
from app.use_cases.notifications.mailings import MailingJournalUseCase
from app.use_cases.push_subscriptions import (
    ListPushSubscriptions,
    RevokePushSubscription,
)
from app.web.notifications.schemas import (
    BulkNotificationSchema,
    MailingItemSchema,
    MailingListQuerySchema,
    MailingRecipientItemSchema,
    NotificationItemSchema,
    NotificationListQuerySchema,
)

notification_ns = Namespace("notifications", description="Personal and administrative notifications")

PAGE_PARAMS = {
    "offset": {"type": "integer", "default": 0, "description": "Non-negative offset"},
    "limit": {"type": "integer", "default": 50, "description": "1 to 100"},
}
mailing_model = notification_ns.model("NotificationMailing", {
    "mailing_id": fields.String(required=True),
    "notification_type": fields.String(required=True, example="admin.bulk"),
    "title": fields.String(required=True),
    "text": fields.String(required=True),
    "created_at": fields.Integer(required=True, description="Unix epoch milliseconds UTC"),
    "author_id": fields.String(description="null if the author was hard-deleted"),
    "author_name": fields.String(),
    "total_count": fields.Integer(required=True, description="All recipients of the mailing"),
    "read_count": fields.Integer(required=True),
    "unread_count": fields.Integer(required=True),
})
mailing_list_model = notification_ns.model("NotificationMailingList", {
    "items": fields.List(fields.Nested(mailing_model), required=True),
    "offset": fields.Integer(required=True),
    "limit": fields.Integer(required=True),
})
mailing_recipient_model = notification_ns.model("NotificationMailingRecipient", {
    "notification_id": fields.String(required=True),
    "user_id": fields.String(required=True),
    "user_name": fields.String(required=True),
    "viewed": fields.Boolean(required=True),
    "viewed_at": fields.Integer(description="First view, Unix epoch milliseconds UTC"),
})
mailing_recipient_list_model = notification_ns.model("NotificationMailingRecipientList", {
    "items": fields.List(fields.Nested(mailing_recipient_model), required=True),
    "offset": fields.Integer(required=True),
    "limit": fields.Integer(required=True),
})


def secured(fn):
    # API keys provide an additional route permission, never a user identity.
    @wraps(fn)
    @jwt_required()
    def wrapped(*args, **kwargs):
        if "API-Key" in request.headers:
            if not request.headers.get("API-Key"):
                return {"msg": "Invalid API key"}, 403
            check = api_key_or_jwt_required(lambda: None)()
            if check is not None:
                return check
        return fn(*args, **kwargs)
    return wrapped


def current_user():
    return UUID(str(g.jwt_current_user["user_id"]))


class PageParams(TypedDict):
    offset: int
    limit: int


class BulkParams(TypedDict):
    recipient_user_ids: list[UUID]
    title: str
    text: str
    link: str | None
    idempotency_key: str


def bulk_params() -> BulkParams:
    loaded = BulkNotificationSchema().load(request.get_json(silent=True) or {})
    if not isinstance(loaded, dict):
        raise RuntimeError("Invalid bulk notification schema result")
    recipients = loaded.get("recipient_user_ids")
    title, text = loaded.get("title"), loaded.get("text")
    link, key = loaded.get("link"), loaded.get("idempotency_key")
    if (not isinstance(recipients, list)
            or not all(isinstance(item, UUID) for item in recipients)
            or not isinstance(title, str) or not isinstance(text, str)
            or (link is not None and not isinstance(link, str))
            or not isinstance(key, str)):
        raise RuntimeError("Invalid bulk notification schema result")
    return {"recipient_user_ids": recipients, "title": title, "text": text,
            "link": link, "idempotency_key": key}


def page() -> PageParams:
    loaded = NotificationListQuerySchema().load(request.args.to_dict())
    if not isinstance(loaded, dict):
        raise RuntimeError("Invalid pagination schema result")
    offset, limit = loaded.get("offset"), loaded.get("limit")
    if not isinstance(offset, int) or not isinstance(limit, int):
        raise RuntimeError("Invalid pagination schema result")
    return {"offset": offset, "limit": limit}


def mailing_query() -> tuple[MailingFilters, PageParams]:
    loaded = MailingListQuerySchema().load(request.args.to_dict())
    if not isinstance(loaded, dict):
        raise TypeError("Invalid mailing query schema result")
    offset, limit = loaded.get("offset"), loaded.get("limit")
    search, recipient_id = loaded.get("search"), loaded.get("recipient_id")
    date_from, date_to = loaded.get("date_from"), loaded.get("date_to")
    if (not isinstance(offset, int) or not isinstance(limit, int)
            or (search is not None and not isinstance(search, str))
            or (recipient_id is not None and not isinstance(recipient_id, UUID))
            or (date_from is not None and not isinstance(date_from, int))
            or (date_to is not None and not isinstance(date_to, int))):
        raise TypeError("Invalid mailing query schema result")
    return MailingFilters(search, recipient_id, date_from, date_to), {"offset": offset, "limit": limit}


def mailing_journal() -> MailingJournalUseCase:
    return MailingJournalUseCase(SQLAlchemyMailingJournalRepository())


def admin_target(user_id):
    if g.jwt_current_user.get("role") != "admin":
        return {"msg": "Forbidden"}, 403
    factory = db_globals.Session
    if factory is None:
        raise RuntimeError("Database session is not initialized")
    with factory() as session:
        user = session.get(Users, user_id)
        if user is None or user.deleted:
            return {"msg": "User not found"}, 404
    return None


def list_history(user_id):
    try:
        params = page()
    except ValidationError as error:
        return {"error": error.messages}, 400
    items = ListNotificationHistoryUseCase(SQLAlchemyNotificationRepository()).execute(user_id, **params)
    return {"items": NotificationItemSchema(many=True).dump(items), **params}, 200


def list_devices(user_id):
    try:
        params = page()
    except ValidationError as error:
        return {"error": error.messages}, 400
    items = ListPushSubscriptions(SQLAlchemyPushSubscriptionRepository()).execute(user_id, **params)
    return {"items": [{"subscription_id": str(item.subscription_id), "platform": item.platform,
                       "active": item.active, "created_at": item.created_at,
                       "updated_at": item.updated_at, "revoked_at": item.revoked_at}
                      for item in items], **params}, 200


@notification_ns.route("")
class NotificationHistory(Resource):
    @secured
    def get(self):
        return list_history(current_user())


@notification_ns.route("/unread-count")
class UnreadCount(Resource):
    @secured
    def get(self):
        return {"count": CountUnviewedNotificationsUseCase(SQLAlchemyNotificationRepository()).execute(current_user())}, 200


@notification_ns.route("/<uuid:notification_id>/view")
class NotificationViewed(Resource):
    @secured
    def post(self, notification_id):
        try:
            browser_id = UUID(str(request.cookies.get(current_app.config["BROWSER_ID_COOKIE_NAME"])))
        except (TypeError, ValueError):
            return {"msg": "Browser identity is required"}, 401
        item = MarkNotificationViewedUseCase(SQLAlchemyNotificationRepository()).execute(notification_id, current_user(), browser_id)
        if item is None:
            return {"msg": "Notification not found"}, 404
        return {"notification_id": str(item.notification_id), "viewed": item.viewed, "viewed_at": item.viewed_at}, 200


@notification_ns.route("/push/subscriptions")
class Devices(Resource):
    @secured
    def get(self):
        return list_devices(current_user())


@notification_ns.route("/push/subscriptions/<uuid:subscription_id>")
class Device(Resource):
    @secured
    def delete(self, subscription_id):
        item = RevokePushSubscription(SQLAlchemyPushSubscriptionRepository()).execute(subscription_id, current_user())
        return ({"msg": "Subscription not found"}, 404) if item is None else ("", 204)


@notification_ns.route("/admin/users/<uuid:user_id>")
class AdminHistory(Resource):
    @secured
    def get(self, user_id):
        error = admin_target(user_id)
        return error if error else list_history(user_id)


@notification_ns.route("/admin/bulk")
class AdminBulk(Resource):
    @secured
    def post(self):
        if g.jwt_current_user.get("role") != "admin":
            return {"msg": "Forbidden"}, 403
        try:
            data = bulk_params()
            actor_id = current_user()
            repository = BulkNotificationRepository(actor_id)
            result = BulkNotificationUseCase(repository).execute(
                actor_id, tuple(data["recipient_user_ids"]), data["title"], data["text"],
                data["link"], data["idempotency_key"]
            )
            return {"notification_id": str(result.notification_id),
                    "mailing_id": str(repository.mailing_id) if repository.mailing_id else None,
                    "recipient_count": len(data["recipient_user_ids"]),
                    "created_at": result.created_at, "replayed": repository.was_replay}, (200 if repository.was_replay else 201)
        except ValidationError as error:
            return {"error": error.messages}, 400
        except NotificationValidationError as error:
            return {"msg": str(error)}, 400
        except BulkForbiddenError:
            return {"msg": "Forbidden"}, 403
        except BulkRecipientsError:
            return {"msg": "One or more recipients are unavailable"}, 400
        except NotificationIdempotencyConflictError:
            return {"msg": "Idempotency key conflict"}, 409
        except Exception:
            current_app.logger.exception("Bulk notification creation failed")
            return {"msg": "Internal server error"}, 500


@notification_ns.route("/admin/users/<uuid:user_id>/push/subscriptions")
class AdminDevices(Resource):
    @secured
    def get(self, user_id):
        error = admin_target(user_id)
        return error if error else list_devices(user_id)


@notification_ns.route("/admin/mailings")
class AdminMailings(Resource):
    @notification_ns.doc(params={
        **PAGE_PARAMS,
        "search": "Case-insensitive substring of title or text (blank is ignored)",
        "recipient_id": "Only mailings sent to this user UUID; counters stay global",
        "date_from": "Inclusive lower bound of created_at, Unix epoch ms",
        "date_to": "Inclusive upper bound of created_at, Unix epoch ms",
    })
    @notification_ns.response(200, "Success", mailing_list_model)
    @secured
    def get(self):
        if g.jwt_current_user.get("role") != "admin":
            return {"msg": "Forbidden"}, 403
        try:
            filters, params = mailing_query()
            items = mailing_journal().list(filters, **params)
        except ValidationError as error:
            return {"error": error.messages}, 400
        except NotificationQueryValidationError as error:
            return {"msg": str(error)}, 400
        return {"items": MailingItemSchema(many=True).dump(items), **params}, 200


@notification_ns.route("/admin/mailings/<uuid:mailing_id>")
class AdminMailing(Resource):
    @notification_ns.response(200, "Success", mailing_model)
    @secured
    def get(self, mailing_id):
        if g.jwt_current_user.get("role") != "admin":
            return {"msg": "Forbidden"}, 403
        item = mailing_journal().get(mailing_id)
        if item is None:
            return {"msg": "Mailing not found"}, 404
        return MailingItemSchema().dump(item), 200


@notification_ns.route("/admin/mailings/<uuid:mailing_id>/recipients")
class AdminMailingRecipients(Resource):
    @notification_ns.doc(params=PAGE_PARAMS)
    @notification_ns.response(200, "Success", mailing_recipient_list_model)
    @secured
    def get(self, mailing_id):
        if g.jwt_current_user.get("role") != "admin":
            return {"msg": "Forbidden"}, 403
        try:
            params = page()
            items = mailing_journal().recipients(mailing_id, **params)
        except ValidationError as error:
            return {"error": error.messages}, 400
        if items is None:
            return {"msg": "Mailing not found"}, 404
        return {"items": MailingRecipientItemSchema(many=True).dump(items), **params}, 200
