"""Stable key and validated byte encoding of EIR schedules for the persistent cache."""
import hashlib
import json
from datetime import date
from decimal import Decimal, localcontext

from morv.core import eir

# Bump with any change to eir.calculate so stored schedules stop matching their keys.
VERSION = 1
MAX_BODY = 16_384
_PV_TOLERANCE = Decimal("0.000001")


class CorruptSchedule(ValueError):
    pass


def schedule_key(financed: int, start: str, rows) -> bytes:
    body = json.dumps([VERSION, financed, start, [[due, amount] for due, amount in rows]], separators=(",", ":"))
    return hashlib.sha256(body.encode("ascii")).digest()


def encode(schedule: eir.EirSchedule) -> tuple[bytes, bytes]:
    """Return the JSON body and its sha256 digest; only dates and integer piasters are stored."""
    body = json.dumps(
        [VERSION, schedule.contract_date, schedule.financed, schedule.markup, str(schedule.annual_rate),
         [[c.due_date, c.amount, c.interest, c.principal, c.closing_balance] for c in schedule.cashflows],
         [[m.period, m.interest] for m in schedule.months]], separators=(",", ":")).encode("ascii")
    return body, hashlib.sha256(body).digest()


def _int(value) -> int:
    if type(value) is not int:
        raise CorruptSchedule("not an integer")
    return value


def _day(value) -> date:
    try:
        if type(value) is not str or len(value) != 10:
            raise ValueError
        return date.fromisoformat(value)
    except ValueError:
        raise CorruptSchedule("bad date") from None


def _month(value) -> None:
    if type(value) is not str or len(value) != 7:
        raise CorruptSchedule("bad period")
    _day(value + "-01")


def decode(body: bytes, digest: bytes, financed: int, start: str, rows) -> eir.EirSchedule:
    """Rebuild a schedule, proving it belongs to these inputs and is internally consistent."""
    if type(body) is not bytes or type(digest) is not bytes:
        raise CorruptSchedule("stored value has the wrong type")
    if len(body) > MAX_BODY or hashlib.sha256(body).digest() != digest:
        raise CorruptSchedule("digest mismatch")
    try:
        version, contract_date, fin, markup, rate_text, cashflows, months = json.loads(body)
        rate = Decimal(rate_text)
        if version != VERSION or contract_date != start or fin != financed:
            raise CorruptSchedule("inputs differ")
        if not rate.is_finite() or rate < 0 or type(rate_text) is not str:
            raise CorruptSchedule("bad rate")
        rows = [(due, amount) for due, amount in rows]
        if _int(markup) != sum(amount for _, amount in rows) - financed or markup < 0:
            raise CorruptSchedule("markup differs")
        if [(c[0], c[1]) for c in cashflows] != rows:
            raise CorruptSchedule("instalments differ")
        paid = interest_sum = 0
        flows = []
        for due, amount, interest, principal, closing in cashflows:
            flows.append(eir.EirCashflow(_day(due).isoformat(), _int(amount), _int(interest), _int(principal), _int(closing)))
            paid += amount
            interest_sum += interest
            if interest + principal != amount or closing != financed + interest_sum - paid:
                raise CorruptSchedule("cash flow chain broken")
        month_list, last = [], ""
        for period, interest in months:
            _month(period)
            if period <= last:
                raise CorruptSchedule("months not increasing")
            last = period
            month_list.append(eir.EirMonth(period, _int(interest)))
        if interest_sum != markup or sum(m.interest for m in month_list) != markup:
            raise CorruptSchedule("interest totals differ")
        _check_rate(rate, financed, start, rows)
        schedule = eir.EirSchedule(contract_date, financed, markup, rate, tuple(flows), tuple(month_list))
        # The periods and each month's interest must be exactly what the stored rate produces.
        if eir.rebuild(financed, start, rows, rate) != schedule:
            raise CorruptSchedule("schedule differs from the one the stored rate produces")
    except (ValueError, TypeError, ArithmeticError, LookupError) as exc:
        if isinstance(exc, CorruptSchedule):
            raise
        raise CorruptSchedule(f"{type(exc).__name__}: {exc}") from exc
    return schedule


def _check_rate(rate: Decimal, financed: int, start: str, rows) -> None:
    """The stored rate must discount the instalments back to the financed amount."""
    if rate == 0:
        if sum(amount for _, amount in rows) != financed:
            raise CorruptSchedule("zero rate with markup")
        return
    origin = date.fromisoformat(start)
    with localcontext() as ctx:
        ctx.prec = 50
        factor = Decimal(1) + rate
        present = sum((Decimal(amount) / factor ** (Decimal((date.fromisoformat(due) - origin).days) / eir.DAY_BASIS)
                       for due, amount in rows), Decimal(0))
        if abs(present - financed) > _PV_TOLERANCE:
            raise CorruptSchedule("rate does not discount to the financed amount")
