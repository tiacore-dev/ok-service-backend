"""Allowance catalog, specification availability and shift snapshots."""

from __future__ import annotations

from collections.abc import Collection, Iterable
from decimal import Decimal
from typing import Any, cast
from uuid import UUID

from sqlalchemy import delete, exists, func, or_, select
from sqlalchemy.exc import IntegrityError

from app.database.managers.abstract_manager import BaseDBManager
from app.database.models import (
    Allowances,
    EmployeeAllowances,
    ProjectAllowances,
    Projects,
    ShiftReportAllowances,
    ShiftReportDetails,
    ShiftReports,
    Users,
)
from app.database.time_utils import utc_epoch_milliseconds
from app.domain.allowances import (
    AUTOMATIC,
    FIXED,
    MANUAL,
    PERCENTAGE,
    AllowanceConflictError,
    AllowanceNotFoundError,
    AllowanceUnavailableError,
    AutomaticAllowanceLegacyConflictError,
    LegacyModifierConflictError,
    fixed_amount,
    legacy_percentages,
    percentage_amount,
    validate_allowance,
    validate_period,
)
from app.use_cases.template_generation.build_data import (  # same business day as leaves
    day_of,
    period_bounds,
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
        available_for_project_id: UUID | None = None,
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
                # Explicit links only: the link editor saves this list back.
                query = query.where(self._linked(project_id))
            if available_for_project_id is not None:
                # Same rule as shift validation (_available_rows): archived is never offered.
                query = query.where(
                    Allowances.is_active.is_(True),
                    self._on_project(available_for_project_id),
                )
            query = query.order_by(Allowances.name).offset(offset).limit(limit)
            return [record.to_dict() for record in session.scalars(query)]

    def get_project_leader_id(self, project_id: UUID) -> UUID | None:
        with self.session_scope() as session:
            return session.scalar(
                select(Projects.project_leader).where(Projects.project_id == project_id)
            )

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

    @staticmethod
    def _linked(project_id: UUID):
        return exists().where(
            ProjectAllowances.allowance_id == Allowances.allowance_id,
            ProjectAllowances.project_id == project_id,
        )

    @classmethod
    def _on_project(cls, project_id: UUID):
        """OK-182: offered on the specification: default or explicitly linked.

        The single availability predicate: the ``available_for_project_id``
        filter and every shift check use it. EXISTS, so a linked default is one
        row, not two.
        """
        return or_(Allowances.is_default.is_(True), cls._linked(project_id))

    # Shift application: shared by single, bulk and edit (and OK-162 periods).

    @classmethod
    def _available_rows(
        cls, session, project_id: UUID, allowance_ids: Collection[UUID]
    ) -> list[Allowances]:
        """Active catalog rows available on the specification (``_on_project``).

        FOR SHARE on the availability rows first, then on the allowance rows: a
        concurrent rate edit, archival, ``is_default`` change or availability
        removal waits for this transaction (or commits first and is seen here),
        so the check and snapshot never go stale.
        """
        wanted = sorted(set(allowance_ids), key=str)
        if not wanted:
            return []
        session.execute(
            select(ProjectAllowances.allowance_id)
            .where(
                ProjectAllowances.project_id == project_id,
                ProjectAllowances.allowance_id.in_(wanted),
            )
            .order_by(ProjectAllowances.allowance_id)
            .with_for_update(read=True)
        )
        return list(
            session.scalars(
                select(Allowances)
                .where(
                    Allowances.allowance_id.in_(wanted),
                    Allowances.is_active.is_(True),
                    cls._on_project(project_id),
                )
                .order_by(Allowances.allowance_id)
                .with_for_update(read=True, of=Allowances)
            ).all()
        )

    @classmethod
    def _lock_available(
        cls, session, project_id: UUID, allowance_ids: Collection[UUID]
    ) -> list[Allowances]:
        rows = cls._available_rows(session, project_id, allowance_ids)
        missing = set(allowance_ids) - {cast(UUID, row.allowance_id) for row in rows}
        if missing:
            raise AllowanceUnavailableError(missing)
        return rows

    @classmethod
    def automatic_allowance_ids(cls, session, shift: ShiftReports) -> set[UUID]:
        """OK-162: allowances assigned to the shift employee for the shift business day.

        Skips (never fails on) cancelled periods, periods not covering the day,
        archived allowances and ones not available on the shift specification.
        The caller holds the employee row FOR SHARE, which every assignment
        write takes FOR NO KEY UPDATE first: the set cannot change before commit.
        """
        day = day_of(cast(int, shift.date))
        day_start, next_day_start = period_bounds(day, day)
        candidates = set(
            session.scalars(
                select(EmployeeAllowances.allowance_id).where(
                    EmployeeAllowances.user_id == shift.user,
                    EmployeeAllowances.cancelled.is_(False),
                    EmployeeAllowances.start_date < next_day_start,
                    EmployeeAllowances.end_date >= day_start,
                )
            )
        )
        return {
            cast(UUID, row.allowance_id)
            for row in cls._available_rows(session, cast(UUID, shift.project), candidates)
        }

    @staticmethod
    def _snapshot(
        session,
        shift: ShiftReports,
        rows: Iterable[Allowances],
        created_by: UUID,
        automatic: Collection[UUID] = (),
    ) -> None:
        base = AllowancesManager.base_payroll(session, cast(UUID, shift.shift_report_id))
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
                else percentage_amount(base, cast(Decimal, row.value)),
                source=AUTOMATIC if row.allowance_id in automatic else MANUAL,
                created_by=created_by,
            )
            for row in rows
        )
        session.flush()

    @classmethod
    def apply_to_shift(
        cls,
        session,
        shift: ShiftReports,
        allowance_ids: Iterable[UUID],
        created_by: UUID,
        automatic: Collection[UUID] = (),
    ) -> None:
        """Snapshot the current catalog rows of new allowances onto the shift.

        ``allowance_ids`` (manual) are checked strictly; ``automatic`` ones were
        already filtered by ``automatic_allowance_ids``. One snapshot per
        allowance: an id in both is stored once, as manual.
        """
        manual = set(allowance_ids)
        automatic = set(automatic) - manual
        if not manual and not automatic:
            return
        if bool(shift.night_shift) or bool(shift.extreme_conditions):
            if manual:
                raise LegacyModifierConflictError()
            raise AutomaticAllowanceLegacyConflictError(automatic)
        cls._snapshot(
            session,
            shift,
            cls._lock_available(session, cast(UUID, shift.project), manual | automatic),
            created_by,
            automatic,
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

    # Employee allowance periods (OK-162)

    @staticmethod
    def _lock_employee(session, user_id: UUID) -> bool:
        """FOR NO KEY UPDATE on the employee: waits for in-flight shift creation
        (FOR SHARE on the same row), so a shift never sees a half-changed set.
        Taken first and only once per transaction: no lock upgrade."""
        deleted = session.scalar(
            select(Users.deleted)
            .where(Users.user_id == user_id)
            .with_for_update(key_share=True)
        )
        if deleted is None:
            raise AllowanceNotFoundError("Employee not found")
        return bool(deleted)

    @staticmethod
    def _assignment_dict(
        record: EmployeeAllowances, allowance: Allowances, user_name: str
    ) -> dict[str, Any]:
        return {
            "employee_allowance_id": record.employee_allowance_id,
            "user_id": record.user_id,
            "user_name": user_name,
            "allowance_id": record.allowance_id,
            "start_date": record.start_date,
            "end_date": record.end_date,
            "cancelled": record.cancelled,
            "cancelled_at": record.cancelled_at,
            "cancelled_by": record.cancelled_by,
            "created_at": record.created_at,
            "created_by": record.created_by,
            "updated_at": record.updated_at,
            "updated_by": record.updated_by,
            "allowance": allowance.to_dict(),
        }

    def _view(self, session, employee_allowance_id: UUID) -> dict[str, Any] | None:
        rows = self._select_assignments(
            session,
            select(EmployeeAllowances, Allowances, Users.name).where(
                EmployeeAllowances.employee_allowance_id == employee_allowance_id
            ),
        )
        return rows[0] if rows else None

    def _select_assignments(self, session, query) -> list[dict[str, Any]]:
        query = query.join(
            Allowances, Allowances.allowance_id == EmployeeAllowances.allowance_id
        ).join(Users, Users.user_id == EmployeeAllowances.user_id)
        return [self._assignment_dict(*row) for row in session.execute(query).all()]

    def add_employee_allowance(
        self, *, user_id: UUID, allowance_id: UUID, created_by: UUID, **values
    ) -> dict[str, Any]:
        with self.session_scope() as session:
            if self._lock_employee(session, user_id):
                raise AllowanceConflictError(f"Employee is deleted: {user_id}")
            # FOR SHARE: archival waits for this commit or is seen here.
            allowance = session.get(Allowances, allowance_id, with_for_update={"read": True})
            if allowance is None:
                raise AllowanceNotFoundError("Allowance not found")
            if not allowance.is_active:
                raise AllowanceConflictError(f"Allowance is archived: {allowance_id}")
            record = EmployeeAllowances(
                user_id=user_id, allowance_id=allowance_id, created_by=created_by, **values
            )
            session.add(record)
            session.flush()
            return cast(
                dict[str, Any],
                self._view(session, cast(UUID, record.employee_allowance_id)),
            )

    def get_employee_allowance(self, employee_allowance_id: UUID) -> dict[str, Any] | None:
        with self.session_scope() as session:
            return self._view(session, employee_allowance_id)

    # Any: the locked ORM row; legacy Column typing does not allow plain assignments.
    def _lock_assignment(self, session, employee_allowance_id: UUID) -> Any:
        user_id = session.scalar(
            select(EmployeeAllowances.user_id).where(
                EmployeeAllowances.employee_allowance_id == employee_allowance_id
            )
        )
        if user_id is None:
            raise AllowanceNotFoundError("Employee allowance not found")
        # user_id never changes, so locking it before the row keeps one lock order.
        self._lock_employee(session, user_id)
        return session.get(EmployeeAllowances, employee_allowance_id, with_for_update=True)

    def update_employee_allowance_period(
        self,
        employee_allowance_id: UUID,
        *,
        updated_by: UUID,
        start_date: int | None = None,
        end_date: int | None = None,
    ) -> dict[str, Any]:
        """New period for future shifts only; applied snapshots never change."""
        with self.session_scope() as session:
            record = self._lock_assignment(session, employee_allowance_id)
            if record.cancelled:
                raise AllowanceConflictError("Employee allowance is cancelled")
            start = record.start_date if start_date is None else start_date
            end = record.end_date if end_date is None else end_date
            # Checked on the locked row: the other boundary may come from it.
            validate_period(start, end)
            record.start_date, record.end_date = start, end
            record.updated_at = utc_epoch_milliseconds()
            record.updated_by = updated_by
            session.flush()
            return cast(dict[str, Any], self._view(session, employee_allowance_id))

    def cancel_employee_allowance(
        self, employee_allowance_id: UUID, cancelled_by: UUID
    ) -> dict[str, Any]:
        """Idempotent: cancelling again keeps the first cancellation metadata."""
        with self.session_scope() as session:
            record = self._lock_assignment(session, employee_allowance_id)
            if not record.cancelled:
                now = utc_epoch_milliseconds()
                record.cancelled = True
                record.cancelled_at = record.updated_at = now
                record.cancelled_by = record.updated_by = cancelled_by
                session.flush()
            return cast(dict[str, Any], self._view(session, employee_allowance_id))

    def list_employee_allowances(
        self,
        *,
        offset: int = 0,
        limit: int | None = None,
        user_id: UUID | None = None,
        allowance_id: UUID | None = None,
        cancelled: bool | None = None,
        date_from: int | None = None,
        date_to: int | None = None,
    ) -> list[dict[str, Any]]:
        query = select(EmployeeAllowances, Allowances, Users.name)
        if user_id is not None:
            query = query.where(EmployeeAllowances.user_id == user_id)
        if allowance_id is not None:
            query = query.where(EmployeeAllowances.allowance_id == allowance_id)
        if cancelled is not None:
            query = query.where(EmployeeAllowances.cancelled.is_(cancelled))
        # Overlap with [date_from, date_to], as the leaves list filters.
        if date_from is not None:
            query = query.where(EmployeeAllowances.end_date >= date_from)
        if date_to is not None:
            query = query.where(EmployeeAllowances.start_date <= date_to)
        query = (
            query.order_by(
                EmployeeAllowances.start_date.desc(),
                EmployeeAllowances.employee_allowance_id,
            )
            .offset(offset)
            .limit(limit)
        )
        with self.session_scope() as session:
            return self._select_assignments(session, query)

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
    def base_payroll(session, shift_report_id: UUID) -> Decimal:
        """Sum of the shift's work lines: the base of its percentage allowances."""
        return Decimal(
            session.scalar(
                select(func.coalesce(func.sum(ShiftReportDetails.summ), 0)).where(
                    ShiftReportDetails.shift_report == shift_report_id
                )
            )
        )

    @staticmethod
    def shift_percentages(shift: ShiftReports) -> list[Decimal]:
        """Percentages priced into every work line: legacy flags only."""
        return legacy_percentages(bool(shift.night_shift), bool(shift.extreme_conditions))

    @classmethod
    def reprice_percentages(cls, session, shift_report_id: UUID) -> None:
        """Recompute percentage amounts from the current base and the stored rates.

        Call after any change of the shift's work lines, in the same
        transaction and under the shift lock.
        """
        rows = session.scalars(
            select(ShiftReportAllowances).where(
                ShiftReportAllowances.shift_report_id == shift_report_id,
                ShiftReportAllowances.type == PERCENTAGE,
            )
        ).all()
        if not rows:
            return
        base = cls.base_payroll(session, shift_report_id)
        for row in rows:
            row.amount = percentage_amount(base, cast(Decimal, row.value))
        session.flush()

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
    def _sums(session, keys, *where) -> dict[Any, dict[str, Decimal]]:
        """Payroll parts of the selected shifts grouped by ``keys``.

        ``base`` = sum of work lines; ``percentage``/``fixed`` = snapshot
        amounts of shifts that have work lines (SQL twin of
        ``shift_allowance_sums``). Two separate aggregates, so neither the
        lines nor the snapshots are multiplied by a join.
        """
        result: dict[Any, dict[str, Decimal]] = {}

        def part(row) -> dict[str, Decimal]:
            key = row[0] if len(keys) == 1 else tuple(row[: len(keys)])
            return result.setdefault(
                key,
                {"base": Decimal(0), "percentage": Decimal(0), "fixed": Decimal(0)},
            )

        for row in session.execute(
            select(*keys, func.sum(ShiftReportDetails.summ))
            .join(ShiftReports, ShiftReports.shift_report_id == ShiftReportDetails.shift_report)
            .where(*where)
            .group_by(*keys)
        ).all():
            part(row)["base"] = row[-1] or Decimal(0)
        for row in session.execute(
            select(*keys, ShiftReportAllowances.type, func.sum(ShiftReportAllowances.amount))
            .join(
                ShiftReports,
                ShiftReports.shift_report_id == ShiftReportAllowances.shift_report_id,
            )
            .where(
                exists().where(
                    ShiftReportDetails.shift_report == ShiftReports.shift_report_id
                ),
                *where,
            )
            .group_by(*keys, ShiftReportAllowances.type)
        ).all():
            part(row)[FIXED if row[-2] == FIXED else PERCENTAGE] = row[-1] or Decimal(0)
        return result

    @staticmethod
    def _counted(project_ids: Collection[UUID]) -> tuple:
        """Signed and not deleted shifts of the projects, like the work statistics."""
        return (
            ShiftReports.project.in_(project_ids),
            ShiftReports.signed.is_(True),
            ShiftReports.deleted.is_(False),
        )

    def payroll_sums(self, project_ids: Collection[UUID]) -> dict[UUID, dict[str, Decimal]]:
        """Per project: base, percentage and fixed payroll of counted shifts."""
        if not project_ids:
            return {}
        with self.session_scope() as session:
            sums = self._sums(session, (ShiftReports.project,), *self._counted(project_ids))
        return {UUID(str(key)): value for key, value in sums.items()}

    def payroll_sums_by_day(
        self, project_ids: Collection[UUID], *where
    ) -> dict[tuple[UUID, int], dict[str, Decimal]]:
        """Per (project, shift date): for the monthly project leader statistics."""
        if not project_ids:
            return {}
        with self.session_scope() as session:
            return self._sums(
                session,
                (ShiftReports.project, ShiftReports.date),
                *self._counted(project_ids),
                *where,
            )

    def allowance_sums_for_shifts(
        self, shift_report_ids: Collection[UUID]
    ) -> dict[UUID, dict[str, Decimal]]:
        """Per shift, without status filters: callers apply their own."""
        if not shift_report_ids:
            return {}
        with self.session_scope() as session:
            sums = self._sums(
                session,
                (ShiftReports.shift_report_id,),
                ShiftReports.shift_report_id.in_(shift_report_ids),
            )
        return {UUID(str(key)): value for key, value in sums.items()}
