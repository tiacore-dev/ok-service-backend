"""OK-159: notifications for shift report and acceptance comments (real PostgreSQL)."""

from uuid import UUID, uuid4

import pytest

from app.adapters.report_comments import notifications as comment_notifications
from app.adapters.report_comments.notifications import (
    comment_recipient_candidates,
    notify_comment_created,
)
from app.database.models import (
    AcceptanceComments,
    Acceptances,
    AuthSessions,
    NotificationRecipients,
    Notifications,
    Projects,
    PushDeliveries,
    PushSubscriptions,
    ShiftReportComments,
    ShiftReports,
    Users,
)
from app.database.time_utils import utc_epoch_milliseconds
from app.use_cases.report_comments.service import (
    CommentActor,
    CommentError,
    ReportCommentService,
)


def _uid(seed):
    return UUID(seed["user_id"])


def _make_user(db_session, role, **extra):
    user_id = uuid4()
    user = Users(
        user_id=user_id,
        login=f"u-{user_id}",
        name=f"{role} user",
        role=role,
        created_by=user_id,
        deleted=False,
        **extra,
    )
    user.set_password("ok159-test")
    db_session.add(user)
    db_session.commit()
    return user_id


def _set_leader(db_session, project_id, leader_id):
    db_session.get(Projects, UUID(project_id)).project_leader = leader_id
    db_session.commit()


def _comment(kind, parent_id, author_id, role, text="Текст"):
    return ReportCommentService().create(
        kind, UUID(str(parent_id)), CommentActor(author_id, role), text, None
    )


def _recipients(db_session, notification):
    return sorted(
        r.user_id
        for r in db_session.query(NotificationRecipients).filter_by(
            notification_id=notification.notification_id
        )
    )


def _notifications(db_session):
    db_session.expire_all()
    return db_session.query(Notifications).order_by(Notifications.created_at).all()


@pytest.fixture
def shift(seed_shift_report, seed_project, seed_leader, db_session):
    """Shift of seed_user on a specification led by seed_leader."""
    _set_leader(db_session, seed_project["project_id"], _uid(seed_leader))
    return seed_shift_report


def test_candidates_are_relation_based_not_role_based():
    employee, leader = uuid4(), uuid4()
    assert comment_recipient_candidates("shift", employee, leader) == (
        employee,
        leader,
    )
    assert comment_recipient_candidates("acceptance", None, leader) == (leader,)


@pytest.mark.parametrize(
    "author_key, expected_keys",
    [
        ("seed_user", ["seed_leader"]),
        ("seed_leader", ["seed_user"]),
        ("seed_admin", ["seed_user", "seed_leader"]),
    ],
)
def test_shift_matrix_payload_and_signed_shift(
    request, db_session, shift, author_key, expected_keys
):
    seeds = {
        key: request.getfixturevalue(key)
        for key in ("seed_user", "seed_leader", "seed_admin")
    }
    report = db_session.get(ShiftReports, UUID(shift["shift_report_id"]))
    report.signed = True  # closed and signed shifts keep commenting and the same matrix
    db_session.commit()
    author = seeds[author_key]
    comment = _comment("shift", shift["shift_report_id"], _uid(author), author["role"])

    [notification] = _notifications(db_session)
    assert _recipients(db_session, notification) == sorted(
        _uid(seeds[k]) for k in expected_keys
    )
    assert notification.notification_type == "shift_report.comment_created"
    assert (
        notification.idempotency_key
        == f"shift_report.comment_created:{comment['shift_report_comment_id']}"
    )
    assert notification.title == "Новый комментарий к смене"
    assert author["name"] in notification.text and "Текст" not in notification.text
    assert notification.link == f"/shifts/{shift['shift_report_id']}"
    assert (notification.related_entity_type, notification.related_entity_id) == (
        "shift_report",
        shift["shift_report_id"],
    )
    assert notification.created_by == _uid(author)
    assert notification.mailing_id is None
    assert "notification" not in str(comment)  # comment response shape unchanged


def test_manager_comment_notifies_employee_and_leader(
    db_session, seed_user, seed_leader, shift
):
    manager = _make_user(db_session, "manager")
    _comment("shift", shift["shift_report_id"], manager, "manager")
    assert db_session.query(ShiftReportComments).count() == 1
    [notification] = _notifications(db_session)
    assert _recipients(db_session, notification) == sorted(
        [_uid(seed_user), _uid(seed_leader)]
    )


