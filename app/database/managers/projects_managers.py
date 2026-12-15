import logging
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import and_, asc, case, desc, func
from sqlalchemy.orm import joinedload

# Предполагается, что BaseDBManager в другом файле
from app.database.managers.abstract_manager import BaseDBManager
from app.database.managers.allowances_manager import AllowancesManager
from app.database.models import (
    Acceptances,
    Materials,
    Objects,
    ProjectMaterials,
    Projects,
    ProjectSchedules,
    ProjectWorks,
    ShiftReportDetails,
    ShiftReportMaterials,
    ShiftReports,
    Users,
    WorkAcceptanceRelations,
    WorkMaterialRelations,
)
from app.domain.project_materials.policies import (
    ensure_project_material_identity_unchanged,
)
from app.domain.project_works import ProjectWorkInUseError
from app.domain.projects import ProjectStatus, ProjectValidationError

logger = logging.getLogger("ok_service")
# Shift-level payroll (OK-161/162): allowances are paid per shift, outside any
# work line, so they are summed per shift selection, never per work.
PAYROLL_FIELDS = (
    "shift_report_payroll_base_summ",
    "shift_report_allowances_percentage_summ",
    "shift_report_allowances_fixed_summ",
    "shift_report_allowances_summ",
    "shift_report_payroll_summ",
)
LEADER_PAYROLL_FIELDS = PAYROLL_FIELDS[1:]  # base = shift_report_details_summ there


def payroll_fields(parts: dict[str, Decimal] | None) -> dict[str, float | None]:
    """Stat fields from ``AllowancesManager`` parts; ``None`` parts → all None."""
    if parts is None:
        return {field: None for field in PAYROLL_FIELDS}
    allowances = parts["percentage"] + parts["fixed"]
    return {
        "shift_report_payroll_base_summ": float(parts["base"]),
        "shift_report_allowances_percentage_summ": float(parts["percentage"]),
        "shift_report_allowances_fixed_summ": float(parts["fixed"]),
        "shift_report_allowances_summ": float(allowances),
        "shift_report_payroll_summ": float(parts["base"] + allowances),
    }

STATISTICS_TIMEZONE = ZoneInfo("Asia/Novosibirsk")

EXACT_MATCH_FIELDS = {"status"}


