import logging
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import asc, desc
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import aliased, joinedload
from sqlalchemy.sql import func

from app.database.managers.abstract_manager import BaseDBManager
from app.database.managers.allowances_manager import AllowancesManager
from app.database.managers.project_material_matching import find_project_material_id, validate_shift_material_record
from app.database.models import (
    Leaves,
    Materials,
    Places,
    ProjectMaterials,
    ProjectPlaceRelations,
    Projects,
    ShiftReportDetails,
    ShiftReportMaterials,
    ShiftReports,
    ProjectWorks,
    Users,
    WorkMaterialRelations,
    WorkPrices,
    ShiftPlaceRelations,
)
from app.database.time_utils import utc_epoch_milliseconds
from app.domain.allowances import (
    LegacyModifierConflictError,
    detail_payroll,
)
from app.domain.shift_report_materials import ShiftReportMaterialValidationError
from app.domain.shift_report_materials.policies import normalize_material_quantity
from app.domain.shift_reports import (
    ShiftReportConflictError,
    ShiftReportForbiddenError,
    ShiftReportNotFoundError,
    ShiftReportValidationError,
    ShiftReportWorkPriceConflictError,
    ShiftReportWorkUnavailableError,
    calculate_distance_meters,
)
from app.domain.work_prices import (
    UNAVAILABLE_WORK_PRICE,
    PriceResolution,
    ResolvedWorkPrice,
    resolve_work_price,
)

logger = logging.getLogger("ok_service")


class ShiftManager(BaseDBManager):
    def _convert_to_uuid(self, value):
        """Приводит строку к UUID, если это ещё не UUID"""
        if isinstance(value, UUID):
            return value
        if isinstance(value, str):
            return UUID(value)
        return value

    def _has_shift_window_changes(self, data):
        """Проверяет, затрагивает ли изменение временное окно смены."""
        return any(
            key in data and data.get(key) is not None
            for key in ("user", "date", "date_start", "date_end")
        )

    def _check_leave_conflict(
        self,
        session,
        user_id,
        *,
        date=None,
        message="User has a leave during the requested date",
    ):
        """Проверяет пересечение с отпуском/отсутствием."""
        if user_id is None:
            return

        if date is None:
            return

        leave_conflict = (
            session.query(Leaves)
            .filter(
                Leaves.user_id == self._convert_to_uuid(user_id),
                Leaves.deleted.is_(False),
                Leaves.start_date <= date,
                Leaves.end_date >= date,
            )
            .first()
        )
        if leave_conflict:
            raise ShiftReportConflictError(message)

    @staticmethod
    def _resolve_price(session, work_id, category) -> ResolvedWorkPrice:
        """Active prices only. Conflicting amounts abort the caller's transaction."""
        resolved = resolve_work_price(
            price
            for (price,) in session.query(WorkPrices.price).filter(
                WorkPrices.work == work_id,
                WorkPrices.category == category,
                WorkPrices.deleted.is_(False),
            )
        )
        if resolved.status is PriceResolution.CONFLICT:
            raise ShiftReportWorkPriceConflictError(work_id, category)
        return resolved

    def count_summ(self, work_id, shift_report_id, quantity, session=None):
        """Начисление по строке работ с учётом надбавок смены (OK-161)."""
        try:
            if session is None:
                with self.session_scope() as session:
                    return self._count_summ_internal(
                        work_id, shift_report_id, quantity, session
                    )
            else:
                return self._count_summ_internal(
                    work_id, shift_report_id, quantity, session
                )
        except Exception as e:
            logger.error(f"Ошибка при подсчете суммы: {e}", extra={"login": "database"})
            raise

    def _count_summ_internal(self, work_id, shift_report_id, quantity, session):
        """Внутренний метод для подсчёта суммы, без открытия новой сессии"""

        shift_report_id = self._convert_to_uuid(shift_report_id)
        work_id = self._convert_to_uuid(work_id)

        shift_report = (
            session.query(ShiftReports)
            .filter(ShiftReports.shift_report_id == shift_report_id)
            .first()
        )

        if not shift_report:
            logger.warning(f"ShiftReport {shift_report_id} не найден")
            return Decimal(0)

        user = session.query(Users).filter(Users.user_id == shift_report.user).first()
        if not user:
            logger.warning(f"User {shift_report.user} не найден")
            return Decimal(0)

        resolved = self._resolve_price(session, work_id, user.category)

        if resolved.status is PriceResolution.MISSING:
            logger.warning(f"WorkPrices для work_id {work_id} не найден")
            return Decimal(0)

        if resolved.status is PriceResolution.UNAVAILABLE:
            # -1 marks the work as unavailable; it is never a payment amount.
            # New details with such a work are rejected before this point.
            logger.warning(
                f"WorkPrices для work_id {work_id}: работа недоступна для категории"
            )
            return Decimal(0)

        return detail_payroll(
            resolved.price,
            quantity,
            AllowancesManager.shift_percentages(shift_report),
        )


def ensure_leads_projects(session, project_ids, leader_id, message):
    """Raise unless ``leader_id`` leads every project; call under the shift lock.

    FOR SHARE on the project rows (in id order): a concurrent change of the
    specification leader waits for this transaction, so the check cannot go stale.
    """
    leaders = dict(
        session.query(Projects.project_id, Projects.project_leader)
        .filter(Projects.project_id.in_(project_ids))
        .order_by(Projects.project_id)
        .with_for_update(read=True)
        .all()
    )
    if any(leaders.get(project_id) != leader_id for project_id in project_ids):
        raise ShiftReportForbiddenError(message)


