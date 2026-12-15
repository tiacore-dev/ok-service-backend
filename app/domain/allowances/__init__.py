"""Payroll allowances: catalog entity, errors and the one payroll formula."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

PERCENTAGE = "percentage"
FIXED = "fixed"
ALLOWANCE_TYPES = (PERCENTAGE, FIXED)

CENT = Decimal("0.01")
# Legacy night shift and extreme conditions flags: +25% each of the work price.
LEGACY_PERCENT = Decimal(25)
# allowances.value is numeric(18, 6); fixed amounts land in numeric(10, 2).
MAX_VALUE = Decimal(1000000000000)
MAX_FIXED = Decimal(100000000)


class AllowanceError(Exception):
    """Base error for allowance failures."""


class AllowanceValidationError(AllowanceError):
    """Allowance data violates an invariant."""


class AllowanceNotFoundError(AllowanceError):
    """Allowance or specification cannot be found."""


class AllowanceForbiddenError(AllowanceError):
    """The actor may not manage allowances of this specification."""


class AllowanceConflictError(AllowanceError):
    """Name taken, or the target is archived, deleted or cancelled."""


class AllowanceUnavailableError(AllowanceError):
    """Selected allowances are archived, unknown or not available for the specification."""

    code = "ALLOWANCE_UNAVAILABLE"

    def __init__(self, allowance_ids: Iterable[UUID]) -> None:
        self.allowance_ids = tuple(sorted(set(allowance_ids), key=str))
        super().__init__(
            "Allowances are archived or not available for the shift specification: "
            + ", ".join(str(item) for item in self.allowance_ids)
        )


class LegacyModifierConflictError(AllowanceError):
    """A shift cannot combine night_shift/extreme_conditions with allowances."""

    def __init__(self) -> None:
        super().__init__(
            "Allowances cannot be combined with night_shift or extreme_conditions "
            "on the same shift report"
        )


class AutomaticAllowanceLegacyConflictError(LegacyModifierConflictError):
    """OK-162: legacy flags requested for an employee with automatic allowances."""

    def __init__(self, allowance_ids: Iterable[UUID]) -> None:
        self.allowance_ids = tuple(sorted(set(allowance_ids), key=str))
        AllowanceError.__init__(
            self,
            "night_shift/extreme_conditions cannot be combined with allowances "
            "assigned to the employee for the shift date: "
            + ", ".join(str(item) for item in self.allowance_ids)
            + ". Create the shift without the legacy flags, or cancel/shorten "
            "the employee allowance period first.",
        )


# Provenance of a shift snapshot (OK-162).
MANUAL = "manual"
AUTOMATIC = "automatic"


def validate_period(start_date: int, end_date: int) -> None:
    """Employee allowance period: epoch ms, both business days inclusive."""
    if isinstance(start_date, bool) or not isinstance(start_date, int) or isinstance(
        end_date, bool
    ) or not isinstance(end_date, int):
        raise AllowanceValidationError("Period boundaries must be integers (epoch ms).")
    if start_date > end_date:
        raise AllowanceValidationError(
            "'start_date' must be less than or equal to 'end_date'."
        )


@dataclass(frozen=True, slots=True)
class EmployeeAllowance:
    """Catalog allowance assigned to an employee for a date period (OK-162).

    References the catalog; the rate is snapshotted only when applied to a shift.
    """

    employee_allowance_id: UUID
    user_id: UUID
    allowance_id: UUID
    start_date: int
    end_date: int
    created_by: UUID
    created_at: int
    cancelled: bool = False
    cancelled_at: int | None = None
    cancelled_by: UUID | None = None
    updated_by: UUID | None = None
    updated_at: int | None = None

    def __post_init__(self) -> None:
        validate_period(self.start_date, self.end_date)


def validate_allowance(type_: str, value: Decimal) -> None:
    if type_ not in ALLOWANCE_TYPES:
        raise AllowanceValidationError("Field 'type' must be 'percentage' or 'fixed'.")
    if not value.is_finite() or abs(value) >= MAX_VALUE:
        raise AllowanceValidationError("Field 'value' is out of range.")
    if value.as_tuple().exponent < -6:  # type: ignore[operator]
        raise AllowanceValidationError("Field 'value' allows at most 6 decimal places.")
    if type_ == FIXED and (
        abs(value) >= MAX_FIXED or value != value.quantize(CENT)
    ):
        raise AllowanceValidationError(
            "A fixed allowance is money: at most 2 decimal places and below 100000000."
        )


@dataclass(frozen=True, slots=True)
class Allowance:
    allowance_id: UUID
    name: str
    type: str
    value: Decimal
    is_active: bool
    created_by: UUID
    created_at: int
    updated_by: UUID | None = None
    updated_at: int | None = None
    is_default: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise AllowanceValidationError("Field 'name' must be a non-empty string.")
        if len(self.name.strip()) > 255:
            raise AllowanceValidationError("Field 'name' must be at most 255 characters.")
        object.__setattr__(self, "name", self.name.strip())
        validate_allowance(self.type, self.value)


def legacy_percentages(night_shift: bool, extreme_conditions: bool) -> list[Decimal]:
    return [LEGACY_PERCENT] * (int(bool(night_shift)) + int(bool(extreme_conditions)))


def detail_payroll(
    price: Decimal | None, quantity: Decimal | float, percentages: Iterable[Decimal]
) -> Decimal:
    """Payroll of one work line, rounded half up to kopecks.

    ``percentages`` are only the legacy ``night_shift``/``extreme_conditions``
    flags. Catalog allowances never reach a line, so for them this is the
    base earning ``price × quantity``.
    Percentages add up from the same base and never compound.
    """
    price = price or Decimal(0)
    unit = price + sum((price * percent / 100 for percent in percentages), Decimal(0))
    return (unit * Decimal(quantity)).quantize(CENT, ROUND_HALF_UP)


def percentage_amount(base: Decimal, value: Decimal) -> Decimal:
    """Money of one percentage allowance: shift base payroll × value / 100.

    Every percentage allowance of a shift takes the same base (the sum of its
    already rounded work lines), so they never compound; each is rounded half
    up to kopecks on its own.
    """
    return (Decimal(base) * Decimal(value) / 100).quantize(CENT, ROUND_HALF_UP)


def fixed_amount(value: Decimal) -> Decimal:
    """Money a fixed allowance adds once to the shift payroll."""
    return value.quantize(CENT, ROUND_HALF_UP)


def shift_allowance_sums(
    allowances: Iterable[tuple[str, Decimal]], has_details: bool
) -> tuple[Decimal, Decimal]:
    """(percentage, fixed) money of a shift from its snapshots' ``(type, amount)``.

    Allowances count only for a shift with work lines (as in Plan Tuner).
    Statistics mirror this rule in SQL: see ``AllowancesManager._sums``.
    """
    percentage = fixed = Decimal(0)
    if has_details:
        for type_, amount in allowances:
            if type_ == FIXED:
                fixed += amount
            else:
                percentage += amount
    return percentage, fixed
