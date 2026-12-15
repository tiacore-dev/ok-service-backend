from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from app.domain.shift_reports import (
    ShiftReport,
    ShiftReportForbiddenError,
    ShiftReportNotFoundError,
)

from .dto import ShiftReportActor
from .ports import ShiftReportRepository


@dataclass(slots=True)
class GetShiftReportUseCase:
    repository: ShiftReportRepository

    def execute(self, shift_report_id: UUID, actor: ShiftReportActor) -> ShiftReport:
        if actor.role == "user":
            shift_report = self.repository.get_shift_report(shift_report_id)
            if shift_report is None:
                raise ShiftReportNotFoundError("Shift report not found")
            if shift_report.user != actor.user_id:
                raise ShiftReportForbiddenError("Forbidden")
            return shift_report
        shift_report = self.repository.get_shift_report(shift_report_id)
        if shift_report is None:
            raise ShiftReportNotFoundError("Shift report not found")
        return shift_report


def can_view_shift_allowances(
    repository: ShiftReportRepository, report: ShiftReport, actor: ShiftReportActor
) -> bool:
    """Applied allowances: admin, manager, the shift employee, the specification leader."""
    if actor.role in {"admin", "manager"} or report.user == actor.user_id:
        return True
    return actor.role == "project-leader" and report.project in set(
        repository.get_project_ids_by_leader(actor.user_id)
    )