class ProjectsManager(BaseDBManager):
    @property
    def model(self):
        return Projects

    def get_all_filtered_with_status(
        self,
        user: dict[str, Any],
        offset: int = 0,
        limit: int | None = None,
        sort_by: str | None = None,
        sort_order: str = "asc",
        **filters: Any,
    ):
        logger.debug(
            "get_all_filtered_with_status вызывается с фильтрацией, "
            "сортировкой и проверкой статуса объекта.",
            extra={"login": "database"},
        )

        with self.session_scope() as session:
            query = session.query(self.model).options(
                joinedload(Projects.objects)
            )  # Используем joinload для оптимизации

            # Если пользователь — обычный "user", фильтруем проекты по статусу объекта
            if user["role"] == "user":
                query = query.join(
                    Objects, Projects.object == Objects.object_id
                ).filter(Objects.status == "active")
                logger.debug(
                    "Фильтрация: только проекты с объектами в статусе 'active'.",
                    extra={"login": "database"},
                )
            # Применяем стандартные фильтры из filters
            filter_conditions = []
            for key, value in filters.items():
                if value is not None and hasattr(self.model, key):
                    column = getattr(self.model, key)

                    # Проверяем, является ли значение UUID (обычно 36 символов)
                    if isinstance(value, uuid.UUID) or (
                        isinstance(value, str) and len(value) == 36 and "-" in value
                    ):
                        filter_conditions.append(column == value)
                        logger.debug(
                            f"Применяем точный UUID-фильтр: {key} = {value}",
                            extra={"login": "database"},
                        )

                    # Поля, требующие точного сравнения
                    elif key in EXACT_MATCH_FIELDS:
                        filter_conditions.append(column == value)
                        logger.debug(
                            f"Применяем точный фильтр для {key}: {key} = {value}",
                            extra={"login": "database"},
                        )

                    elif isinstance(value, str):
                        value = value.strip()  # Убираем лишние пробелы

                        if "%" not in value:
                            # Добавляем wildcard для частичного поиска
                            value = f"%{value}%"

                        filter_conditions.append(column.ilike(value))
                        logger.debug(
                            f"Применяем ILIKE-фильтр: {key} LIKE {value}",
                            extra={"login": "database"},
                        )

                    else:
                        filter_conditions.append(column == value)
                        logger.debug(
                            f"Применяем фильтр: {key} = {value}",
                            extra={"login": "database"},
                        )

            # Добавляем фильтры в запрос
            if filter_conditions:
                query = query.filter(and_(*filter_conditions))

            # Применяем сортировку
            if sort_by and hasattr(self.model, sort_by):
                order = desc if sort_order == "desc" else asc
                query = query.order_by(order(getattr(self.model, sort_by)))
                logger.debug(
                    f"Применяем сортировку: {sort_by} {sort_order}",
                    extra={"login": "database"},
                )

            # Применяем пагинацию
            if offset:
                query = query.offset(offset)
            if limit:
                query = query.limit(limit)

            records = query.all()
            logger.debug(
                f"Найдено записей: {len(records)}", extra={"login": "database"}
            )

            return [record.to_dict() for record in records]

    def get_projects_by_leader(self, user_id):
        """Получает список проектов, где указанный пользователь является прорабом."""
        try:
            logger.debug(
                f"Fetching projects for project leader: {user_id}",
                extra={"login": "database"},
            )

            with self.session_scope() as session:
                projects = (
                    session.query(Projects)
                    .filter(Projects.project_leader == user_id)
                    .all()
                )

                result = [project.to_dict() for project in projects]

                logger.info(
                    f"Found {len(result)} projects for project leader {user_id}",
                    extra={"login": "database"},
                )

                return result

        except Exception as e:
            logger.error(
                f"Error fetching projects for leader {user_id}: {e}",
                extra={"login": "database"},
            )
            return []

    def get_project_stats(self, project_id):
        try:
            logger.debug(
                f"Fetching project for project id: {project_id}",
                extra={"login": "database"},
            )

            with self.session_scope() as session:
                plan_rows = (
                    session.query(
                        ProjectWorks.work,
                        func.sum(ProjectWorks.quantity),
                        func.sum(ProjectWorks.price * ProjectWorks.quantity),
                        func.max(ProjectWorks.project_work_name),
                    )
                    .filter(ProjectWorks.project == project_id)
                    .group_by(ProjectWorks.work)
                    .all()
                )
                result = {
                    str(work_id): {
                        "project_work_quantity": float(quantity or 0),
                        "project_work_summ": float(summ or 0),
                        "shift_report_details_quantity": 0.0,
                        "shift_report_details_summ": 0.0,
                        "shift_report_details_summ_by_estimate": 0.0,
                        "presented_quantity": None,
                        "presented_summ": None,
                        "accepted_quantity": None,
                        "accepted_summ": None,
                        "project_work_name": name,
                    }
                    for work_id, quantity, summ, name in plan_rows
                }
                actual_rows = (
                    session.query(
                        ShiftReportDetails.work,
                        func.sum(ShiftReportDetails.quantity),
                        func.sum(ShiftReportDetails.summ),
                        func.sum(ShiftReportDetails.quantity * ProjectWorks.price),
                    )
                    .join(
                        ShiftReports,
                        ShiftReports.shift_report_id == ShiftReportDetails.shift_report,
                    )
                    .outerjoin(
                        ProjectWorks,
                        ProjectWorks.project_work_id == ShiftReportDetails.project_work,
                    )
                    .filter(
                        ShiftReports.project == project_id,
                        ShiftReports.signed.is_(True),
                        ShiftReports.deleted.is_(False),
                    )
                    .group_by(ShiftReportDetails.work)
                    .all()
                )
                for work_id, quantity, summ, estimated_summ in actual_rows:
                    stats = result.get(str(work_id))
                    if stats is not None:
                        stats["shift_report_details_quantity"] = float(quantity or 0)
                        stats["shift_report_details_summ"] = float(summ or 0)
                        stats["shift_report_details_summ_by_estimate"] = float(
                            estimated_summ or 0
                        )

                project_work_prices = (
                    session.query(
                        ProjectWorks.project.label("project_id"),
                        ProjectWorks.work.label("work_id"),
                        (
                            func.sum(ProjectWorks.price * ProjectWorks.quantity)
                            / func.nullif(func.sum(ProjectWorks.quantity), 0)
                        ).label("price"),
                    )
                    .filter(ProjectWorks.project == project_id)
                    .group_by(ProjectWorks.project, ProjectWorks.work)
                    .subquery()
                )
                acceptance_rows = (
                    session.query(
                        WorkAcceptanceRelations.work_id,
                        func.sum(WorkAcceptanceRelations.quantity),
                        func.sum(
                            WorkAcceptanceRelations.quantity
                            * project_work_prices.c.price
                        ),
                        func.sum(
                            case(
                                (
                                    Acceptances.status == "documents_signed",
                                    WorkAcceptanceRelations.quantity,
                                ),
                                else_=0,
                            )
                        ),
                        func.sum(
                            case(
                                (
                                    Acceptances.status == "documents_signed",
                                    WorkAcceptanceRelations.quantity
                                    * project_work_prices.c.price,
                                ),
                                else_=0,
                            )
                        ),
                    )
                    .join(
                        Acceptances,
                        Acceptances.id == WorkAcceptanceRelations.acceptance_id,
                    )
                    .outerjoin(
                        project_work_prices,
                        and_(
                            project_work_prices.c.project_id == Acceptances.project_id,
                            project_work_prices.c.work_id
                            == WorkAcceptanceRelations.work_id,
                        ),
                    )
                    .filter(Acceptances.project_id == project_id)
                    .group_by(WorkAcceptanceRelations.work_id)
                    .all()
                )
                for (
                    work_id,
                    presented_qty,
                    presented_summ,
                    accepted_qty,
                    accepted_summ,
                ) in acceptance_rows:
                    stats = result.get(str(work_id))
                    if stats is None:
                        continue
                    stats["presented_quantity"] = (
                        float(presented_qty) if presented_qty is not None else None
                    )
                    stats["presented_summ"] = (
                        float(presented_summ) if presented_summ is not None else None
                    )
                    stats["accepted_quantity"] = (
                        float(accepted_qty) if accepted_qty is not None else None
                    )
                    stats["accepted_summ"] = (
                        float(accepted_summ) if accepted_summ is not None else None
                    )
                return result
        except Exception as e:
            logger.error(
                f"Error fetching projects for leader {project_id}: {e}",
                extra={"login": "database"},
            )
            return {}

    def get_project_stats_many(self, project_ids):
        """Load plan, shift and acceptance aggregates for all projects in a batch."""
        project_ids = list(project_ids)
        if not project_ids:
            return {}
        try:
            with self.session_scope() as session:
                stats_by_project = {project_id: {} for project_id in project_ids}
                plan_rows = (
                    session.query(
                        ProjectWorks.project,
                        ProjectWorks.work,
                        func.sum(ProjectWorks.quantity),
                        func.sum(ProjectWorks.price * ProjectWorks.quantity),
                        func.max(ProjectWorks.project_work_name),
                    )
                    .filter(ProjectWorks.project.in_(project_ids))
                    .group_by(ProjectWorks.project, ProjectWorks.work)
                    .all()
                )
                for project_id, work_id, quantity, summ, name in plan_rows:
                    stats_by_project[project_id][str(work_id)] = {
                        "project_work_quantity": float(quantity or 0),
                        "project_work_summ": float(summ or 0),
                        "shift_report_details_quantity": 0.0,
                        "shift_report_details_summ": 0.0,
                        "shift_report_details_summ_by_estimate": 0.0,
                        "presented_quantity": None,
                        "presented_summ": None,
                        "accepted_quantity": None,
                        "accepted_summ": None,
                        "project_work_name": name,
                    }

                actual_rows = (
                    session.query(
                        ShiftReports.project,
                        ShiftReportDetails.work,
                        func.sum(ShiftReportDetails.quantity),
                        func.sum(ShiftReportDetails.summ),
                        func.sum(ShiftReportDetails.quantity * ProjectWorks.price),
                    )
                    .join(
                        ShiftReports,
                        ShiftReports.shift_report_id == ShiftReportDetails.shift_report,
                    )
                    .outerjoin(
                        ProjectWorks,
                        ProjectWorks.project_work_id == ShiftReportDetails.project_work,
                    )
                    .filter(
                        ShiftReports.project.in_(project_ids),
                        ShiftReports.signed.is_(True),
                        ShiftReports.deleted.is_(False),
                    )
                    .group_by(ShiftReports.project, ShiftReportDetails.work)
                    .all()
                )
                for project_id, work_id, quantity, summ, estimated_summ in actual_rows:
                    stats = stats_by_project[project_id].get(str(work_id))
                    if stats is not None:
                        stats["shift_report_details_quantity"] = float(quantity or 0)
                        stats["shift_report_details_summ"] = float(summ or 0)
                        stats["shift_report_details_summ_by_estimate"] = float(
                            estimated_summ or 0
                        )

                project_work_prices = (
                    session.query(
                        ProjectWorks.project.label("project_id"),
                        ProjectWorks.work.label("work_id"),
                        (
                            func.sum(ProjectWorks.price * ProjectWorks.quantity)
                            / func.nullif(func.sum(ProjectWorks.quantity), 0)
                        ).label("price"),
                    )
                    .filter(ProjectWorks.project.in_(project_ids))
                    .group_by(ProjectWorks.project, ProjectWorks.work)
                    .subquery()
                )
                acceptance_rows = (
                    session.query(
                        Acceptances.project_id,
                        WorkAcceptanceRelations.work_id,
                        func.sum(WorkAcceptanceRelations.quantity),
                        func.sum(
                            WorkAcceptanceRelations.quantity
                            * project_work_prices.c.price
                        ),
                        func.sum(
                            case(
                                (
                                    Acceptances.status == "documents_signed",
                                    WorkAcceptanceRelations.quantity,
                                ),
                                else_=0,
                            )
                        ),
                        func.sum(
                            case(
                                (
                                    Acceptances.status == "documents_signed",
                                    WorkAcceptanceRelations.quantity
                                    * project_work_prices.c.price,
                                ),
                                else_=0,
                            )
                        ),
                    )
                    .join(
                        Acceptances,
                        Acceptances.id == WorkAcceptanceRelations.acceptance_id,
                    )
                    .outerjoin(
                        project_work_prices,
                        and_(
                            project_work_prices.c.project_id == Acceptances.project_id,
                            project_work_prices.c.work_id
                            == WorkAcceptanceRelations.work_id,
                        ),
                    )
                    .filter(Acceptances.project_id.in_(project_ids))
                    .group_by(Acceptances.project_id, WorkAcceptanceRelations.work_id)
                    .all()
                )
                for (
                    project_id,
                    work_id,
                    presented_qty,
                    presented_summ,
                    accepted_qty,
                    accepted_summ,
                ) in acceptance_rows:
                    stats = stats_by_project[project_id].get(str(work_id))
                    if stats is not None:
                        stats["presented_quantity"] = (
                            float(presented_qty) if presented_qty is not None else None
                        )
                        stats["presented_summ"] = (
                            float(presented_summ)
                            if presented_summ is not None
                            else None
                        )
                        stats["accepted_quantity"] = (
                            float(accepted_qty) if accepted_qty is not None else None
                        )
                        stats["accepted_summ"] = (
                            float(accepted_summ) if accepted_summ is not None else None
                        )
                return stats_by_project
        except Exception as error:
            logger.error("Error fetching batched project statistics: %s", error)
            raise

    def get_project_material_stats(self, project_id):
        """Return plan and signed factual material aggregates for one project."""
        try:
            with self.session_scope() as session:
                result = {}
                plan_rows = (
                    session.query(
                        ProjectMaterials.material,
                        func.sum(ProjectMaterials.quantity),
                        func.sum(ProjectMaterials.summ),
                        func.max(Materials.name),
                    )
                    .outerjoin(
                        Materials, Materials.material_id == ProjectMaterials.material
                    )
                    .filter(ProjectMaterials.project == project_id)
                    .group_by(ProjectMaterials.material)
                    .all()
                )
                for material_id, quantity, summ, name in plan_rows:
                    result[str(material_id)] = {
                        "project_material_quantity": float(quantity or 0),
                        "project_material_summ": float(summ or 0),
                        "shift_report_material_quantity": 0.0,
                        "shift_report_material_summ_by_estimate": 0.0,
                        "material_name": name,
                    }

                actual_rows = (
                    session.query(
                        ProjectMaterials.material,
                        func.sum(ShiftReportMaterials.quantity),
                        func.sum(
                            ShiftReportMaterials.quantity * ProjectMaterials.price
                        ),
                        func.max(Materials.name),
                    )
                    .join(
                        ShiftReports,
                        ShiftReports.shift_report_id
                        == ShiftReportMaterials.shift_report,
                    )
                    .outerjoin(
                        ProjectMaterials,
                        ProjectMaterials.project_material_id
                        == ShiftReportMaterials.project_material,
                    )
                    .outerjoin(
                        Materials,
                        Materials.material_id == ProjectMaterials.material,
                    )
                    .filter(
                        ShiftReports.project == project_id,
                        ShiftReports.signed.is_(True),
                        ShiftReports.deleted.is_(False),
                    )
                    .group_by(ProjectMaterials.material)
                    .all()
                )
                for material_id, quantity, estimate_summ, name in actual_rows:
                    stats = result.setdefault(
                        str(material_id),
                        {
                            "project_material_quantity": 0.0,
                            "project_material_summ": 0.0,
                            "shift_report_material_quantity": 0.0,
                            "shift_report_material_summ_by_estimate": 0.0,
                            "material_name": name,
                        },
                    )
                    stats["shift_report_material_quantity"] = float(quantity or 0)
                    stats["shift_report_material_summ_by_estimate"] = float(
                        estimate_summ or 0
                    )
                return result
        except Exception as error:
            logger.error("Error fetching project material statistics: %s", error)
            raise

    def get_object_stats(self, object_id):
        with self.session_scope() as session:
            projects = (
                session.query(Projects.project_id, Projects.name)
                .filter(
                    Projects.object == object_id,
                    Projects.deleted.is_(False),
                )
                .order_by(Projects.created_at.asc())
                .all()
            )

        return self._build_grouped_project_stats(projects, detailed=False)

    def get_active_project_ids_by_object(self, object_id: UUID) -> list[UUID]:
        with self.session_scope() as session:
            return [
                project_id
                for (project_id,) in session.query(Projects.project_id)
                .filter(Projects.object == object_id, Projects.deleted.is_(False))
                .all()
            ]

    def get_object_stats_details(self, object_id):
        with self.session_scope() as session:
            projects = (
                session.query(Projects.project_id, Projects.name)
                .filter(
                    Projects.object == object_id,
                    Projects.deleted.is_(False),
                )
                .order_by(Projects.created_at.asc())
                .all()
            )

        return self._build_grouped_project_stats(projects, detailed=True)

    def get_project_leader_stats(self, project_leader_id):
        with self.session_scope() as session:
            projects = (
                session.query(Projects.project_id, Projects.name)
                .filter(
                    Projects.project_leader == project_leader_id,
                    Projects.deleted.is_(False),
                )
                .order_by(Projects.created_at.asc())
                .all()
            )
        return self._build_grouped_project_stats(projects, detailed=False)

    def get_project_leader_stats_details(self, project_leader_id):
        with self.session_scope() as session:
            projects = (
                session.query(Projects.project_id, Projects.name)
                .filter(
                    Projects.project_leader == project_leader_id,
                    Projects.deleted.is_(False),
                )
                .order_by(Projects.created_at.asc())
                .all()
            )
        return self._build_grouped_project_stats(projects, detailed=True)

    def get_all_objects_stats(self, *, offset=0, limit=10, search=None):
        with self.session_scope() as session:
            query = session.query(Objects.object_id, Objects.name).filter(
                Objects.deleted.is_(False)
            )
            if search:
                query = query.filter(Objects.name.ilike(f"%{search}%"))
            objects = query.order_by(Objects.name.asc()).all()

            projects = (
                (
                    session.query(Projects.project_id, Projects.object)
                    .filter(
                        Projects.object.in_([object_id for object_id, _ in objects]),
                        Projects.deleted.is_(False),
                    )
                    .all()
                )
                if objects
                else []
            )
            project_ids = [project_id for project_id, _ in projects]
            stats_by_project = self.get_project_stats_many(project_ids)
            payroll = AllowancesManager().payroll_sums(project_ids)
            by_object = {object_id: [] for object_id, _ in objects}
            payroll_by_object = {object_id: [] for object_id, _ in objects}
            for project_id, object_id in projects:
                by_object[object_id].append(stats_by_project.get(project_id, {}))
                payroll_by_object[object_id].append(payroll.get(project_id))

            items = []
            total = {field: None for field in self._stat_summary_fields()}
            for object_id, name in objects:
                summary = self._summarize_stats_maps(
                    by_object[object_id], payroll_by_object[object_id]
                )
                self._merge_stats_summary(total, summary)
                items.append(
                    {"object_id": str(object_id), "name": name, "stats": summary}
                )

            return {
                "total": total,
                "objects": items[offset : offset + limit],
                "total_count": len(items),
                "_all_object_ids": [str(object_id) for object_id, _ in objects],
            }

    def get_all_project_leaders_fact_stats(
        self,
        *,
        offset=0,
        limit=10,
        search=None,
        date_from=None,
        date_to=None,
        project_leader_ids=None,
    ):
        with self.session_scope() as session:
            query = session.query(Users.user_id, Users.login, Users.name).filter(
                Users.role == "project-leader", Users.deleted.is_(False)
            )
            if search:
                pattern = f"%{search}%"
                query = query.filter(
                    (Users.login.ilike(pattern)) | (Users.name.ilike(pattern))
                )
            if project_leader_ids:
                query = query.filter(Users.user_id.in_(project_leader_ids))
            leaders = query.order_by(Users.name.asc(), Users.login.asc()).all()
            leader_ids = [user_id for user_id, _, _ in leaders]
            projects = (
                (
                    session.query(
                        Projects.project_id, Projects.project_leader, Projects.name
                    )
                    .filter(
                        Projects.project_leader.in_(leader_ids),
                        Projects.deleted.is_(False),
                    )
                    .all()
                )
                if leaders
                else []
            )

            project_ids = [project_id for project_id, _, _ in projects]
            by_project = {project_id: {} for project_id in project_ids}
            material_by_project = {project_id: {} for project_id in project_ids}
            month_keys: set[str] = set(self._month_keys(date_from, date_to))
            if project_ids:
                fact_query = (
                    session.query(
                        ShiftReports.project,
                        ShiftReports.date,
                        func.sum(ShiftReportDetails.quantity),
                        func.sum(ShiftReportDetails.summ),
                        func.sum(ShiftReportDetails.quantity * ProjectWorks.price),
                    )
                    .join(
                        ShiftReportDetails,
                        ShiftReports.shift_report_id == ShiftReportDetails.shift_report,
                    )
                    .outerjoin(
                        ProjectWorks,
                        ProjectWorks.project_work_id == ShiftReportDetails.project_work,
                    )
                    .filter(
                        ShiftReports.project.in_(project_ids),
                        ShiftReports.deleted.is_(False),
                        ShiftReports.signed.is_(True),
                    )
                )
                if date_from is not None:
                    fact_query = fact_query.filter(ShiftReports.date >= date_from)
                if date_to is not None:
                    fact_query = fact_query.filter(ShiftReports.date <= date_to)
                for (
                    project_id,
                    report_date,
                    quantity,
                    summ,
                    estimated_summ,
                ) in fact_query.group_by(ShiftReports.project, ShiftReports.date).all():
                    month = self._month_key(report_date)
                    month_keys.add(month)
                    by_project[project_id].setdefault(month, self._empty_fact_stats())
                    self._merge_fact_stats(
                        by_project[project_id][month],
                        {
                            "shift_report_details_quantity": float(quantity or 0),
                            "shift_report_details_summ": float(summ or 0),
                            "shift_report_details_summ_by_estimate": float(
                                estimated_summ or 0
                            ),
                        },
                    )

                # Shift-level allowances: aggregated apart from the lines (no join
                # multiplication); payroll = details summ + allowances.
                day_filters = []
                if date_from is not None:
                    day_filters.append(ShiftReports.date >= date_from)
                if date_to is not None:
                    day_filters.append(ShiftReports.date <= date_to)
                for (project_id, report_date), parts in (
                    AllowancesManager()
                    .payroll_sums_by_day(project_ids, *day_filters)
                    .items()
                ):
                    month = self._month_key(report_date)
                    month_keys.add(month)
                    stats = by_project[project_id].setdefault(
                        month, self._empty_fact_stats()
                    )
                    fields = payroll_fields(parts)
                    for field in LEADER_PAYROLL_FIELDS[:-1]:
                        stats[field] += fields[field]

                material_query = (
                    session.query(
                        ShiftReports.project,
                        ShiftReports.date,
                        func.sum(ShiftReportMaterials.quantity),
                        func.sum(
                            ShiftReportMaterials.quantity * ProjectMaterials.price
                        ),
                    )
                    .join(
                        ShiftReportMaterials,
                        ShiftReports.shift_report_id
                        == ShiftReportMaterials.shift_report,
                    )
                    .outerjoin(
                        ProjectMaterials,
                        ProjectMaterials.project_material_id
                        == ShiftReportMaterials.project_material,
                    )
                    .filter(
                        ShiftReports.project.in_(project_ids),
                        ShiftReports.deleted.is_(False),
                        ShiftReports.signed.is_(True),
                    )
                )
                if date_from is not None:
                    material_query = material_query.filter(
                        ShiftReports.date >= date_from
                    )
                if date_to is not None:
                    material_query = material_query.filter(ShiftReports.date <= date_to)
                for (
                    project_id,
                    report_date,
                    quantity,
                    estimate_summ,
                ) in material_query.group_by(
                    ShiftReports.project, ShiftReports.date
                ).all():
                    month = self._month_key(report_date)
                    material_by_project[project_id].setdefault(
                        month, self._empty_material_fact_stats()
                    )
                    self._merge_material_fact_stats(
                        material_by_project[project_id][month],
                        {
                            "shift_report_material_quantity": float(quantity or 0),
                            "shift_report_material_summ_by_estimate": float(
                                estimate_summ or 0
                            ),
                        },
                    )

            ordered_months = sorted(month_keys)
            for months in by_project.values():
                # Lines (the base) are in shift_report_details_summ already.
                for stats in months.values():
                    stats["shift_report_payroll_summ"] = (
                        stats["shift_report_details_summ"]
                        + stats["shift_report_allowances_summ"]
                    )
            for project_id in by_project:
                by_project[project_id] = {
                    month: by_project[project_id].get(month, self._empty_fact_stats())
                    for month in ordered_months
                }
                material_by_project[project_id] = {
                    month: material_by_project[project_id].get(
                        month, self._empty_material_fact_stats()
                    )
                    for month in ordered_months
                }

            items = []
            total = {month: self._empty_fact_stats() for month in ordered_months}
            material_totals = {
                month: self._empty_material_fact_stats() for month in ordered_months
            }
            by_leader = {user_id: [] for user_id in leader_ids}
            for project_id, leader_id, name in projects:
                by_leader[leader_id].append(
                    {
                        "project_id": str(project_id),
                        "name": name,
                        "stats": by_project[project_id],
                        "material_stats": material_by_project[project_id],
                    }
                )
            for user_id, login, name in leaders:
                leader_projects = by_leader[user_id]
                leader_total = {
                    month: self._empty_fact_stats() for month in ordered_months
                }
                leader_material_total = {
                    month: self._empty_material_fact_stats() for month in ordered_months
                }
                for project in leader_projects:
                    for month, stats in project["stats"].items():
                        self._merge_fact_stats(leader_total[month], stats)
                    for month, stats in project["material_stats"].items():
                        self._merge_material_fact_stats(
                            leader_material_total[month], stats
                        )
                for month in ordered_months:
                    self._merge_fact_stats(total[month], leader_total[month])
                    self._merge_material_fact_stats(
                        material_totals[month], leader_material_total[month]
                    )
                items.append(
                    {
                        "user_id": str(user_id),
                        "login": login,
                        "name": name,
                        "stats": leader_total,
                        "material_stats": leader_material_total,
                        "projects": leader_projects,
                    }
                )

            return {
                "total": total,
                "material_totals": material_totals,
                "project_leaders": items[offset : offset + limit],
                "total_count": len(items),
            }

    @staticmethod
    def _leader_fact_stat_fields():
        return (
            "shift_report_details_quantity",
            "shift_report_details_summ",
            "shift_report_details_summ_by_estimate",
            *LEADER_PAYROLL_FIELDS,
        )

    @classmethod
    def _empty_fact_stats(cls):
        return dict.fromkeys(cls._leader_fact_stat_fields(), 0.0)

    @staticmethod
    def _empty_material_fact_stats():
        return {
            "shift_report_material_quantity": 0.0,
            "shift_report_material_summ_by_estimate": 0.0,
        }

    @staticmethod
    def _merge_material_fact_stats(total, stats):
        for field in (
            "shift_report_material_quantity",
            "shift_report_material_summ_by_estimate",
        ):
            total[field] += stats.get(field, 0.0) or 0.0

    @staticmethod
    def _month_key(timestamp: int) -> str:
        return datetime.fromtimestamp(
            timestamp / 1000, tz=STATISTICS_TIMEZONE
        ).strftime("%Y-%m")

    @classmethod
    def _month_keys(cls, date_from: int | None, date_to: int | None) -> tuple[str, ...]:
        if date_from is None or date_to is None:
            return ()
        start = datetime.fromtimestamp(
            date_from / 1000, tz=STATISTICS_TIMEZONE
        ).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        end = datetime.fromtimestamp(date_to / 1000, tz=STATISTICS_TIMEZONE).replace(
            day=1, hour=0, minute=0, second=0, microsecond=0
        )
        months = []
        current = start
        while current <= end:
            months.append(current.strftime("%Y-%m"))
            if current.month == 12:
                current = current.replace(year=current.year + 1, month=1)
            else:
                current = current.replace(month=current.month + 1)
        return tuple(months)

    @classmethod
    def _merge_fact_stats(cls, total, stats):
        for field in cls._leader_fact_stat_fields():
            total[field] += stats.get(field, 0.0) or 0.0

    def _build_grouped_project_stats(self, projects, *, detailed):
        if not projects:
            return {"total": {}, "projects": []}
        project_stats = []
        total = {}
        if not detailed:
            total = {field: None for field in self._stat_summary_fields()}
        project_ids = [project_id for project_id, _ in projects]
        stats_by_project = self.get_project_stats_many(project_ids)
        # Detailed stats are per work; shift-level allowances have no work.
        payroll = {} if detailed else AllowancesManager().payroll_sums(project_ids)
        for project_id, name in projects:
            stats = stats_by_project.get(project_id, {})
            value = (
                stats
                if detailed
                else self._summarize_project_stats(stats, payroll.get(project_id))
            )
            project_stats.append(
                {"project_id": str(project_id), "name": name, "stats": value}
            )
            if detailed:
                self._merge_detailed_stats(total, stats)
            else:
                self._merge_stats_summary(total, value)
        return {"total": total, "projects": project_stats}

    @staticmethod
    def _merge_detailed_stats(total, stats):
        for work_id, work_stats in stats.items():
            if work_id not in total:
                total[work_id] = dict(work_stats)
                continue
            for field, value in work_stats.items():
                if isinstance(value, (int, float)):
                    total[work_id][field] = (total[work_id].get(field) or 0) + value
                elif total[work_id].get(field) is None and value is not None:
                    total[work_id][field] = value

    @staticmethod
    def _stat_summary_fields():
        return (
            "project_work_quantity",
            "project_work_summ",
            "shift_report_details_quantity",
            "shift_report_details_summ",
            "shift_report_details_summ_by_estimate",
            "presented_quantity",
            "presented_summ",
            "accepted_quantity",
            "accepted_summ",
            *PAYROLL_FIELDS,
        )

    @classmethod
    def _summarize_project_stats(cls, stats, payroll=None):
        """Sum per-work stats; payroll comes per project from its shifts.

        ``payroll``: ``AllowancesManager.payroll_sums`` parts of the project,
        ``None`` when it has no counted shift with work lines.
        """
        fields = cls._stat_summary_fields()
        summary: dict[str, float | None] = {field: None for field in fields}
        for item in stats.values():
            for field in fields:
                value = item.get(field)
                if value is not None:
                    summary[field] = (summary[field] or 0) + value
        summary.update(payroll_fields(payroll))
        return summary

    @classmethod
    def _summarize_stats_maps(cls, stats_maps, payrolls=None):
        summary = {field: None for field in cls._stat_summary_fields()}
        payrolls = list(payrolls) if payrolls is not None else []
        for index, stats in enumerate(stats_maps):
            cls._merge_stats_summary(
                summary,
                cls._summarize_project_stats(
                    stats, payrolls[index] if index < len(payrolls) else None
                ),
            )
        return summary

    @staticmethod
    def _merge_stats_summary(total, summary):
        for field, value in summary.items():
            if value is not None:
                total[field] = (total.get(field) or 0) + value

    def get_all_project_ids(self) -> list[UUID]:
        with self.session_scope() as session:
            return [project_id for (project_id,) in session.query(Projects.project_id)]

    def get_project_statuses_by_object(self, object_id: UUID) -> list[str]:
        with self.session_scope() as session:
            return [
                status.value if hasattr(status, "value") else str(status)
                for (status,) in session.query(Projects.status)
                .filter(Projects.object == object_id, Projects.deleted.is_(False))
                .all()
            ]

    def get_object_status(self, object_id: UUID) -> str | None:
        with self.session_scope() as session:
            return (
                session.query(Objects.status)
                .filter(Objects.object_id == object_id)
                .scalar()
            )

    def update_status_if_current(
        self,
        project_id: UUID,
        expected_status: ProjectStatus,
        new_status: ProjectStatus,
    ) -> dict[str, Any] | None:
        with self.session_scope() as session:
            project = (
                session.query(Projects)
                .filter(
                    Projects.project_id == project_id,
                    Projects.status == expected_status,
                )
                .with_for_update()
                .first()
            )
            if project is None:
                return None
            object_status = (
                session.query(Objects.status)
                .filter(Objects.object_id == project.object)
                .scalar()
            )
            if object_status == "waiting":
                raise ProjectValidationError(
                    "Project status cannot be changed while the object is waiting"
                )
            if new_status is ProjectStatus.CLOSED:
                project_works = (
                    session.query(ProjectWorks)
                    .filter(ProjectWorks.project == project_id)
                    .with_for_update()
                    .all()
                )
                if any(not project_work.signed for project_work in project_works):
                    raise ProjectValidationError(
                        "Project cannot be closed until all project works are signed"
                    )
                acceptances = (
                    session.query(Acceptances.status)
                    .filter(Acceptances.project_id == project_id)
                    .all()
                )
                if any(status != "documents_signed" for (status,) in acceptances):
                    raise ProjectValidationError(
                        "Project cannot be closed until all acceptances have "
                        "signed documents"
                    )
            project.status = new_status
            session.flush()
            return project.to_dict()

    def get_project_stats_by_project_work(self, project_id):
        try:
            logger.debug(
                f"Fetching project stats BY PROJECT WORK for project id: {project_id}",
                extra={"login": "database"},
            )

            with self.session_scope() as session:
                project_works = (
                    session.query(ProjectWorks)
                    .filter(ProjectWorks.project == project_id)
                    .all()
                )

                result = {
                    str(work.project_work_id): {
                        "project_work_quantity": 0,
                        "shift_report_details_quantity": 0,
                        "project_work_name": work.project_work_name,
                    }
                    for work in project_works
                }

                project_works = [work.to_dict() for work in project_works]
                for work in project_works:
                    work_id = str(work["project_work_id"])
                    if isinstance(work["quantity"], Decimal):
                        work["quantity"] = float(work["quantity"])
                    result[work_id]["project_work_quantity"] += work["quantity"]

                reports = (
                    session.query(ShiftReports)
                    .filter(
                        ShiftReports.project == project_id,
                        ShiftReports.signed.is_(True),
                    )
                    .all()
                )

                reports = [report.to_dict() for report in reports]
                for report in reports:
                    details = (
                        session.query(ShiftReportDetails)
                        .filter(
                            ShiftReportDetails.shift_report
                            == UUID(report["shift_report_id"])
                        )
                        .all()
                    )
                    details = [detail.to_dict() for detail in details]

                    for detail in details:
                        project_work = detail.get("project_work") or {}
                        detail_project_work_id = project_work.get("project_work_id")
                        if not detail_project_work_id:
                            continue
                        detail_project_work_id = str(detail_project_work_id)
                        if isinstance(detail["quantity"], Decimal):
                            detail["quantity"] = float(detail["quantity"])
                        if detail_project_work_id in result:
                            result[detail_project_work_id][
                                "shift_report_details_quantity"
                            ] += detail["quantity"]
                        else:
                            logger.warning(
                                f"Work ID {detail_project_work_id} not found in result",
                                extra={"login": "database"},
                            )

                return result
        except Exception as e:
            logger.error(
                f"Error fetching project stats by project_work for project {
                    project_id
                }: {e}",
                extra={"login": "database"},
            )
            return {}

    def get_project_stats_by_project_materials(self, project_id):
        try:
            logger.debug(
                f"Fetching project stats BY PROJECT MATERIALS for project id: {
                    project_id
                }",
                extra={"login": "database"},
            )

            with self.session_scope() as session:
                project_materials = (
                    session.query(ProjectMaterials)
                    .filter(ProjectMaterials.project == project_id)
                    .all()
                )

                result = {
                    str(pm.material): {
                        "project_material_quantity": 0,
                        "shift_report_materials_quantity": 0,
                        "material_name": pm.materials.name if pm.materials else None,
                    }
                    for pm in project_materials
                }

                for pm in project_materials:
                    material_id = str(pm.material)
                    quantity = pm.quantity
                    if isinstance(quantity, Decimal):
                        quantity = float(quantity)
                    if material_id not in result:
                        result[material_id] = {
                            "project_material_quantity": 0,
                            "shift_report_materials_quantity": 0,
                            "material_name": pm.materials.name
                            if pm.materials
                            else None,
                        }
                    result[material_id]["project_material_quantity"] += quantity

                reports = (
                    session.query(ShiftReports)
                    .filter(
                        ShiftReports.project == project_id,
                        ShiftReports.signed.is_(True),
                    )
                    .all()
                )

                report_ids = [report.shift_report_id for report in reports]
                if report_ids:
                    shift_materials = (
                        session.query(ShiftReportMaterials)
                        .filter(ShiftReportMaterials.shift_report.in_(report_ids))
                        .all()
                    )
                else:
                    shift_materials = []

                for sm in shift_materials:
                    material_id = str(sm.project_materials.material)
                    quantity = sm.quantity
                    if isinstance(quantity, Decimal):
                        quantity = float(quantity)

                    if material_id not in result:
                        result[material_id] = {
                            "project_material_quantity": 0,
                            "shift_report_materials_quantity": 0,
                            "material_name": None,
                        }
                    result[material_id]["shift_report_materials_quantity"] += quantity

                return result
        except Exception as e:
            logger.error(
                f"Error fetching project stats by project materials for project {
                    project_id
                }: {e}",
                extra={"login": "database"},
            )
            return {}


