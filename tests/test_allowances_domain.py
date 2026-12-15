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
    percentage_amount,
    shift_allowance_sums,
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
    rows = [("fixed", D("500.00")), ("fixed", D("-100.00"))]
    assert shift_allowance_sums(rows, True) == (D(0), D("400.00"))
    assert shift_allowance_sums(rows, False) == (D(0), D(0))


def test_shift_level_example_from_the_task():
    """Lines 600 + 400; +25%, +20%, fixed +300 -> 1750; lines stay 600 and 400."""
    lines = [detail_payroll(D("60"), D("10"), []), detail_payroll(D("40"), D("10"), [])]
    assert lines == [D("600.00"), D("400.00")]
    base = sum(lines, D(0))
    rows = [
        ("percentage", percentage_amount(base, D(25))),
        ("percentage", percentage_amount(base, D(20))),
        ("fixed", fixed_amount(D(300))),
    ]
    assert [amount for _, amount in rows] == [D("250.00"), D("200.00"), D("300.00")]
    percentage, fixed = shift_allowance_sums(rows, True)
    assert (percentage, fixed, base + percentage + fixed) == (
        D("450.00"), D("300.00"), D("1750.00")
    )


@pytest.mark.parametrize(
    ("base", "value", "expected"),
    [
        (D("1000.00"), D(-10), D("-100.00")),  # negative allowance
        (D("0.10"), D(5), D("0.01")),  # 0.005 -> half up
        (D("-0.10"), D(5), D("-0.01")),  # half away from zero
        (D("333.33"), D("12.345678"), D("41.15")),  # 41.15259... 6-digit rate
        (D("0"), D(25), D("0.00")),  # no lines
    ],
)
def test_percentage_amount_rounds_each_allowance_to_kopecks(base, value, expected):
    assert percentage_amount(base, value) == expected


def test_percentages_do_not_compound():
    base = D("1000.00")
    rows = [("percentage", percentage_amount(base, v)) for v in (D(25), D(25))]
    assert shift_allowance_sums(rows, True) == (D("500.00"), D(0))


def test_fractional_quantity_base_is_rounded_per_line_before_percentages():
    # 0.333 × 1.5 = 0.4995 -> 0.50 per line; percentage from the rounded base.
    base = detail_payroll(D("0.333"), D("1.5"), []) * 3
    assert base == D("1.50")
    assert percentage_amount(base, D(10)) == D("0.15")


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
    del old_payload["allowances"], old_payload["excluded_allowances"]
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


def test_idempotency_hash_includes_excluded_allowances():
    key = IdempotencyKey("user:1", "key")
    command = _command()
    excluded = CreateShiftReportCommand(**{**asdict(command), "excluded_allowances": (uuid4(),)})
    first = shift_report_idempotency("op", key, [command])
    second = shift_report_idempotency("op", key, [excluded])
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
