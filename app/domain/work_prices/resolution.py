"""Effective catalog price of one (work, grade); see docs/work-price-consistency.md."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum

from .policies import UNAVAILABLE_WORK_PRICE


class PriceResolution(str, Enum):
    MISSING = "missing"  # no active row
    AMOUNT = "amount"  # one active amount (explicit 0 included), maybe duplicated
    UNAVAILABLE = "unavailable"  # the -1 marker
    CONFLICT = "conflict"  # active rows disagree: no amount may be picked


@dataclass(frozen=True, slots=True)
class ResolvedWorkPrice:
    status: PriceResolution
    price: Decimal | None = None


def resolve_work_price(active_prices: Iterable[Decimal | float | str]) -> ResolvedWorkPrice:
    """Resolve non-deleted prices of one (work, grade); the caller filters `deleted`.

    Identical duplicates resolve to their shared value. Differing values are a
    conflict: MIN/MAX/newest are never chosen for payroll.
    """
    amounts = {Decimal(str(price)) for price in active_prices}
    if not amounts:
        return ResolvedWorkPrice(PriceResolution.MISSING)
    if len(amounts) > 1:
        return ResolvedWorkPrice(PriceResolution.CONFLICT)
    (amount,) = amounts
    status = (
        PriceResolution.UNAVAILABLE
        if amount == UNAVAILABLE_WORK_PRICE
        else PriceResolution.AMOUNT
    )
    return ResolvedWorkPrice(status, amount)
