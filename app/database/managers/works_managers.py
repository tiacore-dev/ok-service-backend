import logging
import re
from decimal import Decimal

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
from app.domain.work_prices import WorkPriceConflictError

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
            # shortcut: MIN orders duplicates for display only, never a payroll price
            # (docs/work-price-consistency.md); revisit after the unique index.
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


DUPLICATE_WORK_PRICE_MESSAGE = "Active work price already exists for this work and category"


def lock_works(session, work_ids):
    """Serialize price writes per parent work, always in UUID order (no deadlocks).

    FOR NO KEY UPDATE: blocks other price writers of the work, not FK inserts
    of shift details (KEY SHARE).
    """
    for work_id in sorted({work_id for work_id in work_ids if work_id is not None}):
        session.query(Works.work_id).filter(Works.work_id == work_id).with_for_update(
            key_share=True
        ).scalar()


class WorkPricesManager(BaseDBManager):

    @property
    def model(self):
        return WorkPrices

    @staticmethod
    def _active_prices(session, work, category, exclude_id=None):
        query = session.query(WorkPrices.price).filter(
            WorkPrices.work == work,
            WorkPrices.category == category,
            WorkPrices.deleted.is_(False),
        )
        if exclude_id is not None:
            query = query.filter(WorkPrices.work_price_id != exclude_id)
        return {Decimal(price) for (price,) in query}

    def add_unique(self, **payload):
        """Insert a price; 409 if the (work, category) already has an active one."""
        with self.session_scope() as session:
            lock_works(session, [payload["work"]])
            if not payload.get("deleted") and self._active_prices(
                session, payload["work"], payload["category"]
            ):
                raise WorkPriceConflictError(DUPLICATE_WORK_PRICE_MESSAGE)
            record = WorkPrices(**payload)
            session.add(record)
            session.flush()
            return record.to_dict()

    def update_unique(self, record_id, *, work, category, price, deleted):
        """Update a price unless it adds an active row or a new amount to a pair.

        Existing duplicates stay editable: changing their amount to one already
        in the pair, deactivating or moving them to a free pair is allowed.
        """
        with self.session_scope() as session:
            seen_work = (
                session.query(WorkPrices.work)
                .filter(WorkPrices.work_price_id == record_id)
                .scalar()
            )
            lock_works(session, [seen_work, work])
            record = (
                session.query(WorkPrices)
                .filter(WorkPrices.work_price_id == record_id)
                .with_for_update()
                .first()
            )
            if record is None:
                return None
            if record.work != seen_work:
                raise WorkPriceConflictError("Work price was changed concurrently, retry")
            if not deleted and work is not None:
                others = self._active_prices(session, work, category, record_id)
                joins = (record.work, record.category, record.deleted) != (
                    work,
                    category,
                    False,
                )
                if others and joins:
                    raise WorkPriceConflictError(DUPLICATE_WORK_PRICE_MESSAGE)
                if len(others | {Decimal(price)}) > len(others | {record.price}):
                    raise WorkPriceConflictError(
                        "Price change would add a conflicting amount "
                        "to duplicate active prices of this work and category"
                    )
            record.work = work
            record.category = category
            record.price = price
            record.deleted = deleted
            session.flush()
            return record.to_dict()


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
