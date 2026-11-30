"""Pure NRV writedown rules in piasters: targets, proportional release, return restore. No database."""
from dataclasses import dataclass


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
        raise NrvError("الهبوط الحالي أكبر من تكلفة الطبقة")
    return target_writedown(cost_remaining, qty_remaining, nrv_per_unit) - current


def writedown_part(writedown_total: int, cost_total: int, cost_before: int, cost_part: int) -> int:
    """Writedown of one cost part, cumulative half-up on cost: path independent and never above the part."""
    _nonneg(writedown_total, cost_total, cost_before, cost_part)
    if writedown_total > cost_total or cost_before + cost_part > cost_total:
        raise NrvError("الهبوط أو الجزء أكبر من التكلفة")
    if cost_total == 0:
        return 0

    def upto(cost: int) -> int:
        return (2 * writedown_total * cost + cost_total) // (2 * cost_total)

    return upto(cost_before + cost_part) - upto(cost_before)


def restore_on_return(cost_returned: int, qty: int, released: int, valuation: Valuation | None) -> Restore:
    """Re-establish the writedown at a return; a missing or stale valuation never produces a gain."""
    _nonneg(cost_returned, qty, released)
    if qty == 0:
        raise NrvError("كمية المرتجع يجب أن تكون موجبة")
    if released > cost_returned:
        raise NrvError("الهبوط المحرَّر أكبر من تكلفة المرتجع")
    if valuation is None:
        return Restore(released, 0, released > 0)
    _nonneg(valuation.nrv_unit)
    target = min(cost_returned, max(0, cost_returned - qty * valuation.nrv_unit))
    restored = target if valuation.current else max(target, released)
    return Restore(restored, released - restored, not valuation.current)