class ShiftReportsManager(ShiftManager):
    @property
    def model(self):
        return ShiftReports

    def get_project_ids_by_leader(self, user_id):
        """Возвращает список project_id, где пользователь указан руководителем."""
        with self.session_scope() as session:
            records = (
                session.query(Projects.project_id)
                .filter(Projects.project_leader == self._convert_to_uuid(user_id))
                .all()
            )
            return [str(project_id) for (project_id,) in records]

    def get_total_sum_by_shift_report(
        self, shift_report_id, *, include_unsigned: bool = False
    ):
        """Возвращает сумму всех `summ` из shift_report_details для shift_report_id"""
        with self.session_scope() as session:
            filters = [
                ShiftReports.shift_report_id == shift_report_id,
                ShiftReports.deleted.is_(False),
            ]
            if not include_unsigned:
                filters.append(ShiftReports.signed.is_(True))
            result = (
                session.query(func.sum(ShiftReportDetails.summ))
                .join(
                    ShiftReports,
                    ShiftReports.shift_report_id == ShiftReportDetails.shift_report,
                )
                .filter(*filters)
                .scalar()
            )

            return result or 0  # Если записей нет, возвращаем 0

    def get_total_sum_by_estimate_for_shift_report(
        self, shift_report_id, *, include_unsigned: bool = False
    ):
        """Возвращает стоимость факта смены по сметным ценам."""
        with self.session_scope() as session:
            filters = [
                ShiftReports.shift_report_id == shift_report_id,
                ShiftReports.deleted.is_(False),
            ]
            if not include_unsigned:
                filters.append(ShiftReports.signed.is_(True))
            result = (
                session.query(
                    func.sum(ShiftReportDetails.quantity * ProjectWorks.price)
                )
                .join(
                    ShiftReports,
                    ShiftReports.shift_report_id == ShiftReportDetails.shift_report,
                )
                .outerjoin(
                    ProjectWorks,
                    ProjectWorks.project_work_id == ShiftReportDetails.project_work,
                )
                .filter(*filters)
                .scalar()
            )
            return result or 0

    @staticmethod
    def _fill_missing_distances(session, data, record=None):
        """Calculate absent shift distances from the linked object's coordinates."""
        project_id = data.get("project") or (record.project if record else None)
        if project_id is None:
            return

        project = (
            session.query(Projects)
            .filter(Projects.project_id == project_id)
            .first()
        )
        object_record = project.objects if project is not None else None
        if (
            object_record is None
            or object_record.lng is None
            or object_record.ltd is None
        ):
            return

        for suffix in ("start", "end"):
            distance_key = f"distance_{suffix}"
            if data.get(distance_key) is not None:
                continue

            lng_key = f"lng_{suffix}"
            ltd_key = f"ltd_{suffix}"
            lng = data.get(lng_key)
            ltd = data.get(ltd_key)
            previous_lng = getattr(record, lng_key, None) if record else None
            previous_ltd = getattr(record, ltd_key, None) if record else None
            previous_distance = (
                getattr(record, distance_key, None) if record else None
            )
            coordinates_changed = record is None or (
                (lng is not None and lng != previous_lng)
                or (ltd is not None and ltd != previous_ltd)
            )

            if previous_distance is not None and not coordinates_changed:
                continue
            if lng is None:
                lng = previous_lng
            if ltd is None:
                ltd = previous_ltd
            if lng is None or ltd is None:
                continue

            data[distance_key] = calculate_distance_meters(
                float(lng),
                float(ltd),
                float(object_record.lng),
                float(object_record.ltd),
            )

    def _lock_available_places(self, session, project_id, place_ids):
        """Return unique places linked to the project and not deleted.

        FOR SHARE keeps the place and its project link from being soft-deleted
        or unlinked until this transaction ends.
        """
        place_ids = list(dict.fromkeys(self._convert_to_uuid(item) for item in place_ids))
        if not place_ids:
            return []
        available = {
            row.place_id
            for row in session.query(Places.place_id)
            .join(
                ProjectPlaceRelations,
                ProjectPlaceRelations.place_id == Places.place_id,
            )
            .filter(
                ProjectPlaceRelations.project_id == project_id,
                Places.place_id.in_(place_ids),
                Places.deleted.is_(False),
            )
            # Same place_id order as the unlink lock: no deadlock between them.
            .order_by(Places.place_id)
            .with_for_update(read=True)
        }
        unavailable = [str(item) for item in place_ids if item not in available]
        if unavailable:
            raise ShiftReportConflictError(
                "Places are not available for the shift project: "
                + ", ".join(unavailable)
            )
        return place_ids

    def add_shift_report_with_details(self, data, created_by):
        """Добавляет shift_report и shift_report_details в одной транзакции"""

        shift_report_data = {
            "shift_report_id": uuid4(),
            "user": self._convert_to_uuid(data["user"]),
            "date": data["date"],
            "date_start": data.get("date_start"),
            "date_end": data.get("date_end"),
            "project": self._convert_to_uuid(data["project"]),
            "lng_start": data.get("lng_start"),
            "ltd_start": data.get("ltd_start"),
            "lng_end": data.get("lng_end"),
            "ltd_end": data.get("ltd_end"),
            "distance_start": data.get("distance_start"),
            "distance_end": data.get("distance_end"),
            "signed": data.get("signed", False),  # По умолчанию False
            "created_by": self._convert_to_uuid(created_by),
            "extreme_conditions": data.get("extreme_conditions", False),
            "night_shift": data.get("night_shift", False),
            "short_shift": data.get("short_shift", False),
            "comment": data.get("comment"),
        }

        shift_report_details_data = data.get(
            "details", []
        )  # Детали могут отсутствовать

        with self.session_scope() as session:
            try:
                project = (
                    session.query(Projects)
                    .filter(Projects.project_id == shift_report_data["project"])
                    .with_for_update()
                    .first()
                )
                project_status = (
                    project.status.value
                    if project is not None and hasattr(project.status, "value")
                    else project.status if project is not None else None
                )
                if project_status != "in_progress":
                    raise ShiftReportConflictError(
                        "Shift report can be created only for a project in progress"
                    )
                # Soft delete keeps the status; checked under the row lock above.
                if project.deleted:
                    raise ShiftReportConflictError(
                        "Shift report cannot be created for a deleted project"
                    )
                # FOR SHARE: a concurrent soft delete waits for this commit, or
                # commits first and is seen here.
                employee_deleted = (
                    session.query(Users.deleted)
                    .filter(Users.user_id == shift_report_data["user"])
                    .with_for_update(read=True)
                    .scalar()
                )
                if employee_deleted is not False:
                    raise ShiftReportConflictError(
                        f"Employee is deleted: {shift_report_data['user']}"
                    )
                self._check_leave_conflict(
                    session,
                    shift_report_data["user"],
                    date=shift_report_data["date"],
                )
                place_ids = self._lock_available_places(
                    session, shift_report_data["project"], data.get("places") or []
                )

                self._fill_missing_distances(session, shift_report_data)

                # 1. Создаем `shift_report`
                new_report = ShiftReports(**shift_report_data)
                session.add(new_report)
                session.flush()  # Генерирует shift_report_id без коммита
                # Lines are base pay only; percentage amounts are repriced after them.
                # OK-162: per employee and shift day, under the employee lock above.
                AllowancesManager.apply_to_shift(
                    session,
                    new_report,
                    data.get("allowances") or (),
                    shift_report_data["created_by"],
                    automatic=AllowancesManager.automatic_allowance_ids(
                        session, new_report
                    )
                    - set(data.get("excluded_allowances") or ()),
                )

                # 2. Создаем `shift_report_details`, если есть
                if shift_report_details_data:
                    details = []
                    for detail in shift_report_details_data:
                        new_detail = ShiftReportDetails(
                            shift_report=new_report.shift_report_id,
                            work=self._convert_to_uuid(detail["work"]),
                            quantity=detail["quantity"],
                            summ=self.count_summ(
                                self._convert_to_uuid(detail["work"]),
                                new_report.shift_report_id,
                                detail["quantity"],
                                session,
                            ),
                            created_by=self._convert_to_uuid(created_by),
                            project_work=self._convert_to_uuid(detail["project_work"]),
                        )
                        details.append(new_detail)

                    # Массовая вставка `shift_report_details`
                    session.add_all(details)
                    session.flush()

                    details_manager = ShiftReportsDetailsManager()
                    for detail in details:
                        details_manager._sync_shift_report_materials(
                            session, detail, created_by
                        )
                    AllowancesManager.reprice_percentages(
                        session, shift_report_data["shift_report_id"]
                    )

                session.add_all(
                    ShiftPlaceRelations(
                        shift_report_id=new_report.shift_report_id, place_id=place_id
                    )
                    for place_id in place_ids
                )

                from app.adapters.shift_reports.lifecycle_notifications import notify_shift_event
                notify_shift_event(session, new_report, "created", shift_report_data["created_by"], new_report.shift_report_id)

                # Commit belongs to session_scope; external sessions may batch reports.

                return new_report.to_dict()  # Возвращаем ID созданного отчета

            except SQLAlchemyError as e:
                session.rollback()
                raise e  # Выбрасываем исключение выше, чтобы обработать в API
            except ShiftReportConflictError:
                session.rollback()
                raise
            except ValueError:
                session.rollback()
                raise

    def update_shift_report(self, record_id, **data):
        try:
            with self.session_scope() as session:
                leave_check_date = data.pop("leave_check_date", None)
                allowance_ids = data.pop("allowances", None)
                allowance_leader = data.pop("allowance_project_leader", None)
                operation = data.pop("lifecycle_operation", None)
                actor_role = data.pop("lifecycle_actor_role", None)
                record = (
                    session.query(ShiftReports)
                    .filter(ShiftReports.shift_report_id == record_id)
                    .with_for_update()
                    .first()
                )
                if not record:
                    return None
                if allowance_ids is not None and allowance_leader is not None:
                    ensure_leads_projects(
                        session,
                        {record.project, data.get("project") or record.project},
                        allowance_leader,
                        "Project leader can change allowances only on own specifications",
                    )
                if operation:
                    if record.leave_id is not None:
                        raise ShiftReportConflictError("Shift report linked to leave cannot be changed")
                    if record.deleted:
                        raise ShiftReportConflictError("Deleted shift report cannot be changed")
                    if actor_role == "user" and record.user != data.get("updated_by"):
                        raise ShiftReportForbiddenError("User cannot edit not his shift report")
                    if actor_role == "user" and record.signed:
                        raise ShiftReportForbiddenError("User cannot edit signed shift report")
                    if operation == "start":
                        if record.date_start is not None:
                            raise ShiftReportConflictError("Shift report has already been started")
                        if record.date_end is not None:
                            raise ShiftReportConflictError("Shift report has an end time but has not been started")
                    elif operation == "finish":
                        if record.date_start is None:
                            raise ShiftReportConflictError("Shift report has not been started")
                        if record.date_end is not None:
                            raise ShiftReportConflictError("Shift report has already been finished")
                        if data["date_end"] < record.date_start:
                            raise ShiftReportConflictError("Shift report start time is in the future")
                    else:
                        raise ValueError("Unknown shift lifecycle operation")
                    leave_check_date = record.date

                self._fill_missing_distances(session, data, record)

                if not record.deleted:
                    user = data.get("user") or record.user
                    if leave_check_date is not None:
                        self._check_leave_conflict(
                            session,
                            user,
                            date=leave_check_date,
                            message="Shift date intersects with existing leave",
                        )
                    else:
                        self._check_leave_conflict(
                            session,
                            user,
                            date=data.get("date") or record.date,
                            message="Shift date intersects with existing leave",
                        )

                signed_value = data.get("signed")
                if signed_value is False:
                    data["signed_at"] = None
                    data["signed_by"] = None
                data["updated_at"] = utc_epoch_milliseconds()

                previous_project = record.project
                previous_flags = (record.night_shift, record.extreme_conditions)

                for field, value in data.items():
                    if value is not None:
                        setattr(record, field, value)
                    elif field in {"signed_at", "signed_by"}:
                        setattr(record, field, None)
                if record.project != previous_project:
                    session.flush()
                    materials = session.query(ShiftReportMaterials).filter(
                        ShiftReportMaterials.shift_report == record.shift_report_id
                    ).all()
                    for material in materials:
                        try:
                            validate_shift_material_record(session, material)
                        except ShiftReportMaterialValidationError as error:
                            raise ShiftReportConflictError(str(error)) from error
                if operation:
                    from app.adapters.shift_reports.lifecycle_notifications import notify_shift_event
                    notify_shift_event(session, record, "opened" if operation == "start" else "closed", data.get("updated_by"), uuid4())
                session.flush()
                moved = record.project != previous_project
                # A move revalidates kept allowances against the destination specification.
                if allowance_ids is not None or moved:
                    AllowancesManager.replace_on_shift(
                        session, record, allowance_ids, data["updated_by"], moved=moved
                    )
                if (
                    record.night_shift or record.extreme_conditions
                ) and AllowancesManager.has_allowances(session, record.shift_report_id):
                    raise LegacyModifierConflictError()
                # Repriced in this transaction, so a rejected edit leaves pay untouched.
                # Catalog allowances never enter the lines: only legacy flags reprice them.
                if previous_flags != (record.night_shift, record.extreme_conditions):
                    ShiftReportsDetailsManager()._recalculate_details(
                        session,
                        record.shift_report_id,
                        AllowancesManager.shift_percentages(record),
                        record.user,
                    )
                    # Snapshots added above were priced from the pre-flag-change base.
                    AllowancesManager.reprice_percentages(session, record.shift_report_id)
                return record.to_dict()
        except ShiftReportConflictError:
            raise

    def sign_shift_report(self, record_id, signed_by):
        with self.session_scope() as session:
            record = (
                session.query(ShiftReports)
                .filter(ShiftReports.shift_report_id == record_id)
                .with_for_update()
                .first()
            )
            if not record:
                return None
            if record.leave_id is not None:
                raise ShiftReportConflictError("Shift report linked to leave cannot be changed")

            is_new_approval = not record.signed or record.signed_at is None
            record.signed = True
            record.signed_at = utc_epoch_milliseconds()
            record.signed_by = signed_by
            record.updated_at = utc_epoch_milliseconds()
            record.updated_by = signed_by
            if is_new_approval:
                from app.adapters.shift_reports.lifecycle_notifications import notify_shift_event
                notify_shift_event(session, record, "approved", signed_by, uuid4())
            session.flush()
            return record.to_dict()

    def get_project_leader(self, project):
        """Получение руководителя проекта по project"""
        try:
            logger.debug(
                f"Получение project_leader для project: {project}",
                extra={"login": "database"},
            )

            with self.session_scope() as session:
                shift_report = (
                    session.query(self.model)
                    .options(joinedload(self.model.projects))
                    .filter(self.model.project == project)
                    .first()
                )

                if not shift_report:
                    logger.warning(
                        f"ShiftReport с project {project} не найден",
                        extra={"login": "database"},
                    )
                    return None

                project_leader = shift_report.projects.project_leader
                if not project_leader:
                    logger.warning(
                        f"У проекта {project} нет руководителя",
                        extra={"login": "database"},
                    )
                    return None

                logger.info(
                    f"Найден project_leader {project_leader} для project {project}",
                    extra={"login": "database"},
                )
                return str(project_leader)

        except Exception as e:
            logger.error(
                f"Ошибка при получении project_leader: {e}", extra={"login": "database"}
            )
            raise

    def get_shift_reports_filtered(
        self, offset=0, limit=None, sort_by="created_at", sort_order="desc", **filters
    ):
        """Фильтрация отчетов по сменам
        Цс поддержкой диапазона дат и сортировки по user/project.name."""
        logger.debug(
            "get_shift_reports_filtered вызывается с фильтрацией, "
            "сортировкой и пагинацией.",
            extra={"login": "database"},
        )

        with self.session_scope() as session:
            query = session.query(self.model)
            place_ids = filters.pop("place_id", None)
            if place_ids:
                query = query.join(
                    ShiftPlaceRelations,
                    ShiftPlaceRelations.shift_report_id == self.model.shift_report_id,
                ).filter(ShiftPlaceRelations.place_id.in_(place_ids)).distinct()

            # Aliases для join
            user_alias = aliased(Users)
            project_alias = aliased(Projects)

            # Фильтрация по дате
            if (
                filters.get("date_from")
                and filters.get("date_to")
                and hasattr(self.model, "date")
            ):
                column = getattr(self.model, "date")
                query = query.filter(
                    column.between(filters["date_from"], filters["date_to"])
                )
                logger.debug(
                    f"Фильтруем по дате: {filters['date_from']} - {filters['date_to']}",
                    extra={"login": "database"},
                )
            elif filters.get("date_from") and hasattr(self.model, "date"):
                query = query.filter(
                    getattr(self.model, "date") >= filters["date_from"]
                )
            elif filters.get("date_to") and hasattr(self.model, "date"):
                query = query.filter(getattr(self.model, "date") <= filters["date_to"])

            if (
                filters.get("date_start_from")
                and filters.get("date_start_to")
                and hasattr(self.model, "date_start")
            ):
                column = getattr(self.model, "date_start")
                query = query.filter(
                    column.between(filters["date_start_from"], filters["date_start_to"])
                )
            elif filters.get("date_start_from") and hasattr(self.model, "date_start"):
                query = query.filter(
                    getattr(self.model, "date_start") >= filters["date_start_from"]
                )
            elif filters.get("date_start_to") and hasattr(self.model, "date_start"):
                query = query.filter(
                    getattr(self.model, "date_start") <= filters["date_start_to"]
                )

            if (
                filters.get("date_end_from")
                and filters.get("date_end_to")
                and hasattr(self.model, "date_end")
            ):
                column = getattr(self.model, "date_end")
                query = query.filter(
                    column.between(filters["date_end_from"], filters["date_end_to"])
                )
            elif filters.get("date_end_from") and hasattr(self.model, "date_end"):
                query = query.filter(
                    getattr(self.model, "date_end") >= filters["date_end_from"]
                )
            elif filters.get("date_end_to") and hasattr(self.model, "date_end"):
                query = query.filter(
                    getattr(self.model, "date_end") <= filters["date_end_to"]
                )

            # Остальные фильтры
            for key, value in filters.items():
                if key in [
                    "date_from",
                    "date_to",
                    "date_start_from",
                    "date_start_to",
                    "date_end_from",
                    "date_end_to",
                    "place_id",
                ]:
                    continue
                if value is not None and hasattr(self.model, key):
                    column = getattr(self.model, key)
                    query = query.filter(
                        column.in_(value)
                        if isinstance(value, (list, tuple, set))
                        else column == value
                    )

            order = desc if sort_order == "desc" else asc
            if sort_by:
                if sort_by == "user":
                    query = query.join(user_alias, self.model.users)
                    query = query.order_by(order(user_alias.name))
                elif sort_by == "project":
                    query = query.join(project_alias, self.model.projects)
                    query = query.order_by(order(project_alias.name))
                elif hasattr(self.model, sort_by):
                    query = query.order_by(order(getattr(self.model, sort_by)))

            # Получение общего количества
            total_count = session.query(query.subquery()).count()
            logger.debug(
                f"Общее количество записей: {total_count}", extra={"login": "database"}
            )

            # Пагинация
            if offset:
                query = query.offset(offset)
            if limit:
                query = query.limit(limit)

            records = query.all()
            logger.debug(
                f"Найдено записей (после пагинации): {len(records)}",
                extra={"login": "database"},
            )
            return total_count, [record.to_dict() for record in records]


