from __future__ import annotations

from dataclasses import dataclass, replace

from app.domain.shift_reports import (
    ShiftReportForbiddenError,
    ShiftReportNotFoundError,
    ShiftReportValidationError,
)

from .create_shift_report import ensure_project_leader_owns
from .dto import (
    IdempotencyKey,
    ImportedShiftWork,
    ImportShiftReportCommand,
    ShiftReportActor,
)
from .idempotency import shift_report_idempotency
from .ports import ShiftReportRepository


@dataclass(slots=True)
class ImportShiftReportWorksUseCase:
    """OK-178: fill an existing shift with works and their actual consumption.

    Same editing rules as `PATCH /shift_reports/{id}/edit`: a `user` edits only
    his own unsigned shift; a shift linked to a leave is never changed. The
    signed and leave checks run under the shift lock in the write itself.
    """

    repository: ShiftReportRepository

    def execute(
        self,
        command: ImportShiftReportCommand,
        actor: ShiftReportActor,
        idempotency_key: IdempotencyKey | None = None,
    ) -> list[ImportedShiftWork]:
        if not command.items:
            raise ShiftReportValidationError("items must not be empty")
        for index, item in enumerate(command.items):
            ids = [material.project_material for material in item.materials]
            # Never merge or double financial rows silently: one row per material.
            if len(ids) != len(set(ids)):
                raise ShiftReportValidationError(
                    f"items[{index}]: project_material is repeated"
                )
        current = self.repository.get_shift_report(command.shift_report)
        if current is None:
            raise ShiftReportNotFoundError("Shift report not found")
        if actor.role == "user" and current.user != actor.user_id:
            raise ShiftReportForbiddenError("User cannot edit not his shift report")
        # Before the replay lookup: a stored result needs current authorization too.
        # The write repeats this check under the shift and project locks.
        ensure_project_leader_owns(
            self.repository,
            actor,
            [current.project],
            "Project leader can import only into shifts of own specifications",
        )

        command = replace(command, created_by=actor.user_id)
        idempotency = shift_report_idempotency(
            "shift_reports.import", idempotency_key, [command]
        )
        # A replay returns the original result even if the shift was signed since.
        if idempotency is not None:
            stored = self.repository.find_imported_shift_report_works(
                idempotency, command
            )
            if stored is not None:
                return stored
        return self.repository.import_shift_report_works(
            command,
            idempotency,
            allow_signed=actor.role != "user",
            project_leader=actor.user_id if actor.role == "project-leader" else None,
        )
