from __future__ import annotations

import logging
from collections.abc import Collection
from dataclasses import dataclass, field
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from app.adapters._typing import normalize_result
from app.adapters.report_comments.cleanup import (
    cleanup_after_parent_delete,
    comment_attachment_cleanup,
)
from app.adapters.statistics import ProjectMaterialStatistics, ProjectWorkStatistics
from app.database import db_globals
from app.database.managers.allowances_manager import AllowancesManager
from app.database.managers.projects_managers import ProjectsManager
from app.database.managers.shift_reports_managers import (
    ShiftReportsDetailsManager,
    ShiftReportsManager,
)
from app.database.models import ShiftReportCreateRequests, ShiftReports
from app.domain.shift_reports import (
    ShiftReport,
    ShiftReportConflictError,
    ShiftReportDetail,
)
from app.use_cases.shift_reports.dto import (
    CreateShiftReportCommand,
    CreateShiftReportDetailPayload,
    ImportedShiftWork,
    ImportShiftReportCommand,
    ShiftReportIdempotency,
    UpdateShiftReportCommand,
    UpdateShiftReportDetailCommand,
)
from app.use_cases.shift_reports.ports import ShiftReportRepository

from .mappers import (
    shift_report_detail_dict_to_entity,
    shift_report_dict_to_entity,
)
from .work_availability import SQLAlchemyShiftWorkAvailabilityReader

logger = logging.getLogger("ok_service")