class ShiftReportsDetailsManager(ShiftManager):
    @property
    def model(self):
        return ShiftReportDetails

    def get_all_filtered(
        self, offset=0, limit=None, sort_by="created_at", sort_order="desc", **filters
    ):
        """Фильтрация деталей отчетов с поддержкой диапазона дат смен."""
        with self.session_scope() as session:
            query = session.query(self.model)
            joined_shift_reports = False

            # Фильтрация по дате смены (ShiftReports.date)
            if (
                filters.get("date_from") is not None
                or filters.get("date_to") is not None
            ):
                query = query.join(
                    ShiftReports,
                    ShiftReports.shift_report_id == self.model.shift_report,
                )
                joined_shift_reports = True
                if (
                    filters.get("date_from") is not None
                    and filters.get("date_to") is not None
                ):
                    query = query.filter(
                        ShiftReports.date.between(
                            filters["date_from"], filters["date_to"]
                        )
                    )
                elif filters.get("date_from") is not None:
                    query = query.filter(ShiftReports.date >= filters["date_from"])
                elif filters.get("date_to") is not None:
                    query = query.filter(ShiftReports.date <= filters["date_to"])

            # Диапазоны по количеству и сумме
            if filters.get("min_quantity") is not None:
                query = query.filter(self.model.quantity >= filters["min_quantity"])
            if filters.get("max_quantity") is not None:
                query = query.filter(self.model.quantity <= filters["max_quantity"])
            if filters.get("min_summ") is not None:
                query = query.filter(self.model.summ >= filters["min_summ"])
            if filters.get("max_summ") is not None:
                query = query.filter(self.model.summ <= filters["max_summ"])

            def _coerce_uuid(value):
                if isinstance(value, str):
                    try:
                        return UUID(value)
                    except ValueError:
                        return value
                return value

            def _coerce_value(value):
                if isinstance(value, (list, tuple, set)):
                    return type(value)(_coerce_uuid(v) for v in value)
                return _coerce_uuid(value)

            # Остальные фильтры (точные совпадения)
            for key in [
                "shift_report",
                "work",
                "project_work",
                "created_by",
                "created_at",
            ]:
                value = filters.get(key)
                if value is None:
                    continue
                if not hasattr(self.model, key):
                    continue
                column = getattr(self.model, key)
                value = _coerce_value(value)
                if isinstance(value, (list, tuple, set)):
                    query = query.filter(column.in_(value))
                else:
                    query = query.filter(column == value)

            # Сортировка
            order = desc if sort_order == "desc" else asc
            if sort_by == "date":
                if not joined_shift_reports:
                    query = query.join(
                        ShiftReports,
                        ShiftReports.shift_report_id == self.model.shift_report,
                    )
                    joined_shift_reports = True
                query = query.order_by(order(ShiftReports.date))
            elif sort_by and hasattr(self.model, sort_by):
                query = query.order_by(order(getattr(self.model, sort_by)))

            # Пагинация
            if offset:
                query = query.offset(offset)
            if limit:
                query = query.limit(limit)

            records = query.all()
            return [record.to_dict() for record in records]

    @staticmethod
    def _sync_shift_report_materials(session, detail, created_by):
        session.query(ShiftReportMaterials).filter(
            ShiftReportMaterials.shift_report_detail == detail.shift_report_detail_id
        ).delete(synchronize_session=False)

        relations = (
            session.query(WorkMaterialRelations)
            .options(joinedload(WorkMaterialRelations.materials))
            .filter(WorkMaterialRelations.work == detail.work)
            .all()
        )
        if not relations:
            return

        for relation in relations:
            project_material_id = find_project_material_id(
                session, detail.shift_report, relation.material,
                detail.shift_report_detail_id,
            )
            if project_material_id is None:
                raise ShiftReportConflictError(
                    "Cannot create material usage: no matching project_material for the detail"
                )
            quantity = Decimal(detail.quantity) * Decimal(relation.quantity)
            material = relation.materials
            if material and material.measurement_unit:
                unit = str(material.measurement_unit_ref.name).strip().lower()
                if unit == "шт.":
                    quantity = Decimal(int(quantity))

            session.add(
                ShiftReportMaterials(
                    shift_report_material_id=uuid4(),
                    shift_report=detail.shift_report,
                    project_material=project_material_id,
                    quantity=quantity,
                    shift_report_detail=detail.shift_report_detail_id,
                    created_by=created_by,
                )
            )

    @staticmethod
    def _lock_shift(session, shift_report_id):
        """Shift lock before any line write: percentage allowances read the whole base.

        Taken first, so concurrent line writes and shift edits queue on it
        instead of deadlocking on the FK key-share of inserted lines.
        """
        return (
            session.query(ShiftReports)
            .filter(ShiftReports.shift_report_id == shift_report_id)
            .with_for_update()
            .first()
        )

    def add_shift_report_deatails(self, created_by, **data):
        try:
            with self.session_scope() as session:
                self._lock_shift(session, self._convert_to_uuid(data["shift_report"]))
                summ = self.count_summ(
                    self._convert_to_uuid(data["work"]),
                    self._convert_to_uuid(data["shift_report"]),
                    data["quantity"],
                    session,
                )
                new_record = ShiftReportDetails(
                    shift_report=self._convert_to_uuid(data["shift_report"]),
                    work=self._convert_to_uuid(data["work"]),
                    quantity=data["quantity"],
                    summ=summ,
                    created_by=self._convert_to_uuid(created_by),
                    project_work=self._convert_to_uuid(data["project_work"]),
                )
                session.add(new_record)
                try:
                    session.flush()
                except Exception:
                    session.rollback()
                    raise
                self._sync_shift_report_materials(
                    session, new_record, created_by or new_record.created_by
                )
                AllowancesManager.reprice_percentages(
                    session, self._convert_to_uuid(data["shift_report"])
                )
                return new_record.to_dict()
        except Exception as e:
            logger.error(
                f"""Ошибка при добавлении записи: {e}""", extra={"login": "database"}
            )
            raise

    def import_details(
        self, session, shift_report_id, items, created_by, *, allow_signed, project_leader=None
    ):
        """OK-178: add work lines with hand-entered consumption in the caller's transaction.

        Only the submitted materials are written; norms are not applied. Returns
        ``[(detail_id, [material_id, ...]), ...]`` in the order of ``items``.
        """
        shift = self._lock_shift(session, shift_report_id)
        if shift is None:
            raise ShiftReportNotFoundError("Shift report not found")
        if shift.leave_id is not None:
            raise ShiftReportConflictError("Shift report linked to leave cannot be changed")
        if shift.deleted:
            raise ShiftReportConflictError("Deleted shift report cannot be changed")
        if shift.signed and not allow_signed:
            raise ShiftReportForbiddenError("User cannot edit signed shift report")
        if project_leader is not None:
            ensure_leads_projects(
                session,
                {shift.project},
                project_leader,
                "Project leader can import only into shifts of own specifications",
            )

        # FOR SHARE, as material links do: a concurrent delete of the work waits.
        works = {
            work.project_work_id: work
            for work in session.query(ProjectWorks)
            .filter(ProjectWorks.project_work_id.in_({i.project_work for i in items}))
            .with_for_update(read=True)
        }
        materials = {
            material.project_material_id: material
            for material in session.query(ProjectMaterials)
            .options(
                joinedload(ProjectMaterials.materials).joinedload(
                    Materials.measurement_unit_ref
                )
            )
            .filter(
                ProjectMaterials.project_material_id.in_(
                    {m.project_material for i in items for m in i.materials}
                )
            )
            .with_for_update(of=ProjectMaterials, read=True, key_share=True)
        }
        for index, item in enumerate(items):
            work = works.get(item.project_work)
            if work is None:
                raise ShiftReportValidationError(f"items[{index}]: project work not found")
            if work.project != shift.project:
                raise ShiftReportValidationError(
                    f"items[{index}]: project work belongs to another specification"
                )
            for material_item in item.materials:
                material = materials.get(material_item.project_material)
                if material is None:
                    raise ShiftReportValidationError(
                        f"items[{index}]: project material {material_item.project_material} not found"
                    )
                if material.project != shift.project:
                    raise ShiftReportValidationError(
                        f"items[{index}]: project material {material.project_material_id} "
                        "belongs to another specification"
                    )
                if material.project_work != work.project_work_id:
                    raise ShiftReportValidationError(
                        f"items[{index}]: project material {material.project_material_id} "
                        "is not linked to the project work"
                    )

        category = session.query(Users.category).filter(Users.user_id == shift.user).scalar()
        unavailable = {
            work_id
            for (work_id,) in session.query(WorkPrices.work).filter(
                WorkPrices.work.in_({work.work for work in works.values()}),
                WorkPrices.category == category,
                WorkPrices.deleted.is_(False),
                WorkPrices.price == UNAVAILABLE_WORK_PRICE,
            )
        }
        if unavailable:
            raise ShiftReportWorkUnavailableError(unavailable)

        result = []
        for index, item in enumerate(items):
            work = works[item.project_work]
            detail = ShiftReportDetails(
                shift_report_detail_id=uuid4(),
                shift_report=shift_report_id,
                project_work=work.project_work_id,
                work=work.work,
                quantity=item.quantity,
                # shortcut: prices one line at a time (3 queries), fine for a few items per request.
                summ=self.count_summ(work.work, shift_report_id, item.quantity, session),
                created_by=created_by,
                manual_materials=True,
            )
            session.add(detail)
            material_ids = []
            for material_item in item.materials:
                material = materials[material_item.project_material]
                unit = material.materials.measurement_unit_ref if material.materials else None
                try:
                    quantity = normalize_material_quantity(
                        material_item.quantity, unit.name if unit else None
                    )
                except ShiftReportMaterialValidationError as error:
                    raise ShiftReportValidationError(f"items[{index}]: {error}") from error
                record = ShiftReportMaterials(
                    shift_report_material_id=uuid4(),
                    shift_report=shift_report_id,
                    project_material=material.project_material_id,
                    quantity=quantity,
                    shift_report_detail=detail.shift_report_detail_id,
                    created_by=created_by,
                )
                session.add(record)
                material_ids.append(record.shift_report_material_id)
            result.append((detail.shift_report_detail_id, material_ids))
        session.flush()
        # Once for the whole request: the final base prices percentage allowances.
        AllowancesManager.reprice_percentages(session, shift_report_id)
        return result

    def update_summ(self, work_id, quantity, percentages, session, user_id):
        """Пересчитывает сумму для конкретной работы.

        Возвращает `None`, если цена для категории равна `-1` (работа
        недоступна): такая цена не участвует в расчёте, а сохранённое
        начисление вызывающий код оставляет без изменений.
        """
        logger.debug(
            f"[DEBUG] Входные данные: work_id={work_id}, quantity={quantity}, "
            f"percentages={percentages}, user_id={user_id}"
        )

        # Преобразуем ID к UUID, если это строка
        user_id = self._convert_to_uuid(user_id)
        work_id = self._convert_to_uuid(work_id)

        logger.debug(
            f"[DEBUG] Преобразованные UUID: work_id={work_id}, user_id={user_id}"
        )

        # Получаем пользователя
        user = session.query(Users).filter(Users.user_id == user_id).first()

        if not user:
            logger.warning(f"[WARNING] Пользователь с ID {user_id} не найден!")
            return Decimal(0)

        logger.debug(
            f"[DEBUG] Найден пользователь: {user.user_id}, категория: {user.category}"
        )

        # Получаем цену работы
        resolved = self._resolve_price(session, work_id, user.category)

        if resolved.status is PriceResolution.MISSING:
            logger.warning(
                f"[WARNING] Цена работы для work_id {work_id} и категории {
                    user.category
                } не найдена!"
            )
            return Decimal(0)

        price = resolved.price
        logger.debug(f"[DEBUG] Найдена цена работы: {price}")

        if resolved.status is PriceResolution.UNAVAILABLE:
            logger.warning(
                f"[WARNING] Работа {work_id} недоступна для категории {
                    user.category
                }: начисление не пересчитывается"
            )
            return None

        total_summ = detail_payroll(price, quantity, percentages)
        logger.debug(
            f"[DEBUG] Итоговая сумма (с учетом количества {quantity}): {total_summ}"
        )

        return total_summ

    def update_shift_report_details(self, shift_report_detail_id, **data):
        """Обновление записи по ID, игнорируя None в аргументах."""
        try:
            with self.session_scope() as session:
                logger.debug(
                    f"[DEBUG] Обновление shift_report_detail {
                        shift_report_detail_id
                    } с данными: {data}"
                )

                detail = (
                    session.query(ShiftReportDetails)
                    .filter(
                        ShiftReportDetails.shift_report_detail_id
                        == shift_report_detail_id
                    )
                    .first()
                )

                if not detail:
                    logger.warning(
                        f"[WARNING] Запись ShiftReportDetails с ID {
                            shift_report_detail_id
                        } не найдена!"
                    )
                    return None

                # Получаем shift_report (под блокировкой: пересчёт процентных надбавок)
                shift_report = self._lock_shift(session, detail.shift_report)

                if not shift_report:
                    logger.warning(
                        f"[WARNING] ShiftReport с ID {detail.shift_report} не найден!"
                    )
                    return None

                # Обновляем только явно переданные поля,
                # чтобы не затирать обязательные FK `None`
                if data.get("work") is not None:
                    detail.work = data["work"]
                previous_quantity = detail.quantity
                if data.get("quantity") is not None:
                    detail.quantity = data["quantity"]
                if data.get("project_work") is not None:
                    detail.project_work = data["project_work"]

                # Пересчёт суммы; `None` — цена `-1`, начисление сохраняется
                new_summ = self.update_summ(
                    detail.work,
                    detail.quantity,
                    AllowancesManager.shift_percentages(shift_report),
                    session,
                    shift_report.user,
                )
                if new_summ is not None:
                    detail.summ = new_summ
                elif detail.quantity != previous_quantity:
                    # `-1` cannot price the new quantity: the saved accrual
                    # would no longer match it. The use case rejects this
                    # first; raising here rolls the session back as well.
                    raise ShiftReportWorkUnavailableError([detail.work])

                if detail.manual_materials:
                    # OK-178: hand-entered consumption is kept as is, but must
                    # still match the detail's project_work.
                    for material in detail.shift_report_materials:
                        try:
                            validate_shift_material_record(session, material)
                        except ShiftReportMaterialValidationError as error:
                            raise ShiftReportConflictError(str(error)) from error
                else:
                    self._sync_shift_report_materials(
                        session, detail, detail.created_by
                    )
                AllowancesManager.reprice_percentages(session, detail.shift_report)
                session.commit()
                logger.info(
                    f"[INFO] Обновлены данные для shift_report_detail {
                        shift_report_detail_id
                    }"
                )

                return detail.to_dict()

        except Exception as e:
            logger.error(
                f"[ERROR] Ошибка при обновлении записи {shift_report_detail_id}: {e}",
                extra={"login": "database"},
            )
            raise

    def delete(self, record_id):
        try:
            with self.session_scope() as session:
                record = (
                    session.query(ShiftReportDetails)
                    .filter(ShiftReportDetails.shift_report_detail_id == record_id)
                    .first()
                )
                if not record:
                    return None
                self._lock_shift(session, record.shift_report)

                session.query(ShiftReportMaterials).filter(
                    ShiftReportMaterials.shift_report_detail
                    == record.shift_report_detail_id
                ).delete(synchronize_session=False)
                session.delete(record)
                session.flush()
                AllowancesManager.reprice_percentages(session, record.shift_report)
                return record.to_dict()
        except Exception as e:
            logger.error(
                f"Error deleting shift_report_detail {record_id}: {e}",
                extra={"login": "database"},
            )
            raise

    def _recalculate_details(self, session, shift_report_id, percentages, user):
        """Reprice every work line of the shift with the given percentages."""
        details = (
            session.query(ShiftReportDetails)
            .filter(ShiftReportDetails.shift_report == shift_report_id)
            .all()
        )
        for detail in details:
            new_summ = self.update_summ(
                detail.work, detail.quantity, percentages, session, user
            )
            if new_summ is not None:  # Цена `-1`: сохранённое начисление не меняется
                detail.summ = new_summ
        session.flush()
