"""OK-161: the single payroll formula and allowance validation (no database)."""

import hashlib
import json
from dataclasses import asdict
from decimal import ROUND_HALF_UP, Decimal
from uuid import uuid4

import pytest

from app.domain.allowances import (
    AllowanceValidationError,
    detail_payroll,
    fixed_amount,
    legacy_percentages,
    shift_fixed_total,
    validate_allowance,
)
from app.use_cases.shift_reports.dto import CreateShiftReportCommand, IdempotencyKey
from app.use_cases.shift_reports.idempotency import shift_report_idempotency

D = Decimal


def test_percentages_add_from_the_same_base():
    assert detail_payroll(D("100"), D("10"), [D(25), D(20)]) == D("1450.00")


@pytest.mark.parametrize(
    ("percentages", "expected"),
    [
        ([D(-10)], D("900.00")),  # negative
        ([D(25), D(-30)], D("950.00")),  # mixed
        ([D(-150)], D("-500.00")),  # below zero is stored as is (like Plan Tuner)
        ([], D("1000.00")),
    ],
)
def test_negative_and_mixed_percentages(percentages, expected):
    assert detail_payroll(D("100"), D("10"), percentages) == expected


def test_rounds_half_up_to_kopecks_once_per_line():
    # 0.333 * 1.5 * 1.1 = 0.549450 -> 0.55; 0.1 * 0.05 = 0.005 -> 0.01
    assert detail_payroll(D("0.333"), D("1.5"), [D(10)]) == D("0.55")
    assert detail_payroll(D("0.1"), D("0.05"), []) == D("0.01")
    assert detail_payroll(D("-0.1"), D("0.05"), []) == D("-0.01")


@pytest.mark.parametrize("night", [False, True])
@pytest.mark.parametrize("extreme", [False, True])
@pytest.mark.parametrize(
    ("price", "quantity"),
    [(D("100"), D("2")), (D("0.07"), D("1.5")), (D("123.45"), D("0.33")), (None, D("3"))],
)
def test_legacy_flags_give_exactly_the_pre_ok161_amount(night, extreme, price, quantity):
    base = price or D(0)
    summ = base
    if extreme:
        summ += base * D("0.25")
    if night:
        summ += base * D("0.25")
    # Before OK-161 PostgreSQL numeric(10, 2) rounded half away from zero on write.
    old = (summ * D(quantity)).quantize(D("0.01"), rounding=ROUND_HALF_UP)
    assert detail_payroll(price, quantity, legacy_percentages(night, extreme)) == old


def test_fixed_amount_counts_once_and_only_with_work_lines():
    assert fixed_amount(D("500")) == D("500.00")
    assert shift_fixed_total([D("500.00"), None, D("-100.00")], True) == D("400.00")
    assert shift_fixed_total([D("500.00")], False) == D(0)


@pytest.mark.parametrize(
    ("type_", "value"),
    [("bonus", D(1)), ("fixed", D("1.005")), ("fixed", D("100000000")),
     ("percentage", D("1.0000001")), ("percentage", D("1e12")), ("percentage", D("NaN"))],
)
def test_invalid_allowances_are_rejected(type_, value):
    with pytest.raises(AllowanceValidationError):
        validate_allowance(type_, value)


@pytest.mark.parametrize(
    ("type_", "value"),
    [("fixed", D("-500.50")), ("percentage", D("-12.345678")), ("percentage", D(0))],
)
def test_valid_allowances(type_, value):
    validate_allowance(type_, value)


def _command(**values):
    return CreateShiftReportCommand(user=uuid4(), date=1, project=uuid4(), **values)


def test_idempotency_hash_without_allowances_matches_pre_ok161_requests():
    command = _command()
    key = IdempotencyKey("user:1", "key")
    old_payload = asdict(command)
    del old_payload["allowances"]
    old_hash = hashlib.sha256(
        json.dumps([old_payload], default=str, sort_keys=True).encode()
    ).hexdigest()
    assert shift_report_idempotency("op", key, [command]).request_hash == old_hash  # type: ignore[union-attr]


def test_idempotency_hash_includes_allowance_selection():
    key = IdempotencyKey("user:1", "key")
    command = _command()
    with_allowance = _command(allowances=(uuid4(),))
    with_allowance = CreateShiftReportCommand(**{**asdict(command), "allowances": with_allowance.allowances})
    first = shift_report_idempotency("op", key, [command])
    second = shift_report_idempotency("op", key, [with_allowance])
    assert first is not None and second is not None
    assert first.request_hash != second.request_hash


# OK-162: employee allowance periods


def _period(start, end):
    from uuid import uuid4

    from app.domain.allowances import EmployeeAllowance

    return EmployeeAllowance(
        employee_allowance_id=uuid4(), user_id=uuid4(), allowance_id=uuid4(),
        start_date=start, end_date=end, created_by=uuid4(), created_at=0,
    )


def test_single_day_period_is_valid():
    assert _period(5, 5).start_date == 5


@pytest.mark.parametrize(("start", "end"), [(6, 5), (True, 5), ("1", 5), (1, None)])
def test_invalid_period_is_rejected(start, end):
    from app.domain.allowances import AllowanceValidationError

    with pytest.raises(AllowanceValidationError):
        _period(start, end)


def test_automatic_legacy_conflict_is_a_legacy_conflict():
    from uuid import uuid4

    from app.domain.allowances import (
        AutomaticAllowanceLegacyConflictError,
        LegacyModifierConflictError,
    )

    allowance = uuid4()
    error = AutomaticAllowanceLegacyConflictError([allowance, allowance])
    assert isinstance(error, LegacyModifierConflictError)  # same 409 mapping
    assert error.allowance_ids == (allowance,)
    assert str(allowance) in str(error)
