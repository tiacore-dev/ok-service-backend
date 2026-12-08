"""Create comment notifications in the caller's transaction (OK-159)."""

from app.adapters.notifications.sqlalchemy_repository import (
    SQLAlchemyNotificationRepository,
)
from app.database.models import Projects, Users
from app.use_cases.notifications import (
    CreateNotificationCommand,
    CreateNotificationUseCase,
)


def comment_recipient_candidates(kind, author_role, employee_id, leader_id):
    """Documented matrix; other roles (e.g. manager on shifts) notify nobody."""
    if kind == "acceptance":
        return (leader_id,)
    return {
        "user": (leader_id,),
        "project-leader": (employee_id,),
        "admin": (employee_id, leader_id),
    }.get(author_role, ())


def notify_comment_created(session, kind, parent, comment_id, actor, can_access):
    project_id = parent.project if kind == "shift" else parent.project_id
    project = session.get(Projects, project_id)
    candidates = comment_recipient_candidates(
        kind,
        actor.role,
        parent.user if kind == "shift" else None,
        project.project_leader,
    )
    recipients = tuple(
        user_id
        for user_id in dict.fromkeys(candidates)
        if user_id is not None and user_id != actor.user_id and can_access(user_id)
    )
    # Empty set: no notification and no delivery jobs, and no fallback recipient.
    if not recipients:
        return
    author = session.get(Users, actor.user_id)
    author_name = author.name if author is not None else "Пользователь"
    # Comment text is deliberately not copied: it would leave the access-checked thread via push.
    if kind == "shift":
        entity_type, entity_id, link = (
            "shift_report",
            parent.shift_report_id,
            f"/shifts/{parent.shift_report_id}",
        )
        title, text = (
            "Новый комментарий к смене",
            f"{author_name} оставляет комментарий к смене №{parent.number}.",
        )
    else:
        entity_type, entity_id, link = (
            "acceptance",
            parent.id,
            f"/acceptances/{parent.id}",
        )
        title, text = (
            "Новый комментарий к приёмке",
            f"{author_name} оставляет комментарий к приёмке по спецификации «{project.name}».",
        )
    CreateNotificationUseCase(SQLAlchemyNotificationRepository(session)).execute(
        CreateNotificationCommand(
            idempotency_key=f"{entity_type}.comment_created:{comment_id}",
            notification_type=f"{entity_type}.comment_created",
            title=title,
            text=text,
            recipient_user_ids=recipients,
            created_by=actor.user_id,
            link=link,
            related_entity_type=entity_type,
            related_entity_id=str(entity_id),
        )
    )