@pytest.mark.parametrize("employee_role", ["manager", "admin"])
def test_employee_with_non_user_role_is_excluded_as_author(
    db_session, seed_leader, shift, employee_role
):
    # Employee is found by shift_reports.user, whatever the global role.
    employee = _make_user(db_session, employee_role)
    db_session.get(ShiftReports, UUID(shift["shift_report_id"])).user = employee
    db_session.commit()
    _comment("shift", shift["shift_report_id"], employee, employee_role)
    [notification] = _notifications(db_session)
    assert _recipients(db_session, notification) == [_uid(seed_leader)]


def test_project_leader_employee_who_leads_spec_is_one_participant(
    db_session, seed_leader, seed_admin, seed_project, seed_shift_report
):
    # Employee with global role project-leader who also leads this specification.
    _set_leader(db_session, seed_project["project_id"], _uid(seed_leader))
    db_session.get(ShiftReports, UUID(seed_shift_report["shift_report_id"])).user = (
        _uid(seed_leader)
    )
    db_session.commit()
    shift_id = seed_shift_report["shift_report_id"]
    _comment("shift", shift_id, _uid(seed_leader), "project-leader")
    assert _notifications(db_session) == []
    _comment("shift", shift_id, _uid(seed_admin), "admin")
    [notification] = _notifications(db_session)
    assert _recipients(db_session, notification) == [_uid(seed_leader)]


def test_foreign_project_leader_cannot_comment_and_creates_nothing(db_session, shift):
    # Existing permission: only the leader of this specification may comment.
    other_leader = _make_user(db_session, "project-leader")
    with pytest.raises(CommentError):
        _comment("shift", shift["shift_report_id"], other_leader, "project-leader")
    assert db_session.query(ShiftReportComments).count() == 0
    assert _notifications(db_session) == []


def test_employee_and_leader_same_user_dedup_and_author_exclusion(
    db_session, seed_user, seed_admin, seed_shift_report
):
    # seed_project's project_leader is seed_user, who is also the shift employee.
    _comment("shift", seed_shift_report["shift_report_id"], _uid(seed_user), "user")
    assert _notifications(db_session) == []
    _comment("shift", seed_shift_report["shift_report_id"], _uid(seed_admin), "admin")
    [notification] = _notifications(db_session)
    assert _recipients(db_session, notification) == [_uid(seed_user)]


def test_missing_leader_has_no_fallback(
    db_session, seed_user, seed_admin, seed_project, seed_shift_report
):
    _set_leader(db_session, seed_project["project_id"], None)
    _comment("shift", seed_shift_report["shift_report_id"], _uid(seed_user), "user")
    assert _notifications(db_session) == []
    _comment("shift", seed_shift_report["shift_report_id"], _uid(seed_admin), "admin")
    [notification] = _notifications(db_session)
    assert _recipients(db_session, notification) == [_uid(seed_user)]


def test_recipient_without_discussion_access_is_skipped(
    db_session, seed_admin, seed_project, shift
):
    # Assigned employee whose role cannot open this shift (project-leader of another spec).
    outsider = _make_user(db_session, "project-leader")
    db_session.get(ShiftReports, UUID(shift["shift_report_id"])).user = outsider
    db_session.commit()
    _comment("shift", shift["shift_report_id"], _uid(seed_admin), "admin")
    [notification] = _notifications(db_session)
    assert outsider not in _recipients(db_session, notification)


def test_inactive_recipient_follows_existing_automatic_policy(
    db_session, seed_user, seed_leader, shift
):
    leader = db_session.get(Users, _uid(seed_leader))
    leader.is_active = False
    db_session.commit()
    _comment("shift", shift["shift_report_id"], _uid(seed_user), "user")
    # Like OK-45 events: personal record is kept; the push worker rechecks user eligibility.
    [notification] = _notifications(db_session)
    assert _recipients(db_session, notification) == [_uid(seed_leader)]


def test_unauthorized_comment_has_no_side_effects(db_session, shift):
    stranger = _make_user(db_session, "user")
    with pytest.raises(CommentError):
        _comment("shift", shift["shift_report_id"], stranger, "user")
    assert db_session.query(ShiftReportComments).count() == 0
    assert _notifications(db_session) == []


def test_failure_after_notification_rolls_back_comment(
    db_session, seed_user, shift, monkeypatch
):
    original = comment_notifications.CreateNotificationUseCase.execute

    def fail_after_insert(self, command):
        original(self, command)
        raise RuntimeError("after notification insert")

    monkeypatch.setattr(
        comment_notifications.CreateNotificationUseCase, "execute", fail_after_insert
    )
    with pytest.raises(RuntimeError):
        _comment("shift", shift["shift_report_id"], _uid(seed_user), "user")
    db_session.expire_all()
    assert db_session.query(ShiftReportComments).count() == 0
    assert _notifications(db_session) == []
    assert db_session.query(NotificationRecipients).count() == 0


