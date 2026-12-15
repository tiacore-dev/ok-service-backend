from uuid import uuid4

from app.database.managers.user_manager import UserManager
from app.database.models import Users
from app.utils import db_setting_tables


def _admins(db_session):
    return db_session.query(Users).filter_by(login="admin").all()


def _without_admin(db_session):
    db_session.query(Users).filter_by(login="admin").delete()
    db_session.flush()


def test_sync_creates_admin_when_missing(db_session):
    _without_admin(db_session)

    admin_id = UserManager(db_session).sync_main_admin("first-secret")

    [admin] = _admins(db_session)
    assert admin.user_id == admin_id
    assert admin.role == "admin"
    assert admin.check_password("first-secret")


def test_sync_updates_password_and_keeps_identity_and_other_users(db_session):
    _without_admin(db_session)
    manager = UserManager(db_session)
    admin_id = manager.sync_main_admin("old-secret")
    other_id = uuid4()
    other = Users(
        user_id=other_id, login=f"u-{other_id}", name="u", role="user", created_by=other_id
    )
    other.set_password("old-secret")
    db_session.add(other)
    db_session.flush()
    other_hash = other.password_hash

    assert manager.sync_main_admin("new-secret") == admin_id

    [admin] = _admins(db_session)
    assert (admin.user_id, admin.role, admin.created_by) == (admin_id, "admin", admin_id)
    assert admin.check_password("new-secret")
    assert not admin.check_password("old-secret")
    assert db_session.get(Users, other_id).password_hash == other_hash


def test_repeated_sync_with_same_password_keeps_hash(db_session):
    _without_admin(db_session)
    manager = UserManager(db_session)
    admin_id = manager.sync_main_admin("same-secret")
    first_hash = _admins(db_session)[0].password_hash

    assert manager.sync_main_admin("same-secret") == admin_id

    [admin] = _admins(db_session)
    assert admin.password_hash == first_hash


def test_set_admin_skips_when_password_not_configured(monkeypatch):
    monkeypatch.setenv("PASSWORD", "")
    monkeypatch.setattr(
        UserManager, "sync_main_admin", lambda *_: (_ for _ in ()).throw(AssertionError)
    )

    assert db_setting_tables.set_admin() is None
