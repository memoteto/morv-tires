"""Pure NRV writedown rules in piasters: targets, proportional release, return restore. No database."""
from dataclasses import dataclass
from datetime import date

REVIEW_DAYS_DEFAULT = 30     # a valuation stays current this many days from its date; the limit is configurable


class NrvError(ValueError):
    """Invalid NRV input."""


@dataclass(frozen=True)
class Valuation:
    nrv_unit: int
    current: bool       # False once older than the review interval


@dataclass(frozen=True)
class Restore:
    restored: int       # writedown re-established on the returned units (credit 1490)
    pnl_credit: int     # released minus restored: credit to 5150 when positive, debit when negative
    needs_revaluation: bool


def _nonneg(*values: int) -> None:
    for v in values:
        if type(v) is not int or v < 0:
            raise NrvError("القيم أعداد صحيحة غير سالبة بالقرش")


def _layer(cost_remaining: int, qty_remaining: int) -> None:
    _nonneg(cost_remaining, qty_remaining)
    if (qty_remaining == 0) != (cost_remaining == 0):       # the layer tables enforce the same equivalence
        raise NrvError("طبقة غير متسقة: الكمية والتكلفة المتبقيتان صفر معًا أو موجبتان معًا")


def nrv_unit(expected_price: int, selling_cost: int) -> int:
    _nonneg(expected_price, selling_cost)
    return max(0, expected_price - selling_cost)


def target_writedown(cost_remaining: int, qty_remaining: int, nrv_per_unit: int) -> int:
    """Writedown that leaves the layer at the lower of cost and quantity times NRV."""
    _layer(cost_remaining, qty_remaining)
    _nonneg(nrv_per_unit)
    return max(0, cost_remaining - qty_remaining * nrv_per_unit)


def writedown_delta(cost_remaining: int, qty_remaining: int, current: int, nrv_per_unit: int) -> int:
    """Positive is a new writedown, negative a reversal; a reversal can never exceed the current writedown."""
    _nonneg(current)
    if current > cost_remaining:
        raise NrvError("الانخفاض الحالي أكبر من تكلفة الطبقة")
    return target_writedown(cost_remaining, qty_remaining, nrv_per_unit) - current


def writedown_part(writedown_total: int, cost_total: int, cost_before: int, cost_part: int) -> int:
    """Writedown of one cost part, cumulative half-up on cost: path independent and never above the part."""
    _nonneg(writedown_total, cost_total, cost_before, cost_part)
    if writedown_total > cost_total or cost_before + cost_part > cost_total:
        raise NrvError("الانخفاض أو الجزء أكبر من التكلفة")
    if cost_total == 0:
        return 0

    def upto(cost: int) -> int:
        return (2 * writedown_total * cost + cost_total) // (2 * cost_total)

    return upto(cost_before + cost_part) - upto(cost_before)


def is_current(valuation_date: date, on_date: date, review_days: int = REVIEW_DAYS_DEFAULT) -> bool:
    """A valuation is current through review_days after its own date, never before it."""
    _nonneg(review_days)
    if on_date < valuation_date:
        raise NrvError("تاريخ الإرجاع يسبق تاريخ التقييم")
    return (on_date - valuation_date).days <= review_days


def restore_on_return(cost_returned: int, qty: int, released: int, valuation: Valuation | None) -> Restore:
    """Re-establish the writedown at a return; only a current valuation can change the released amount."""
    _nonneg(cost_returned, qty, released)
    if qty == 0:
        raise NrvError("كمية المرتجع يجب أن تكون موجبة")
    if released > cost_returned:
        raise NrvError("الانخفاض المحرَّر أكبر من تكلفة المرتجع")
    if valuation is None or not valuation.current:
        # missing or stale: restore the earlier writedown only, no new gain or loss, and ask for a revaluation
        return Restore(released, 0, valuation is not None or released > 0)
    _nonneg(valuation.nrv_unit)
    restored = min(cost_returned, max(0, cost_returned - qty * valuation.nrv_unit))
    return Restore(restored, released - restored, False)


def return_parts(parts, done: int, qty: int) -> list:
    """Cost and writedown of returned units, taken in order from allocations (key, qty, cost, released)."""
    out, start = [], 0
    for key, q, cost, released in parts:
        lo, hi = max(done, start), min(done + qty, start + q)
        if hi > lo:
            before = cost * (lo - start) // q
            part = cost * (hi - start) // q - before
            out.append((key, hi - lo, part, writedown_part(released, cost, before, part)))
        start += q
    return out