def test_reprocessing_and_identical_text(db_session, seed_user, seed_leader, shift):
    first = _comment(
        "shift", shift["shift_report_id"], _uid(seed_user), "user", "Одинаковый"
    )
    _comment("shift", shift["shift_report_id"], _uid(seed_user), "user", "Одинаковый")
    report = db_session.get(ShiftReports, UUID(shift["shift_report_id"]))
    actor = CommentActor(_uid(seed_user), "user")
    notify_comment_created(
        db_session,
        "shift",
        report,
        UUID(first["shift_report_comment_id"]),
        actor,
        lambda _: True,
    )
    db_session.commit()
    notifications = _notifications(db_session)
    assert len(notifications) == 2
    assert all(_recipients(db_session, n) == [_uid(seed_leader)] for n in notifications)


def test_push_jobs_only_for_active_subscriptions(
    db_session, seed_user, seed_leader, shift
):
    leader = _uid(seed_leader)
    now = utc_epoch_milliseconds()
    auth = AuthSessions(
        session_id=uuid4(),
        user_id=leader,
        created_at=now,
        expires_at=now + 3600000,
        current_token_jti=uuid4(),
    )
    db_session.add(auth)
    db_session.flush()
    active, inactive = (
        PushSubscriptions(
            user_id=leader,
            browser_id=uuid4(),
            auth_session_id=auth.session_id,
            platform="web",
            token=f"ok159-{flag}",
            active=flag,
            revoked_at=None if flag else now,
        )
        for flag in (True, False)
    )
    db_session.add_all([active, inactive])
    db_session.commit()
    active_id = active.subscription_id
    _comment("shift", shift["shift_report_id"], _uid(seed_user), "user")
    db_session.expire_all()
    assert [d.subscription_id for d in db_session.query(PushDeliveries)] == [active_id]


def test_edit_and_delete_do_not_notify_and_history_is_personal(
    db_session, seed_user, seed_leader, seed_admin, shift
):
    from app.adapters.notifications.sqlalchemy_repository import (
        SQLAlchemyNotificationRepository,
    )

    comment = _comment("shift", shift["shift_report_id"], _uid(seed_user), "user")
    comment_id = UUID(comment["shift_report_comment_id"])
    service = ReportCommentService()
    service.edit("shift", comment_id, CommentActor(_uid(seed_user), "user"), "Изменено")
    service.delete("shift", comment_id, CommentActor(_uid(seed_admin), "admin"))
    assert len(_notifications(db_session)) == 1
    repository = SQLAlchemyNotificationRepository()
    assert [
        v.notification_type for v in repository.list_history(_uid(seed_leader), 0, 10)
    ] == ["shift_report.comment_created"]
    assert repository.list_history(_uid(seed_user), 0, 10) == []


def test_acceptance_notifies_only_project_leader(
    db_session, seed_admin, seed_leader, seed_project
):
    _set_leader(db_session, seed_project["project_id"], _uid(seed_leader))
    acceptance = Acceptances(
        id=uuid4(),
        date=20261201,
        project_id=UUID(seed_project["project_id"]),
        status="presented",
    )
    db_session.add(acceptance)
    db_session.commit()
    acceptance_id = acceptance.id
    comment = _comment("acceptance", acceptance_id, _uid(seed_admin), "admin")
    _comment(
        "acceptance", acceptance_id, _uid(seed_leader), "project-leader"
    )  # author is the leader

    [notification] = _notifications(db_session)
    assert db_session.query(AcceptanceComments).count() == 2
    assert _recipients(db_session, notification) == [_uid(seed_leader)]
    assert notification.notification_type == "acceptance.comment_created"
    assert (
        notification.idempotency_key
        == f"acceptance.comment_created:{comment['acceptance_comment_id']}"
    )
    assert notification.link == f"/acceptances/{acceptance_id}"
    assert (notification.related_entity_type, notification.related_entity_id) == (
        "acceptance",
        str(acceptance_id),
    )
    assert notification.mailing_id is None


def test_acceptance_leader_without_access_is_skipped(
    db_session, seed_admin, seed_project
):
    # seed_project's leader is seed_user with role "user" and no work in this acceptance.
    acceptance = Acceptances(
        id=uuid4(),
        date=20261201,
        project_id=UUID(seed_project["project_id"]),
        status="presented",
    )
    db_session.add(acceptance)
    db_session.commit()
    _comment("acceptance", acceptance.id, _uid(seed_admin), "admin")
    assert _notifications(db_session) == []
