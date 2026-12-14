import logging
import uuid
from abc import ABC, abstractmethod
from contextlib import contextmanager
from typing import Any
from uuid import UUID

from sqlalchemy import asc, desc, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.attributes import flag_modified

from app.database import db_globals

logger = logging.getLogger("ok_service")

EXACT_MATCH_FIELDS = {"status", "role", "category"}


def _parses_as_uuid(value: Any) -> bool:
    """A 36-char text UUID; a name search of the same shape stays a search."""
    if not (isinstance(value, str) and len(value) == 36 and "-" in value):
        return False
    try:
        UUID(value)
    except ValueError:
        return False
    return True


class BaseDBManager(ABC):
    def __init__(self, session=None):
        """
        session: optional SQLAlchemy session to reuse (primarily for tests).
        When provided we will not manage commit/close lifecycle.
        """
        self._external_session = session

    @property
    @abstractmethod
    def model(self):
        """Метод, который возвращает модель (таблицу) для работы."""

    @contextmanager
    def session_scope(self):
        """Контекстный менеджер для управления сессией с логированием."""
        if self._external_session is not None:
            yield self._external_session
            return

        session_factory = db_globals.Session
        if session_factory is None:
            raise RuntimeError("Database session is not initialized")
        session = session_factory()
        try:
            # logger.debug("Начало сессии", extra={"login": "database"})
            yield session
            if session.is_active:
                session.commit()
        except Exception as e:
            session.rollback()
            logger.error(f"Ошибка в сессии: {e}", extra={"login": "database"})
            raise
        finally:
            session.close()

    def add(self, **kwargs):
        try:
            with self.session_scope() as session:
                new_record = self.model(**kwargs)  # type: ignore
                session.add(new_record)
                try:
                    session.flush()
                except Exception:
                    session.rollback()
                    raise
                return new_record.to_dict()
        except Exception as e:
            logger.error(
                f"""Ошибка при добавлении записи: {e}""", extra={"login": "database"}
            )
            raise

    def get_by_id(self, record_id):
        """Получение записи по ID (по первичному ключу)."""
        try:
            logger.debug(
                f"Получение записи по ID: {record_id}", extra={"login": "database"}
            )
            with self.session_scope() as session:
                primary_key = inspect(self.model).primary_key  # type: ignore
                if not primary_key:
                    raise ValueError(
                        f"No primary key found for model {self.model.__name__}"  # type: ignore
                    )

                primary_key_name = primary_key[0].name
                record = (
                    session.query(self.model)
                    .filter(getattr(self.model, primary_key_name) == record_id)
                    .first()
                )

                if record:
                    logger.debug(
                        "Record found: model=%s id=%s",
                        self.model.__name__,  # type: ignore
                        record_id,
                        extra={"login": "database"},
                    )
                    return record.to_dict()
                logger.warning(
                    f"Запись с ID {record_id} не найдена", extra={"login": "database"}
                )
                return None
        except Exception as e:
            logger.error(
                f"Ошибка при получении записи по ID: {e}", extra={"login": "database"}
            )
            raise

    def get_all(self, offset=0, limit=None):
        """Получение всех записей с поддержкой пагинации."""
        try:
            logger.debug(
                f"Получение всех записей, offset={offset}, limit={limit}",
                extra={"login": "database"},
            )
            with self.session_scope() as session:
                records = session.query(self.model).offset(offset).limit(limit).all()
                result = [record.to_dict() for record in records]
                logger.debug(
                    "Records fetched: model=%s count=%d",
                    self.model.__name__,  # type: ignore
                    len(result),
                    extra={"login": "database"},
                )
                return result
        except Exception as e:
            logger.error(
                f"Ошибка при получении всех записей: {e}", extra={"login": "database"}
            )
            raise

    def get_record_by_id(self, record_id):
        """Получение записи по ID в виде объекта."""
        try:
            logger.debug(
                "Fetching record by ID: %s", record_id, extra={"login": "database"}
            )
            with self.session_scope() as session:
                primary_key = inspect(self.model).primary_key  # type: ignore
                if not primary_key:
                    raise ValueError(
                        f"No primary key found for model {self.model.__name__}"  # type: ignore
                    )

                primary_key_name = primary_key[0].name
                record = (
                    session.query(self.model)
                    .filter(getattr(self.model, primary_key_name) == record_id)
                    .first()
                )
                if record:
                    logger.debug(
                        "Record found: model=%s id=%s",
                        self.model.__name__,  # type: ignore
                        record_id,
                        extra={"login": "database"},
                    )
                    return record
                logger.warning(
                    "Record not found by ID: %s", record_id, extra={"login": "database"}
                )
                return None
        except Exception as e:
            logger.error(
                "Error fetching record by ID: %s", e, extra={"login": "database"}
            )
            raise

    def get_count(self):
        """Получение общего количества записей."""
        try:
            logger.debug("Counting records in table", extra={"login": "database"})
            with self.session_scope() as session:
                count = session.query(self.model).count()
                logger.debug(
                    "Total records count: %d", count, extra={"login": "database"}
                )
                return count
        except Exception as e:
            logger.error("Error counting records: %s", e, extra={"login": "database"})
            raise

    def update(self, record_id, nullable_fields=(), **kwargs):
        """Обновление записи по ID, игнорируя None в аргументах.

        Поля из nullable_fields записываются и со значением None (очистка).
        """
        try:
            # Убираем None из kwargs
            filtered_kwargs = {
                key: value
                for key, value in kwargs.items()
                if value is not None or key in nullable_fields
            }

            if not filtered_kwargs:
                logger.warning(
                    "No valid fields provided for update: %s",
                    kwargs,
                    extra={"login": "database"},
                )
                return None

            logger.debug(
                "Updating record: model=%s id=%s fields=%s",
                self.model.__name__,  # type: ignore
                record_id,
                sorted(filtered_kwargs),
                extra={"login": "database"},
            )
            with self.session_scope() as session:
                primary_key = inspect(self.model).primary_key[0].name  # type: ignore
                record = (
                    session.query(self.model)
                    .filter(getattr(self.model, primary_key) == record_id)
                    .first()
                )
                if record:
                    for key, value in filtered_kwargs.items():
                        setattr(record, key, value)
                        flag_modified(record, key)
                    logger.debug(
                        "Record updated: model=%s id=%s",
                        self.model.__name__,  # type: ignore
                        record_id,
                        extra={"login": "database"},
                    )
                    return record.to_dict()
                else:
                    logger.warning(
                        "Record not found for update: %s",
                        record_id,
                        extra={"login": "database"},
                    )
                    return None
        except Exception as e:
            logger.error(
                "Error updating record with ID %s: %s",
                record_id,
                e,
                extra={"login": "database"},
            )
            raise

    def delete(self, record_id):
        """Удаление записи по ID с обработкой зависимости."""
        try:
            logger.debug(
                "Deleting record with ID: %s", record_id, extra={"login": "database"}
            )
            with self.session_scope() as session:
                primary_key = inspect(self.model).primary_key  # type: ignore
                if not primary_key:
                    raise ValueError(
                        f"No primary key found for model {self.model.__name__}"  # type: ignore
                    )

                primary_key_name = primary_key[0].name
                record = (
                    session.query(self.model)
                    .filter(getattr(self.model, primary_key_name) == record_id)
                    .first()
                )
                if record:
                    session.delete(record)
                    logger.debug(
                        "Record deleted successfully", extra={"login": "database"}
                    )
                    return record
                else:
                    logger.warning(
                        "Record not found for deletion: %s",
                        record_id,
                        extra={"login": "database"},
                    )
                    return None
        except IntegrityError as e:
            logger.error(
                "Cannot delete record %s due to integrity constraint: %s",
                record_id,
                e,
                extra={"login": "database"},
            )
            raise

        except Exception as e:
            logger.error(
                "Error deleting record with ID %s: %s",
                record_id,
                e,
                extra={"login": "database"},
            )
            raise

    def filter_by(self, **kwargs):
        """Фильтрация записей по заданным критериям."""
        try:
            logger.debug(
                "Filtering records: model=%s fields=%s",
                self.model.__name__,  # type: ignore
                sorted(kwargs),
                extra={"login": "database"},
            )
            with self.session_scope() as session:
                records = session.query(self.model).filter_by(**kwargs).all()
                logger.debug(
                    "Records filtered: model=%s count=%d",
                    self.model.__name__,  # type: ignore
                    len(records),
                    extra={"login": "database"},
                )
                return records
        except Exception as e:
            logger.error(
                "Error filtering records by criteria %s: %s",
                kwargs,
                e,
                extra={"login": "database"},
            )
            raise

    def filter_by_dict(self, **kwargs):
        """Фильтрация записей с преобразованием объектов в словари."""
        try:
            logger.debug(
                "Filtering records for dictionaries: model=%s fields=%s",
                self.model.__name__,  # type: ignore
                sorted(kwargs),
                extra={"login": "database"},
            )
            with self.session_scope() as session:
                records = session.query(self.model).filter_by(**kwargs).all()
                result = [record.to_dict() for record in records]
                logger.debug(
                    "Dictionary records filtered: model=%s count=%d",
                    self.model.__name__,  # type: ignore
                    len(result),
                    extra={"login": "database"},
                )
                return result
        except Exception as e:
            logger.error(
                "Error filtering records by criteria %s: %s",
                kwargs,
                e,
                extra={"login": "database"},
            )
            raise

    def filter_one_by_dict(self, **kwargs):
        """Фильтрация с ожиданием одного результата; возвращает словарь или None."""
        try:
            logger.debug(
                "Filtering one record for dictionary: model=%s fields=%s",
                self.model.__name__,  # type: ignore
                sorted(kwargs),
                extra={"login": "database"},
            )
            with self.session_scope() as session:
                record = session.query(self.model).filter_by(**kwargs).first()
                if record:
                    logger.debug(
                        "Record found: model=%s",
                        self.model.__name__,  # type: ignore
                        extra={"login": "database"},
                    )
                    return record.to_dict()
                logger.warning(
                    "No record found for criteria: %s",
                    kwargs,
                    extra={"login": "database"},
                )
                return None
        except Exception as e:
            logger.error(
                "Error filtering one record by criteria %s: %s",
                kwargs,
                e,
                extra={"login": "database"},
            )
            raise

    def exists_by_id(self, record_id):
        """Проверяет существование записи по ID."""
        try:
            logger.debug(
                "Checking existence of record by ID: %s",
                record_id,
                extra={"login": "database"},
            )
            with self.session_scope() as session:
                primary_key = inspect(self.model).primary_key  # type: ignore
                if not primary_key:
                    raise ValueError(
                        f"No primary key found for model {self.model.__name__}"  # type: ignore
                    )

                primary_key_name = primary_key[0].name
                exists = (
                    session.query(self.model)
                    .filter(getattr(self.model, primary_key_name) == record_id)
                    .count()
                    > 0
                )
                logger.debug(
                    "Record existence: model=%s exists=%s",
                    self.model.__name__,  # type: ignore
                    exists,
                    extra={"login": "database"},
                )
                return exists
        except Exception as e:
            logger.error(
                "Error checking existence by ID %s: %s",
                record_id,
                e,
                extra={"login": "database"},
            )
            raise

    def exists(self, **kwargs):
        """Проверяет существование записи с указанными полями."""
        try:
            logger.debug(
                f"Проверка существования записи: {kwargs}", extra={"login": "database"}
            )
            with self.session_scope() as session:
                exists = session.query(self.model).filter_by(**kwargs).count() > 0
                logger.info(
                    f"Существование записи: {exists}", extra={"login": "database"}
                )
                return exists
        except Exception as e:
            logger.error(
                f"Ошибка при проверке существования записи: {e}",
                extra={"login": "database"},
            )
            raise

    def _filtered_query(self, session, conditions, filters):
        query = session.query(self.model).filter(*(conditions or ()))

        # Применяем фильтры
        for key, value in filters.items():
            if value is not None and hasattr(self.model, key):
                column = getattr(self.model, key)

                if isinstance(value, uuid.UUID) or _parses_as_uuid(value):
                    query = query.filter(column == value)
                    logger.debug(
                        f"Применяем точный UUID-фильтр: {key} = {value}",
                        extra={"login": "database"},
                    )

                elif isinstance(value, (list, tuple, set)):
                    query = query.filter(column.in_(value))
                    logger.debug(
                        f"Применяем IN-фильтр для {key}: {key} IN {value}",
                        extra={"login": "database"},
                    )

                # Поля, требующие точного сравнения
                elif key in EXACT_MATCH_FIELDS:
                    query = query.filter(column == value)
                    logger.debug(
                        f"Применяем точный фильтр для {key}: {key} = {value}",
                        extra={"login": "database"},
                    )

                elif isinstance(value, str):
                    value = value.strip()  # Убираем лишние пробелы

                    if "%" not in value:
                        # Добавляем wildcard, если строка достаточно длинная
                        value = f"%{value}%"

                    query = query.filter(column.ilike(value))
                    logger.debug(
                        f"Применяем ILIKE-фильтр: {key} LIKE {value}",
                        extra={"login": "database"},
                    )

                else:
                    query = query.filter(column == value)
                    logger.debug(
                        f"Применяем фильтр: {key} = {value}",
                        extra={"login": "database"},
                    )
        return query

    def count_filtered(
        self, conditions: tuple[Any, ...] | None = None, **filters: Any
    ) -> int:
        """Count rows matching the same filters as ``get_all_filtered``."""
        with self.session_scope() as session:
            return self._filtered_query(session, conditions, filters).count()

    def _sort_column(self, sort_by: str | None) -> Any:
        """SQL expression for ``sort_by``; override to sort by a related value."""
        return getattr(self.model, sort_by) if sort_by and hasattr(self.model, sort_by) else None

    def get_all_filtered(
        self,
        offset: int = 0,
        limit: int | None = None,
        sort_by: str | None = "created_at",
        sort_order: str = "desc",
        conditions: tuple[Any, ...] | None = None,
        **filters: Any,
    ):
        logger.debug(
            "get_all_filtered вызывается с фильтрацией, сортировкой и пагинацией.",
            extra={"login": "database"},
        )

        with self.session_scope() as session:
            query = self._filtered_query(session, conditions, filters)

            # Применяем сортировку
            sort_column = self._sort_column(sort_by)
            if sort_column is not None:
                order = desc if sort_order == "desc" else asc
                query = query.order_by(order(sort_column))
                logger.debug(
                    f"Применяем сортировку: {sort_by} {sort_order}",
                    extra={"login": "database"},
                )
            # Unique tie-breaker: equal sort values must not shuffle rows between pages.
            query = query.order_by(*inspect(self.model).primary_key)  # type: ignore

            # Применяем пагинацию
            if offset:
                query = query.offset(offset)
                logger.debug(
                    f"Применяем смещение: offset = {offset}",
                    extra={"login": "database"},
                )
            if limit:
                query = query.limit(limit)
                logger.debug(
                    f"Применяем лимит: limit = {limit}", extra={"login": "database"}
                )

            # Получаем записи
            records = query.all()
            logger.debug(
                f"Найдено записей: {len(records)}", extra={"login": "database"}
            )

            return [record.to_dict() for record in records]
