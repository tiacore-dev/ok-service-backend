from __future__ import annotations

from dataclasses import dataclass, replace

from app.domain.shift_reports import (
    ShiftReport,
    ShiftReportConflictError,
    ShiftReportForbiddenError,
    ShiftReportNotFoundError,
)

from .dto import (
    ALLOWANCE_EDITOR_ROLES,
    SHORT_SHIFT_EDITOR_ROLES,
    ShiftReportActor,
    UpdateShiftReportCommand,
)
from .ports import ShiftReportRepository


@dataclass(slots=True)
class UpdateShiftReportUseCase:
    repository: ShiftReportRepository

    def execute(
        self, command: UpdateShiftReportCommand, actor: ShiftReportActor
    ) -> ShiftReport:
        current = self.repository.get_shift_report(command.shift_report_id)
        if current is None:
            raise ShiftReportNotFoundError("Shift report not found")
        if current.leave_id is not None:
            raise ShiftReportConflictError(
                "Shift report linked to leave cannot be changed"
            )
        if (
            command.short_shift is True
            and current.short_shift is False
            and actor.role not in SHORT_SHIFT_EDITOR_ROLES
        ):
            raise ShiftReportForbiddenError(
                "Only admin, manager, and project leader can enable short_shift"
            )
        if command.allowances is not None:
            if actor.role not in ALLOWANCE_EDITOR_ROLES:
                raise ShiftReportForbiddenError(
                    "Only admin, manager, and project leader can change allowances"
                )
            command = replace(
                command,
                allowances=tuple(sorted(set(command.allowances))),
                allowance_project_leader=(
                    actor.user_id if actor.role == "project-leader" else None
                ),
            )
        if actor.role == "user" and command.deleted is True:
            raise ShiftReportForbiddenError("User cannot delete shift report")
        if actor.role == "user" and current.user != actor.user_id:
            raise ShiftReportForbiddenError("User cannot edit not his shift report")
        if actor.role == "user" and current.signed is True:
            raise ShiftReportForbiddenError("User cannot edit signed shift report")
        if actor.role == "user":
            command = replace(command, user=actor.user_id)
        command = replace(command, updated_by=actor.user_id)
        updated = self.repository.update_shift_report(command)
        if updated is None:
            raise ShiftReportNotFoundError("Shift report not found")
        return updated
