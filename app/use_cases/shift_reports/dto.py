from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID


@dataclass(frozen=True, slots=True)
class ShiftReportActor:
    role: str
    user_id: UUID


SHORT_SHIFT_EDITOR_ROLES = frozenset({"admin", "manager", "project-leader"})


SHIFT_REPORT_SIGNER_ROLES = frozenset({"admin", "project-leader", "manager"})


# OK-161: same roles as short_shift; a plain user never changes payroll allowances.
ALLOWANCE_EDITOR_ROLES = SHORT_SHIFT_EDITOR_ROLES


@dataclass(frozen=True, slots=True)
class CreateShiftReportDetailCommand:
    project_work: UUID | None
    work: UUID
    quantity: Decimal


@dataclass(frozen=True, slots=True)
class CreateShiftReportCommand:
    user: UUID
    date: int
    date_start: int | None = None
    date_end: int | None = None
    project: UUID | None = None
    lng_start: float | None = None
    ltd_start: float | None = None
    lng_end: float | None = None
    ltd_end: float | None = None
    distance_start: float | None = None
    distance_end: float | None = None
    signed: bool = False
    night_shift: bool = False
    extreme_conditions: bool = False
    short_shift: bool | None = None
    comment: str | None = None
    details: list[CreateShiftReportDetailCommand] | None = None
    created_by: UUID | None = None
    places: tuple[UUID, ...] = ()
    allowances: tuple[UUID, ...] = ()
    # Automatic allowances to skip for every created shift.
    excluded_allowances: tuple[UUID, ...] = ()


@dataclass(frozen=True, slots=True)
class IdempotencyKey:
    """Client `Idempotency-Key` and who sent it (`user:<id>` or `api_key:<id>`)."""

    principal: str
    value: str


@dataclass(frozen=True, slots=True)
class ShiftReportIdempotency:
    """Stored key of one create operation and the fingerprint of its request."""

    key: str
    request_hash: str


@dataclass(frozen=True, slots=True)
class ShiftReportListQuery:
    offset: int = 0
    limit: int | None = 1000
    sort_by: str = "created_at"
    sort_order: str = "desc"
    user: list[UUID] | None = None
    date_from: int | None = None
    date_to: int | None = None
    date_start_from: int | None = None
    date_start_to: int | None = None
    date_end_from: int | None = None
    date_end_to: int | None = None
    project: list[UUID] | None = None
    place_id: list[UUID] | None = None
    lng_start: float | None = None
    ltd_start: float | None = None
    lng_end: float | None = None
    ltd_end: float | None = None
    distance_start: float | None = None
    distance_end: float | None = None
    night_shift: bool | None = None
    extreme_conditions: bool | None = None
    short_shift: bool | None = None
    signed: bool | None = None
    deleted: bool | None = None
    comment: str | None = None


@dataclass(frozen=True, slots=True)
class UpdateShiftReportCommand:
    shift_report_id: UUID
    user: UUID | None = None
    date: int | None = None
    date_start: int | None = None
    date_end: int | None = None
    project: UUID | None = None
    lng_start: float | None = None
    ltd_start: float | None = None
    lng_end: float | None = None
    ltd_end: float | None = None
    distance_start: float | None = None
    distance_end: float | None = None
    signed: bool | None = None
    night_shift: bool | None = None
    extreme_conditions: bool | None = None
    short_shift: bool | None = None
    deleted: bool | None = None
    comment: str | None = None
    updated_by: UUID | None = None
    leave_check_date: int | None = None
    lifecycle_operation: str | None = None
    lifecycle_actor_role: str | None = None
    start_browser_id: UUID | None = None
    finish_browser_id: UUID | None = None
    modified_browser_id: UUID | None = None
    # None keeps the saved selection; a tuple replaces it ([] removes all).
    allowances: tuple[UUID, ...] | None = None
    # Set for a project leader changing allowances: the write checks, under the
    # shift lock, that this user leads the source and destination specifications.
    allowance_project_leader: UUID | None = None


@dataclass(frozen=True, slots=True)
class ShiftReportTimeCommand:
    shift_report_id: UUID
    actor_id: UUID
    lng: float
    ltd: float
    browser_id: UUID


@dataclass(frozen=True, slots=True)
class CreateShiftReportDetailPayload:
    shift_report: UUID
    project_work: UUID | None
    work: UUID
    quantity: Decimal
    created_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class UpdateShiftReportDetailCommand:
    shift_report_detail_id: UUID
    shift_report: UUID | None = None
    project_work: UUID | None = None
    work: UUID | None = None
    quantity: Decimal | None = None


@dataclass(frozen=True, slots=True)
class ImportShiftMaterialCommand:
    project_material: UUID
    quantity: Decimal


@dataclass(frozen=True, slots=True)
class ImportShiftWorkCommand:
    project_work: UUID
    quantity: Decimal
    materials: tuple[ImportShiftMaterialCommand, ...] = ()


@dataclass(frozen=True, slots=True)
class ImportShiftReportCommand:
    """OK-178: fill an existing shift with works and their actual consumption."""

    shift_report: UUID
    items: tuple[ImportShiftWorkCommand, ...]
    created_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class ImportedShiftWork:
    shift_report_detail_id: UUID
    shift_report_material_ids: tuple[UUID, ...]
