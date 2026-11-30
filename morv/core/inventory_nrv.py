"""Pure NRV writedown rules in piasters: targets, proportional release, return restore. No database."""
from dataclasses import dataclass

from morv.core import costing


class NrvError(ValueError):
    """Invalid NRV input."""


@dataclass(frozen=True)
class Restore:
    restored: int       # writedown re-established on the returned units (credit 1490)
    pnl_credit: int     # released minus restored: credit to 5150 when positive, debit when negative


def _nonneg(*values: int) -> None:
    for v in values:
        if type(v) is not int or v < 0:
            raise NrvError("القيم أعداد صحيحة غير سالبة بالقرش")


def nrv_unit(expected_price: int, selling_cost: int) -> int:
    _nonneg(expected_price, selling_cost)
    return max(0, expected_price - selling_cost)


def target_writedown(cost_remaining: int, qty_remaining: int, nrv_per_unit: int) -> int:
    """Writedown that leaves the layer at the lower of cost and quantity times NRV."""
    _nonneg(cost_remaining, qty_remaining, nrv_per_unit)
    return max(0, cost_remaining - qty_remaining * nrv_per_unit)


def writedown_delta(cost_remaining: int, qty_remaining: int, current: int, nrv_per_unit: int) -> int:
    """Positive is a new writedown, negative a reversal; a reversal can never exceed the current writedown."""
    _nonneg(current)
    if current > cost_remaining:
        raise NrvError("الهبوط الحالي أكبر من تكلفة الطبقة")
    return target_writedown(cost_remaining, qty_remaining, nrv_per_unit) - current


def release(writedown_remaining: int, qty_remaining: int, take: int) -> int:
    """Writedown share released by consuming take units; the last units absorb the rounding rest."""
    _nonneg(writedown_remaining)
    return costing.slice_cost(writedown_remaining, qty_remaining, take)


def return_share(allocation_qty: int, released: int, already_returned: int, qty: int) -> int:
    """Share of an allocation's released writedown that belongs to the next qty returned units."""
    _nonneg(released)
    parts = costing.take_units([("a", allocation_qty, released)], already_returned, qty)
    return sum(v for _, _, v in parts)


def restore_on_return(cost_returned: int, qty: int, released: int, nrv_in_force: int | None) -> Restore:
    """Re-establish the writedown from the NRV in force at the return; never above the historical cost."""
    _nonneg(cost_returned, qty, released)
    if nrv_in_force is None:
        restored = 0
    else:
        _nonneg(nrv_in_force)
        restored = min(cost_returned, max(0, cost_returned - qty * nrv_in_force))
    return Restore(restored, released - restored)
