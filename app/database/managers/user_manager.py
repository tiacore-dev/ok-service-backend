import logging
from uuid import UUID, uuid4

from sqlalchemy import text

# Предполагается, что BaseDBManager в другом файле
from app.database.managers.abstract_manager import BaseDBManager
from app.database.models import Users

logger = logging.getLogger("ok_service")


class UserManager(BaseDBManager):
    @property
    def model(self):
        return Users

    def add_user(
        self,
        login,
        password,
        name,
        role,
        created_by,
        category=None,
        city=None,
        position=None,
        is_active=True,
    ):
        password = str(password)  # Принудительная конвертация
        logger.debug(f"Тип пароля при добавлении в бд: {type(password)}")

        with self.session_scope() as session:
            city_uuid = UUID(str(city)) if city else None
            position_uuid = UUID(str(position)) if position else None
            created_by_uuid = UUID(str(created_by))
            new_user = self.model(
                login=login,
                name=name,
                role=role,
                category=category if category is not None else 0,
                created_by=created_by_uuid,
                city_id=city_uuid,
                position_id=position_uuid,
                is_active=is_active,
                deleted=False,
            )
            new_user.set_password(str(password))  # Здесь хешируется
            try:
                session.add(new_user)
            except Exception as e:
                logger.error(
                    f"Ошибка добавления пользователя: {e}", extra={"login": "database"}
                )
                raise

            return str(new_user.user_id)

    def create_main_admin(self, password, category=None, position=None, is_active=True):
        """Добавление нового пользователя с хешированием пароля."""
        with self.session_scope() as session:
            user_id = uuid4()
            new_admin = self.model(
                user_id=user_id,
                login="admin",
                name="admin",
                role="admin",
                category=category if category is not None else 0,
                city_id=None,
                position_id=UUID(str(position)) if position else None,
                created_by=user_id,
                is_active=is_active,
                deleted=False,
            )
            # Установим пароль сразу после создания объекта
            new_admin.set_password(password)

            try:
                session.add(new_admin)
                # При выходе из контекстного менеджера произойдёт commit
                return user_id
            except Exception as e:
                logger.error(
                    f"Ошибка добавления пользователя: {e}", extra={"login": "database"}
                )
                raise

    def sync_main_admin(self, password):
        """Create the bootstrap admin, or re-hash its password if it differs from `password`."""
        with self.session_scope() as session:
            # Serializes concurrent startups (gunicorn workers) until commit.
            session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": "bootstrap:admin"},
            )
            admin = session.query(self.model).filter_by(login="admin").first()
            if admin is None:
                return UserManager(session).create_main_admin(password=password)
            if not admin.check_password(password):
                admin.set_password(password)
            return admin.user_id

    def check_password_db(self, username, password):
        """Проверяем пароль пользователя"""
        with self.session_scope() as session:
            try:
                user = session.query(self.model).filter_by(login=username).first()
                if user and user.check_password(password):
                    return True
                return False
            except Exception as e:
                logger.error(f"Database error in check_password: {e}")
                return False

    def authenticate(self, username, password):
        """Read and authenticate a user in one database transaction scope."""
        with self.session_scope() as session:
            user = session.query(self.model).filter_by(login=username).first()
            if user is None or not user.check_password(password):
                return None
            return user.to_dict()

    def update_user_password(self, user_id, new_password):
        """Обновляем пароль пользователя"""
        with self.session_scope() as session:
            user = session.query(self.model).filter_by(user_id=user_id).first()
            if user:
                user.set_password(new_password)  # Обновляем хэш пароля
                # Сессия будет закоммичена автоматически при
                # выходе из контекстного менеджера
            else:
                logger.warning(
                    f"Пользователь с ID {user_id} не найден",
                    extra={"login": "database"},
                )
                return False
