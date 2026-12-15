from dataclasses import dataclass
from uuid import UUID

from app.domain.shift_reports import ShiftReportValidationError

from .create_shift_report import CreateShiftReportUseCase, ensure_project_leader_owns
from .dto import CreateShiftReportCommand, IdempotencyKey, ShiftReportActor
from .idempotency import shift_report_idempotency
from .ports import ShiftReportBulkRepository
from .work_availability import ensure_new_shift_details_available


@dataclass(slots=True)
class CreateShiftReportsUseCase:
    repository: ShiftReportBulkRepository

    def execute(
        self,
        commands: list[CreateShiftReportCommand],
        actor: ShiftReportActor,
        idempotency_key: IdempotencyKey | None = None,
    ) -> list[UUID]:
        if not commands:
            raise ShiftReportValidationError("user_ids must not be empty")
        unique_commands = {}
        for command in commands:
            prepared = CreateShiftReportUseCase.prepare(command, actor)
            unique_commands.setdefault(prepared.user, prepared)
        prepared_commands = list(unique_commands.values())
        # OK-156: before the replay lookup, so a stored result is not returned either.
        ensure_project_leader_owns(
            self.repository,
            actor,
            {command.project for command in prepared_commands},
            "Project leader can assign shifts only on own specifications",
        )
        idempotency = shift_report_idempotency(
            "shift_reports.add-bulk", idempotency_key, prepared_commands
        )
        # A replay returns the original result even if a work became unavailable.
        if idempotency is not None:
            stored = self.repository.find_created_shift_reports(idempotency)
            if stored is not None:
                return stored
        ensure_new_shift_details_available(self.repository, prepared_commands)
        return self.repository.create_shift_reports(prepared_commands, idempotency)
