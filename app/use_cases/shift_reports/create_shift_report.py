from __future__ import annotations

from dataclasses import dataclass, replace
from uuid import UUID

from app.domain.shift_reports import (
    ShiftReportForbiddenError,
    ShiftReportValidationError,
)

from .dto import (
    ALLOWANCE_EDITOR_ROLES,
    SHORT_SHIFT_EDITOR_ROLES,
    CreateShiftReportCommand,
    IdempotencyKey,
    ShiftReportActor,
)
from .idempotency import shift_report_idempotency
from .ports import ShiftReportRepository
from .work_availability import ensure_new_shift_details_available


@dataclass(slots=True)
class CreateShiftReportUseCase:
    repository: ShiftReportRepository

    def execute(
        self,
        command: CreateShiftReportCommand,
        actor: ShiftReportActor,
        idempotency_key: IdempotencyKey | None = None,
    ) -> UUID:
        command = self.prepare(command, actor)
        idempotency = shift_report_idempotency(
            "shift_reports.add", idempotency_key, [command]
        )
        # A replay returns the original result even if a work became unavailable.
        if idempotency is not None:
            stored = self.repository.find_created_shift_reports(idempotency)
            if stored is not None:
                return stored[0]
        ensure_new_shift_details_available(self.repository, [command])
        return self.repository.create_shift_reports([command], idempotency)[0]

    @staticmethod
    def prepare(
        command: CreateShiftReportCommand, actor: ShiftReportActor
    ) -> CreateShiftReportCommand:
        if actor.role == "user":
            raise ShiftReportForbiddenError("User cannot create shift report")
        if (
            command.short_shift is not None
            and actor.role not in SHORT_SHIFT_EDITOR_ROLES
        ):
            raise ShiftReportForbiddenError(
                "Only admin, manager, and project leader can set short_shift"
            )
        if (
            command.allowances or command.excluded_allowances
        ) and actor.role not in ALLOWANCE_EDITOR_ROLES:
            raise ShiftReportForbiddenError(
                "Only admin, manager, and project leader can set allowances"
            )
        if (
            command.date_start is not None
            and command.date_end is not None
            and command.date_end < command.date_start
        ):
            raise ShiftReportValidationError(
                "Shift report date_end must be greater than or equal to date_start."
            )
        # Order of places and allowances has no meaning; sorting also makes
        # retries hash equal.
        return replace(
            command,
            created_by=actor.user_id,
            places=tuple(sorted(set(command.places))),
            allowances=tuple(sorted(set(command.allowances))),
            excluded_allowances=tuple(sorted(set(command.excluded_allowances))),
        )