@dataclass(slots=True)
class SQLAlchemyShiftReportRepository(ShiftReportRepository):
    reports_manager: ShiftReportsManager = field(default_factory=ShiftReportsManager)
    details_manager: ShiftReportsDetailsManager = field(
        default_factory=ShiftReportsDetailsManager
    )
    projects_manager: ProjectsManager = field(default_factory=ProjectsManager)
    statistics: ProjectWorkStatistics | None = None
    material_statistics: ProjectMaterialStatistics | None = None
    availability: SQLAlchemyShiftWorkAvailabilityReader = field(
        default_factory=SQLAlchemyShiftWorkAvailabilityReader
    )

    def get_shift_report_performer_category(
        self, shift_report_id: UUID
    ) -> int | None:
        return self.availability.get_shift_report_performer_category(shift_report_id)

    def get_user_categories(self, user_ids: Collection[UUID]) -> dict[UUID, int]:
        return self.availability.get_user_categories(user_ids)

    def get_unavailable_work_ids(
        self, work_ids: Collection[UUID], category: int
    ) -> set[UUID]:
        return self.availability.get_unavailable_work_ids(work_ids, category)

    def _recalculate(self, *project_ids: UUID | None) -> None:
        if self.statistics is not None:
            self.statistics.recalculate_many(
                {project_id for project_id in project_ids if project_id is not None}
            )
        if self.material_statistics is not None:
            self.material_statistics.recalculate_many(
                {project_id for project_id in project_ids if project_id is not None}
            )

    def create_shift_report(self, command: CreateShiftReportCommand) -> ShiftReport:
        payload = {
            "user": command.user,
            "date": command.date,
            "date_start": command.date_start,
            "date_end": command.date_end,
            "project": command.project,
            "lng_start": command.lng_start,
            "ltd_start": command.ltd_start,
            "lng_end": command.lng_end,
            "ltd_end": command.ltd_end,
            "distance_start": command.distance_start,
            "distance_end": command.distance_end,
            "signed": command.signed,
            "night_shift": command.night_shift,
            "extreme_conditions": command.extreme_conditions,
            "short_shift": (
                command.short_shift if command.short_shift is not None else False
            ),
            "comment": command.comment,
            "details": [
                {
                    "project_work": item.project_work,
                    "work": item.work,
                    "quantity": item.quantity,
                }
                for item in (command.details or [])
            ],
            "places": list(command.places),
            "allowances": list(command.allowances),
            "excluded_allowances": list(command.excluded_allowances),
        }
        created = self.reports_manager.add_shift_report_with_details(
            payload, created_by=command.created_by or command.user
        )
        record = normalize_result(created)
        if record is None:
            raise ValueError("Shift report creation did not return a record")
        entity = shift_report_dict_to_entity(record)
        self._recalculate(entity.project)
        return entity

    def create_shift_reports(
        self,
        commands: list[CreateShiftReportCommand],
        idempotency: ShiftReportIdempotency | None = None,
    ) -> list[UUID]:
        with self.reports_manager.session_scope() as session:
            ids = (
                self._claim_idempotency_key(session, idempotency)
                if idempotency is not None
                else None
            )
            if ids is None:
                repository = SQLAlchemyShiftReportRepository(
                    reports_manager=ShiftReportsManager(session=session)
                )
                ids = [
                    repository.create_shift_report(command).shift_report_id
                    for command in commands
                ]
                if idempotency is not None:
                    session.execute(
                        update(ShiftReportCreateRequests)
                        .where(
                            ShiftReportCreateRequests.idempotency_key
                            == idempotency.key
                        )
                        .values(shift_report_ids=ids)
                    )
        # Also on replay: a recalculation that failed after the first commit is
        # recovered by the retry. It rebuilds from the database, so it is safe.
        self._refresh_statistics(project_ids=[command.project for command in commands])
        return ids

    def find_created_shift_reports(
        self, idempotency: ShiftReportIdempotency
    ) -> list[UUID] | None:
        with self.reports_manager.session_scope() as session:
            ids = self._stored_result(session, idempotency)
        if ids:
            self._refresh_statistics(shift_report_ids=ids)
        return ids

    def _refresh_statistics(
        self,
        project_ids: Collection[UUID | None] = (),
        shift_report_ids: Collection[UUID] = (),
    ) -> None:
        """Refresh derived project statistics after a committed create.

        Never raises: the shifts are already saved, so a cache failure must not
        turn the operation into an error. A replay of the same Idempotency-Key
        or the `rebuild-project-*-statistics` CLI commands repair the cache.
        """
        try:
            if shift_report_ids:
                with self.reports_manager.session_scope() as session:
                    project_ids = session.scalars(
                        select(ShiftReports.project)
                        .where(ShiftReports.shift_report_id.in_(shift_report_ids))
                        .distinct()
                    ).all()
            self._recalculate(*project_ids)
        except Exception:
            logger.exception(
                "Statistics refresh failed after shift creation commit: "
                "project_ids=%s shift_report_ids=%s",
                sorted({str(item) for item in project_ids if item is not None}),
                [str(item) for item in shift_report_ids],
                extra={"login": "statistics"},
            )

    @staticmethod
    def _stored_result(
        session, idempotency: ShiftReportIdempotency
    ) -> list[UUID] | None:
        """Ids stored for the key, `None` if unused; another request is a conflict."""
        stored = session.execute(
            select(ShiftReportCreateRequests).where(
                ShiftReportCreateRequests.idempotency_key == idempotency.key
            )
        ).scalar_one_or_none()
        if stored is None:
            return None
        if stored.request_hash != idempotency.request_hash:
            raise ShiftReportConflictError(
                "Idempotency-Key was already used with a different request"
            )
        return list(stored.shift_report_ids)

    @classmethod
    def _claim_idempotency_key(
        cls, session, idempotency: ShiftReportIdempotency
    ) -> list[UUID] | None:
        """Claim the key in this transaction, or return the ids stored for it.

        A concurrent insert of the same key waits on the primary key until the
        owner commits (then it replays) or rolls back (then it takes the key).
        """
        claimed = session.execute(
            insert(ShiftReportCreateRequests)
            .values(
                idempotency_key=idempotency.key,
                request_hash=idempotency.request_hash,
                shift_report_ids=[],
            )
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
            .returning(ShiftReportCreateRequests.idempotency_key)
        ).scalar_one_or_none()
        if claimed is not None:
            return None
        stored = cls._stored_result(session, idempotency)
        if stored is None:
            raise RuntimeError("Idempotency key conflict row was not found")
        return stored

    def get_shift_report(self, shift_report_id: UUID) -> ShiftReport | None:
        record = normalize_result(self.reports_manager.get_by_id(shift_report_id))
        if record is None:
            return None
        return shift_report_dict_to_entity(record)

    def update_shift_report(
        self, command: UpdateShiftReportCommand
    ) -> ShiftReport | None:
        current = self.get_shift_report(command.shift_report_id)
        updated = self.reports_manager.update_shift_report(
            command.shift_report_id,
            user=command.user,
            date=command.date,
            date_start=command.date_start,
            date_end=command.date_end,
            project=command.project,
            lng_start=command.lng_start,
            ltd_start=command.ltd_start,
            lng_end=command.lng_end,
            ltd_end=command.ltd_end,
            distance_start=command.distance_start,
            distance_end=command.distance_end,
            signed=command.signed,
            night_shift=command.night_shift,
            extreme_conditions=command.extreme_conditions,
            short_shift=command.short_shift,
            deleted=command.deleted,
            comment=command.comment,
            updated_by=command.updated_by,
            leave_check_date=command.leave_check_date,
            lifecycle_operation=command.lifecycle_operation,
            lifecycle_actor_role=command.lifecycle_actor_role,
            start_browser_id=command.start_browser_id,
            finish_browser_id=command.finish_browser_id,
            modified_browser_id=command.modified_browser_id,
            allowances=command.allowances,
            allowance_project_leader=command.allowance_project_leader,
        )
        record = normalize_result(updated)
        if record is None:
            return None
        entity = shift_report_dict_to_entity(record)
        self._recalculate(current.project if current else None, entity.project)
        return entity

    def sign_shift_report(
        self, shift_report_id: UUID, signed_by: UUID
    ) -> ShiftReport | None:
        record = normalize_result(
            self.reports_manager.sign_shift_report(shift_report_id, signed_by)
        )
        if record is None:
            return None
        entity = shift_report_dict_to_entity(record)
        self._recalculate(entity.project)
        return entity

    def delete_shift_report(self, shift_report_id: UUID) -> bool:
        current = self.get_shift_report(shift_report_id)
        cleanup = None
        if current is not None and db_globals.Session is not None:
            session = db_globals.Session()
            try:
                cleanup = comment_attachment_cleanup(
                    session, "shift", parent_id=shift_report_id
                )
            finally:
                session.close()
        deleted = self.reports_manager.delete(shift_report_id)
        if deleted is not None:
            if cleanup is not None:
                cleanup_after_parent_delete(cleanup)
            self._recalculate(current.project if current else None)
        return deleted is not None

    def list_shift_reports(self, **filters) -> tuple[int, list[ShiftReport]]:
        total, records = self.reports_manager.get_shift_reports_filtered(**filters)
        return total, [shift_report_dict_to_entity(item) for item in records]

    def get_project_ids_by_leader(self, user_id: UUID) -> list[UUID]:
        projects = self.reports_manager.get_project_ids_by_leader(user_id)
        return [UUID(str(project)) for project in projects]

    def get_total_sum_by_shift_report(
        self, shift_report_id: UUID, *, include_unsigned: bool = False
    ) -> int | float:
        return self.reports_manager.get_total_sum_by_shift_report(
            shift_report_id, include_unsigned=include_unsigned
        )

    def get_total_sum_by_estimate_for_shift_report(
        self, shift_report_id: UUID, *, include_unsigned: bool = False
    ) -> int | float:
        return self.reports_manager.get_total_sum_by_estimate_for_shift_report(
            shift_report_id, include_unsigned=include_unsigned
        )

    def get_shift_allowances(
        self, shift_report_ids: Collection[UUID]
    ) -> dict[UUID, list[dict]]:
        return AllowancesManager().list_for_shifts(shift_report_ids)

    def get_allowance_sums(
        self, shift_report_ids: Collection[UUID]
    ) -> dict[UUID, dict[str, Decimal]]:
        return AllowancesManager().allowance_sums_for_shifts(shift_report_ids)

    def get_project_stats(self, project_id: UUID) -> dict:
        if self.statistics is None:
            return {}
        return self.statistics.get_project_stats(project_id)

    def create_shift_report_detail(
        self, command: CreateShiftReportDetailPayload
    ) -> ShiftReportDetail:
        created = self.details_manager.add_shift_report_deatails(
            created_by=command.created_by,
            shift_report=command.shift_report,
            project_work=command.project_work,
            work=command.work,
            quantity=command.quantity,
        )
        record = normalize_result(created)
        if record is None:
            raise ValueError("Shift report detail creation did not return a record")
        entity = shift_report_detail_dict_to_entity(record)
        self._recalculate(entity.shift_report_project)
        return entity

    def import_shift_report_works(
        self,
        command: ImportShiftReportCommand,
        idempotency: ShiftReportIdempotency | None,
        *,
        allow_signed: bool,
        project_leader: UUID | None = None,
    ) -> list[ImportedShiftWork]:
        with self.details_manager.session_scope() as session:
            stored = (
                self._claim_idempotency_key(session, idempotency)
                if idempotency is not None
                else None
            )
            if stored is None:
                created = self.details_manager.import_details(
                    session,
                    command.shift_report,
                    command.items,
                    command.created_by,
                    allow_signed=allow_signed,
                    project_leader=project_leader,
                )
                result = [
                    ImportedShiftWork(detail_id, tuple(material_ids))
                    for detail_id, material_ids in created
                ]
                if idempotency is not None:
                    session.execute(
                        update(ShiftReportCreateRequests)
                        .where(
                            ShiftReportCreateRequests.idempotency_key
                            == idempotency.key
                        )
                        .values(shift_report_ids=_flatten_import(result))
                    )
            else:
                result = _unflatten_import(stored, command)
        self._refresh_statistics(shift_report_ids=[command.shift_report])
        return result

    def find_imported_shift_report_works(
        self, idempotency: ShiftReportIdempotency, command: ImportShiftReportCommand
    ) -> list[ImportedShiftWork] | None:
        with self.reports_manager.session_scope() as session:
            stored = self._stored_result(session, idempotency)
        if stored is None:
            return None
        self._refresh_statistics(shift_report_ids=[command.shift_report])
        return _unflatten_import(stored, command)

    def get_shift_report_detail(
        self, shift_report_detail_id: UUID
    ) -> ShiftReportDetail | None:
        record = normalize_result(
            self.details_manager.get_by_id(shift_report_detail_id)
        )
        if record is None:
            return None
        return shift_report_detail_dict_to_entity(record)

    def update_shift_report_detail(
        self, command: UpdateShiftReportDetailCommand
    ) -> ShiftReportDetail | None:
        current = self.get_shift_report_detail(command.shift_report_detail_id)
        updated = self.details_manager.update_shift_report_details(
            shift_report_detail_id=command.shift_report_detail_id,
            shift_report=command.shift_report,
            project_work=command.project_work,
            work=command.work,
            quantity=command.quantity,
        )
        record = normalize_result(updated)
        if record is None:
            return None
        entity = shift_report_detail_dict_to_entity(record)
        self._recalculate(
            current.shift_report_project if current else None,
            entity.shift_report_project,
        )
        return entity

    def delete_shift_report_detail(self, shift_report_detail_id: UUID) -> bool:
        current = self.get_shift_report_detail(shift_report_detail_id)
        deleted = self.details_manager.delete(shift_report_detail_id)
        if deleted is not None:
            self._recalculate(current.shift_report_project if current else None)
        return deleted is not None

    def list_shift_report_details(self, **filters) -> list[ShiftReportDetail]:
        records = self.details_manager.get_all_filtered(**filters)
        return [shift_report_detail_dict_to_entity(item) for item in records]


# The import reuses `shift_report_create_requests` (its key is scoped by
# operation): `shift_report_ids` holds detail ids, then material ids, in request
# order. A replay has the same request, so the item sizes rebuild the result.
def _flatten_import(result: list[ImportedShiftWork]) -> list[UUID]:
    return [item.shift_report_detail_id for item in result] + [
        material_id for item in result for material_id in item.shift_report_material_ids
    ]


def _unflatten_import(
    ids: list[UUID], command: ImportShiftReportCommand
) -> list[ImportedShiftWork]:
    details, materials = ids[: len(command.items)], iter(ids[len(command.items) :])
    return [
        ImportedShiftWork(
            detail_id, tuple(next(materials) for _ in item.materials)
        )
        for detail_id, item in zip(details, command.items)
    ]
