"""Allowance catalog, specification availability and shift snapshots."""

from __future__ import annotations

from collections.abc import Collection, Iterable
from decimal import Decimal
from typing import Any, cast
from uuid import UUID

from sqlalchemy import and_, delete, exists, func, select
from sqlalchemy.exc import IntegrityError

from app.database.managers.abstract_manager import BaseDBManager
from app.database.models import (
    Allowances,
    ProjectAllowances,
    Projects,
    ShiftReportAllowances,
    ShiftReportDetails,
    ShiftReports,
)
from app.database.time_utils import utc_epoch_milliseconds
from app.domain.allowances import (
    FIXED,
    PERCENTAGE,
    AllowanceConflictError,
    AllowanceNotFoundError,
    AllowanceUnavailableError,
    LegacyModifierConflictError,
    fixed_amount,
    legacy_percentages,
    validate_allowance,
)


class AllowancesManager(BaseDBManager):
    @property
    def model(self):
        return Allowances

    # Catalog

    def add_allowance(self, **values) -> dict[str, Any]:
        with self.session_scope() as session:
            record = Allowances(**values)
            session.add(record)
            try:
                with session.begin_nested():
                    session.flush()
            except IntegrityError as error:
                raise AllowanceConflictError("Allowance name already exists") from error
            return record.to_dict()

    def update_allowance(self, allowance_id: UUID, **values) -> dict[str, Any] | None:
        with self.session_scope() as session:
            # Waits for shift transactions holding FOR SHARE on this row, so a
            # shift never stores a rate that was replaced before its commit.
            record = session.get(Allowances, allowance_id, with_for_update=True)
            if record is None:
                return None
            for field, value in values.items():
                if value is not None:
                    setattr(record, field, value)
            # Checked on the locked row: type and value may come from different edits.
            validate_allowance(record.type, Decimal(record.value))
            record.updated_at = utc_epoch_milliseconds()
            try:
                with session.begin_nested():
                    session.flush()
            except IntegrityError as error:
                raise AllowanceConflictError("Allowance name already exists") from error
            return record.to_dict()

    def list_allowances(
        self,
        *,
        offset: int = 0,
        limit: int | None = None,
        name: str | None = None,
        type: str | None = None,
        is_active: bool | None = None,
        project_id: UUID | None = None,
    ) -> list[dict[str, Any]]:
        with self.session_scope() as session:
            query = select(Allowances)
            if name:
                query = query.where(Allowances.name.ilike(f"%{name}%"))
            if type is not None:
                query = query.where(Allowances.type == type)
            if is_active is not None:
                query = query.where(Allowances.is_active.is_(is_active))
            if project_id is not None:
                query = query.join(
                    ProjectAllowances,
                    and_(
                        ProjectAllowances.allowance_id == Allowances.allowance_id,
                        ProjectAllowances.project_id == project_id,
                    ),
                )
            query = query.order_by(Allowances.name).offset(offset).limit(limit)
            return [record.to_dict() for record in session.scalars(query)]

    def set_project_allowances(
        self, project_id: UUID, allowance_ids: Collection[UUID], created_by: UUID
    ) -> list[UUID]:
        """Replace the allowances available for new shifts of the specification."""
        with self.session_scope() as session:
            # Serializes concurrent replacements of the same specification.
            if session.get(Projects, project_id, with_for_update=True) is None:
                raise AllowanceNotFoundError("Project not found")
            wanted = set(allowance_ids)
            known = set(
                session.scalars(
                    select(Allowances.allowance_id).where(
                        Allowances.allowance_id.in_(wanted)
                    )
                )
            )
            if wanted - known:
                raise AllowanceNotFoundError(
                    "Allowances not found: "
                    + ", ".join(sorted(str(item) for item in wanted - known))
                )
            current = set(
                session.scalars(
                    select(ProjectAllowances.allowance_id).where(
                        ProjectAllowances.project_id == project_id
                    )
                )
            )
            session.execute(
                delete(ProjectAllowances).where(
                    ProjectAllowances.project_id == project_id,
                    ProjectAllowances.allowance_id.in_(current - wanted),
                )
            )
            session.add_all(
                ProjectAllowances(
                    project_id=project_id, allowance_id=item, created_by=created_by
                )
                for item in wanted - current
            )
            session.flush()
            return sorted(wanted, key=str)

    # Shift application: shared by single, bulk and edit (and OK-162 periods).

    @staticmethod
    def _lock_available(session, project_id: UUID, allowance_ids: Collection[UUID]) -> list[Allowances]:
        """Active catalog rows explicitly available on the specification.

        FOR SHARE on the allowance and availability rows: a concurrent rate
        edit, archival or availability removal waits for this transaction (or
        commits first and is seen here), so the check and snapshot never go stale.
        """
        wanted = sorted(set(allowance_ids), key=str)
        if not wanted:
            return []
        rows = session.scalars(
            select(Allowances)
            .join(
                ProjectAllowances,
                and_(
                    ProjectAllowances.allowance_id == Allowances.allowance_id,
                    ProjectAllowances.project_id == project_id,
                ),
            )
            .where(Allowances.allowance_id.in_(wanted), Allowances.is_active.is_(True))
            .order_by(Allowances.allowance_id)
            .with_for_update(read=True)
        ).all()
        missing = set(wanted) - {row.allowance_id for row in rows}
        if missing:
            raise AllowanceUnavailableError(missing)
        return list(rows)

    @staticmethod
    def _snapshot(session, shift: ShiftReports, rows: Iterable[Allowances], created_by: UUID) -> None:
        session.add_all(
            ShiftReportAllowances(
                shift_report_id=shift.shift_report_id,
                allowance_id=row.allowance_id,
                name=row.name,
                type=row.type,
                value=row.value,
                # value is NOT NULL numeric and type a CHECKed string: legacy Column typing.
                amount=fixed_amount(cast(Decimal, row.value))
                if cast(str, row.type) == FIXED
                else None,
                created_by=created_by,
            )
            for row in rows
        )
        session.flush()

    @classmethod
    def apply_to_shift(
        cls, session, shift: ShiftReports, allowance_ids: Iterable[UUID], created_by: UUID
    ) -> None:
        """Snapshot the current catalog rows of new allowances onto the shift."""
        wanted = set(allowance_ids)
        if not wanted:
            return
        if bool(shift.night_shift) or bool(shift.extreme_conditions):
            raise LegacyModifierConflictError()
        cls._snapshot(
            session, shift, cls._lock_available(session, cast(UUID, shift.project), wanted),
            created_by,
        )

    @classmethod
    def replace_on_shift(
        cls,
        session,
        shift: ShiftReports,
        allowance_ids: Iterable[UUID] | None,
        created_by: UUID,
        *,
        moved: bool = False,
    ) -> bool:
        """Set the shift selection; kept allowances keep their saved snapshot.

        ``None`` keeps the current selection. ``moved``: the shift's
        specification changed, so the whole resulting selection, kept
        allowances included, must be available on ``shift.project``
        (the destination); otherwise only newly added ones are checked.
        Returns whether the selection changed. The caller holds the shift lock.
        """
        current = set(
            session.scalars(
                select(ShiftReportAllowances.allowance_id).where(
                    ShiftReportAllowances.shift_report_id == shift.shift_report_id
                )
            )
        )
        wanted = current if allowance_ids is None else set(allowance_ids)
        if moved:
            cls._lock_available(session, cast(UUID, shift.project), wanted)
        if wanted == current:
            return False
        session.execute(
            delete(ShiftReportAllowances).where(
                ShiftReportAllowances.shift_report_id == shift.shift_report_id,
                ShiftReportAllowances.allowance_id.in_(current - wanted),
            )
        )
        cls.apply_to_shift(session, shift, wanted - current, created_by)
        return True

    @staticmethod
    def has_allowances(session, shift_report_id: UUID) -> bool:
        return bool(
            session.scalar(
                select(
                    exists().where(
                        ShiftReportAllowances.shift_report_id == shift_report_id
                    )
                )
            )
        )

    @staticmethod
    def allowance_percentages(session, shift_report_id: UUID) -> list[Decimal]:
        return list(
            session.scalars(
                select(ShiftReportAllowances.value).where(
                    ShiftReportAllowances.shift_report_id == shift_report_id,
                    ShiftReportAllowances.type == PERCENTAGE,
                )
            )
        )

    @classmethod
    def shift_percentages(cls, session, shift: ShiftReports) -> list[Decimal]:
        """Percentages that price every work line of the shift."""
        return legacy_percentages(
            bool(shift.night_shift), bool(shift.extreme_conditions)
        ) + cls.allowance_percentages(session, cast(UUID, shift.shift_report_id))

    def list_for_shifts(
        self, shift_report_ids: Collection[UUID]
    ) -> dict[UUID, list[dict[str, Any]]]:
        result: dict[UUID, list[dict[str, Any]]] = {item: [] for item in shift_report_ids}
        if not result:
            return result
        with self.session_scope() as session:
            for row in session.scalars(
                select(ShiftReportAllowances)
                .where(ShiftReportAllowances.shift_report_id.in_(result))
                .order_by(ShiftReportAllowances.name)
            ):
                result[row.shift_report_id].append(row.to_dict())
        return result

    @staticmethod
    def _fixed_sums(session, group_by, *where) -> dict[UUID, Decimal]:
        """Fixed allowance money of shifts that have work lines, by ``group_by``.

        SQL twin of ``shift_fixed_total``: every payroll total reads it here.
        """
        rows = session.execute(
            select(group_by, func.sum(ShiftReportAllowances.amount))
            .join(
                ShiftReports,
                ShiftReports.shift_report_id == ShiftReportAllowances.shift_report_id,
            )
            .where(
                ShiftReportAllowances.amount.is_not(None),
                exists().where(
                    ShiftReportDetails.shift_report == ShiftReports.shift_report_id
                ),
                *where,
            )
            .group_by(group_by)
        ).all()
        return {UUID(str(key)): total or Decimal(0) for key, total in rows}

    def fixed_allowance_sums(self, project_ids: Collection[UUID]) -> dict[UUID, float]:
        """Per project, signed and not deleted shifts only, like the work statistics."""
        if not project_ids:
            return {}
        with self.session_scope() as session:
            sums = self._fixed_sums(
                session,
                ShiftReports.project,
                ShiftReports.project.in_(project_ids),
                ShiftReports.signed.is_(True),
                ShiftReports.deleted.is_(False),
            )
        return {key: float(value) for key, value in sums.items()}

    def fixed_sums_for_shifts(self, shift_report_ids: Collection[UUID]) -> dict[UUID, Decimal]:
        if not shift_report_ids:
            return {}
        with self.session_scope() as session:
            return self._fixed_sums(
                session,
                ShiftReports.shift_report_id,
                ShiftReports.shift_report_id.in_(shift_report_ids),
            )
