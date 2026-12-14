import logging
import re

from sqlalchemy.orm import joinedload
from sqlalchemy import func, select
from app.database.models import (
    MeasurementUnits,
    ShiftStandards,
    WorkCategories,
    WorkPrices,
    Works,
)
# Предполагается, что BaseDBManager в другом файле
from app.database.managers.abstract_manager import BaseDBManager

logger = logging.getLogger('ok_service')


class WorksManager(BaseDBManager):

    @property
    def model(self):
        return Works

    def _filtered_query(self, session, conditions, filters):
        # Base filters: UUID/category exact, name ILIKE, deleted exact.
        return super()._filtered_query(session, conditions, filters).options(
            joinedload(self.model.work_category),
            joinedload(self.model.work_price),
        )

    def _sort_column(self, sort_by):
        # Scalar subqueries, not joins: one row per work, COUNT unchanged.
        # NULL (no category / no price) is last in ASC, first in DESC (PostgreSQL).
        if sort_by == "category":
            return (
                select(WorkCategories.name)
                .where(WorkCategories.work_category_id == Works.category)
                .scalar_subquery()
            )
        grade = re.fullmatch(r"price([0-4])", sort_by or "")
        if grade:
            # MIN: (work, category) is not unique in work_prices.
            return (
                select(func.min(WorkPrices.price))
                .where(
                    WorkPrices.work == Works.work_id,
                    WorkPrices.category == int(grade[1]),
                    WorkPrices.deleted.is_(False),
                )
                .scalar_subquery()
            )
        return super()._sort_column(sort_by)


class WorkPricesManager(BaseDBManager):

    @property
    def model(self):
        return WorkPrices


class WorkCategoriesManager(BaseDBManager):

    @property
    def model(self):
        return WorkCategories

    def update_work_category(self, record_id, *, name, deleted, parent_id):
        """Write all mutable fields, including ``parent_id = None`` (move to root)."""
        with self.session_scope() as session:
            record = (
                session.query(self.model)
                .filter(self.model.work_category_id == record_id)
                .first()
            )
            if record is None:
                return None
            record.name = name
            record.deleted = deleted
            record.parent_id = parent_id
            session.flush()
            return record.to_dict()

    def get_lineage_ids(self, work_category_id):
        """Return the category id and all ancestor ids in one recursive query.

        ``UNION`` (not ``UNION ALL``) discards repeated rows, so the query
        terminates even if the stored tree already contains a cycle.
        """
        table = WorkCategories.__table__
        lineage = (
            select(table.c.work_category_id, table.c.parent_id)
            .where(table.c.work_category_id == work_category_id)
            .cte("work_category_lineage", recursive=True)
        )
        parent = table.alias("parent_category")
        lineage = lineage.union(
            select(parent.c.work_category_id, parent.c.parent_id).where(
                parent.c.work_category_id == lineage.c.parent_id
            )
        )
        with self.session_scope() as session:
            return list(
                session.execute(select(lineage.c.work_category_id)).scalars().all()
            )


class MeasurementUnitsManager(BaseDBManager):

    @property
    def model(self):
        return MeasurementUnits


class ShiftStandardsManager(BaseDBManager):

    @property
    def model(self):
        return ShiftStandards

    def update_shift_standard(
        self, record_id, *, category, standard, notification_text,
        production_rate_rub, penalty_rate_percent,
    ):
        with self.session_scope() as session:
            record = (
                session.query(self.model)
                .filter(self.model.shift_standard_id == record_id)
                .first()
            )
            if record is None:
                return None
            record.category = category
            record.standard = standard
            record.production_rate_rub = production_rate_rub
            record.penalty_rate_percent = penalty_rate_percent
            record.notification_text = notification_text
            session.flush()
            return record.to_dict()
