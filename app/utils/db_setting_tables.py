import os

from dotenv import load_dotenv

load_dotenv()


def set_admin():
    password = os.getenv("PASSWORD")
    if not password:
        # An empty PASSWORD would create or reset the admin with a guessable password.
        print("PASSWORD is not set, admin bootstrap skipped")
        return None
    from app.database.managers.user_manager import UserManager

    admin_id = UserManager().sync_main_admin(password)
    print("Admin bootstrap done")
    return admin_id


def set_roles():
    from app.database.managers.roles_managers import RolesManager

    db = RolesManager()

    ids = ["user", "admin", "manager", "project-leader"]
    names = ["Пользователь", "Администратор", "Менеджер", "Прораб"]

    for i in range(0, 4):
        if not db.exists(role_id=ids[i]):
            db.add(role_id=ids[i], name=names[i])


def set_api_key_permissions():
    from app.utils.api_key_permissions import set_api_key_permissions as bootstrap

    return bootstrap()


def set_object_status():
    from app.database.managers.objects_managers import ObjectStatusesManager

    db = ObjectStatusesManager()
    ids = ["waiting", "active", "completed"]
    names = ["В Ожидании", "Действующий", "Завершенный"]
    db.delete(record_id="in_progress")
    for i in range(0, 3):
        if not db.exists(object_status_id=ids[i]):
            db.add(object_status_id=ids[i], name=names[i])


def set_system_settings():
    from app.database.managers.system_settings_manager import SystemSettingsManager

    db = SystemSettingsManager()
    db.ensure_system_prompt()
    db.ensure_developer_system_prompt()