class ProjectSchedulesManager(BaseDBManager):
    @property
    def model(self):
        return ProjectSchedules

    def get_schedule_ids_by_project_leader(self, user_id):
        """
        Возвращает ID всех ProjectWorks, где пользователь является project_leader.
        """
        leader_id = user_id if isinstance(user_id, UUID) else UUID(str(user_id))
        with self.session_scope() as session:
            schedule_ids = (
                session.query(ProjectSchedules.project_schedule_id)
                .join(Projects, ProjectSchedules.project == Projects.project_id)
                .filter(Projects.project_leader == leader_id)
                .all()
            )

            # ✅ Достаём первый элемент из tuple
            result = [str(schedule_id[0]) for schedule_id in schedule_ids]
            logger.debug(
                f"Найдено {len(result)} работ для project_leader={user_id}",
                extra={"login": "database"},
            )
            return result


class ProjectWorksManager(BaseDBManager):
    @property
    def model(self):
        return ProjectWorks

    def _sync_project_materials(
        self, session, project_work, created_by, remove_obsolete=True
    ):
        existing = (
            session.query(ProjectMaterials)
            .filter(ProjectMaterials.project_work == project_work.project_work_id)
            .order_by(ProjectMaterials.created_at, ProjectMaterials.project_material_id)
            .with_for_update()
            .all()
        )
        by_material = {}
        for row in existing:
            by_material.setdefault(row.material, []).append(row)

        relations = (
            session.query(WorkMaterialRelations)
            .options(joinedload(WorkMaterialRelations.materials))
            .filter(WorkMaterialRelations.work == project_work.work)
            .all()
        )
        desired_materials = {relation.material for relation in relations}
        for row in existing:
            if row.material not in desired_materials and remove_obsolete:
                # The FK rejects removal of specification rows used by actuals.
                session.delete(row)
            elif row.project != project_work.project:
                used = (
                    session.query(ShiftReportMaterials.shift_report_material_id)
                    .filter(
                        ShiftReportMaterials.project_material == row.project_material_id
                    )
                    .first()
                    is not None
                )
                ensure_project_material_identity_unchanged(
                    used=used,
                    current_identity=(row.project, row.material, row.project_work),
                    target_identity=(
                        project_work.project,
                        row.material,
                        row.project_work,
                    ),
                )
                row.project = project_work.project

        for relation in relations:
            quantity = Decimal(project_work.quantity) * Decimal(relation.quantity)
            material = relation.materials
            if material and material.measurement_unit:
                unit = str(material.measurement_unit_ref.name).strip().lower()
                if unit == "шт.":
                    quantity = Decimal(int(quantity))

            candidates = by_material.get(relation.material, [])
            if candidates:
                row = candidates.pop(0)
                row.quantity = quantity
                row.summ = quantity * row.price if row.price is not None else None
            else:
                session.add(
                    ProjectMaterials(
                        project_material_id=uuid.uuid4(),
                        project_material_name=material.name if material else None,
                        project=project_work.project,
                        material=relation.material,
                        quantity=quantity,
                        project_work=project_work.project_work_id,
                        created_by=created_by,
                    )
                )
        session.flush()

    def add(self, **kwargs):
        created_by = kwargs.get("created_by")
        with self.session_scope() as session:
            new_record = self.model(**kwargs)  # type: ignore
            session.add(new_record)
            session.flush()
            self._sync_project_materials(
                session, new_record, created_by or new_record.created_by
            )
            return new_record.to_dict()

    def update(self, record_id, **kwargs):
        filtered_kwargs = {
            key: value for key, value in kwargs.items() if value is not None
        }
        if not filtered_kwargs:
            return None

        with self.session_scope() as session:
            record = (
                session.query(self.model)
                .filter(self.model.project_work_id == record_id)
                .first()
            )
            if not record:
                return None

            changed = {
                key
                for key, value in filtered_kwargs.items()
                if getattr(record, key) != value and str(getattr(record, key)) != str(value)
            }
            for key, value in filtered_kwargs.items():
                setattr(record, key, value)

            session.flush()
            # Name, price or signing must not touch linked specification materials.
            if changed & {"work", "quantity", "project"}:
                self._sync_project_materials(
                    session,
                    record,
                    record.created_by,
                    remove_obsolete="work" in changed,
                )
            return record.to_dict()

    def delete(self, record_id):
        with self.session_scope() as session:
            # FOR UPDATE blocks concurrent material links (their FK check needs
            # FOR KEY SHARE) until this delete commits or rolls back.
            record = (
                session.query(self.model)
                .filter(self.model.project_work_id == record_id)
                .with_for_update()
                .first()
            )
            if not record:
                return None

            linked = (
                session.query(ProjectMaterials)
                .filter(ProjectMaterials.project_work == record.project_work_id)
                .count()
            )
            if linked:
                raise ProjectWorkInUseError(
                    f"Cannot delete project work: {linked} project material(s) are "
                    "linked to it. Unlink them (set project_work to null) or "
                    "delete them first."
                )
            session.delete(record)
            session.flush()
            return record.to_dict()

    def get_work_ids_by_project_leader(self, user_id):
        """
        Возвращает ID всех ProjectWorks, где пользователь является project_leader.
        """
        leader_id = user_id if isinstance(user_id, UUID) else UUID(str(user_id))
        with self.session_scope() as session:
            work_ids = (
                session.query(ProjectWorks.project_work_id)
                .join(Projects, ProjectWorks.project == Projects.project_id)
                .filter(Projects.project_leader == leader_id)
                .all()
            )

            # ✅ Достаём первый элемент из tuple
            result = [str(work_id[0]) for work_id in work_ids]
            logger.debug(
                f"Найдено {len(result)} работ для project_leader={user_id}",
                extra={"login": "database"},
            )
            return result

    def get_manager(self, project):
        """Получение ID менеджера объекта по project"""
        try:
            logger.debug(
                f"Получение manager ID для project: {project}",
                extra={"login": "database"},
            )

            with self.session_scope() as session:
                # 🔥 Загружаем Projects и Objects через Projects
                project_data = (
                    session.query(Projects)
                    .options(
                        # Теперь objects загружается через Projects
                        joinedload(Projects.objects)
                    )
                    .filter(Projects.project_id == project)
                    .first()
                )

                if not project_data or not project_data.objects:
                    logger.warning(
                        f"Проект {project} или его объект не найден",
                        extra={"login": "database"},
                    )
                    return None

                manager_id = project_data.objects.manager  # 🔥 Теперь это корректно
                if not manager_id:
                    logger.warning(
                        f"У объекта проекта {project} нет менеджера",
                        extra={"login": "database"},
                    )
                    return None

                logger.info(
                    f"Найден manager ID {manager_id} для project {project}",
                    extra={"login": "database"},
                )
                return str(manager_id)  # Приводим UUID к строке

        except Exception as e:
            logger.error(
                f"Ошибка при получении manager ID: {e}", extra={"login": "database"}
            )
            raise

    def get_project_leader(self, project_work_id):
        """Получение ID руководителя проекта по project_work_id"""
        try:
            logger.debug(
                f"Получение project_leader ID для project_work_id: {project_work_id}",
                extra={"login": "database"},
            )

            with self.session_scope() as session:
                project_work = (
                    session.query(self.model)
                    .options(joinedload(self.model.projects))
                    .filter(self.model.project_work_id == project_work_id)
                    .first()
                )

                if not project_work or not project_work.projects:
                    logger.warning(
                        f"ProjectWork с ID {project_work_id} или его проект не найден",
                        extra={"login": "database"},
                    )
                    return None

                project_leader = project_work.projects.project_leader
                if not project_leader:
                    logger.warning(
                        f"У проекта ProjectWork {project_work_id} нет руководителя",
                        extra={"login": "database"},
                    )
                    return None

                logger.info(
                    f"Найден project_leader ID {project_leader} для project_work_id {
                        project_work_id
                    }",
                    extra={"login": "database"},
                )
                return str(project_leader)  # Приводим UUID к строке

        except Exception as e:
            logger.error(
                f"Ошибка при получении project_leader ID: {e}",
                extra={"login": "database"},
            )
            raise
