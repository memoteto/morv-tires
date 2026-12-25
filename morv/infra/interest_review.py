"""Read-only review of installment interest by period: unrecognised, beyond the engine, or mis-dated."""
import sqlite3
from calendar import monthrange
from dataclasses import dataclass
from datetime import date

from morv.core import eir
from morv.infra import installments
from morv.infra import interest_recognition as engine
from morv.infra.schedule_cache import SHARED
from morv.infra import ledger

READY = "ready"            # the engine can post it from the installments screen
BLOCKED = "blocked"        # the engine refuses this contract/month; needs a decision, never auto-posted
MISDATED = "misdated"      # recognised, but dated after the end of the range, so that range lacks the income


@dataclass(frozen=True)
class Item:
    contract_id: int
    number: str
    period: str
    amount: int | None
    status: str
    reason: str = ""


def month_end(period: str) -> date:
    year, month = int(period[:4]), int(period[5:7])
    return date(year, month, monthrange(year, month)[1])


def default_through(today: date | None = None) -> str:
    """Last day of the previous month: the newest month that is fully over."""
    return date.fromordinal((today or date.today()).replace(day=1).toordinal() - 1).isoformat()


def _periods(start: str, last_due: str) -> list[str]:
    year, month = int(start[:4]), int(start[5:7])
    out = []
    while f"{year:04d}-{month:02d}" <= last_due[:7]:
        out.append(f"{year:04d}-{month:02d}")
        month += 1
        if month > 12:
            year, month = year + 1, 1
    return out


def _scheduled(con: sqlite3.Connection, contract_id: int, period: str, schedules=None) -> int | None:
    """Scheduled interest of a month even when the engine refuses it; None if it cannot be computed."""
    try:
        _id, start, financed = con.execute(
            "SELECT id, contract_date, financed FROM installment_contracts WHERE id=?", (contract_id,)).fetchone()
        rows = con.execute("SELECT due_date, amount FROM installment_rows WHERE contract_id=? ORDER BY no",
                           (contract_id,)).fetchall()
        key = (financed, start, tuple(rows))
        if schedules is None:
            schedule = eir.calculate(financed, start, rows)
        else:
            schedule = schedules.get(key)
            if schedule is None:
                schedule = schedules[key] = eir.calculate(financed, start, rows)
        return {m.period: m.interest for m in schedule.months}.get(period)
    except (eir.EirError, TypeError, ValueError):
        return None


def _contract_items(con: sqlite3.Connection, through: str, *, schedule_cache=None):
    """Yield the same READY/BLOCKED items used by the recognition dialog, stopping on demand."""
    schedules = SHARED if schedule_cache is None else schedule_cache
    contracts = con.execute(
        "SELECT id, number, contract_date FROM installment_contracts "
        "WHERE contract_date <= ? ORDER BY id", (through,))
    for cid, number, start in contracts:
        cancelled = installments.cancellation(con, cid)
        if cancelled and cancelled[1] <= through:
            continue            # settled by a full return on or before the end: nothing is left to recognise
        # Until its cancellation date the contract counts as live; the engine refuses it, so its months before then
        # block unless they were recognised in time.
        recognised = {r[0] for r in con.execute("SELECT period FROM active_interest_recognitions WHERE contract_id=?",
                                                (cid,))} if cancelled else ()
        last_due = con.execute("SELECT max(due_date) FROM installment_rows WHERE contract_id=?",
                               (cid,)).fetchone()[0] or start
        simulated: dict[str, int] = {}
        for period in _periods(start, last_due):
            end = month_end(period)
            if end.isoformat() > through:
                break
            if period in recognised:
                continue
            try:
                state = engine.evaluate(con, cid, period, end, simulated, _schedule_cache=schedules)
            except engine.RecognitionError as exc:
                yield Item(cid, number, period, _scheduled(con, cid, period, schedules), BLOCKED, str(exc))
                break
            if state[0] == "ready":
                simulated[period] = state[1]
                yield Item(cid, number, period, state[1], READY)


def has_dialog_items(con: sqlite3.Connection, through: str, *, schedule_cache=None) -> bool:
    """Does the recognition dialog have a ready or blocked month? No full review is built."""
    return next(_contract_items(con, through, schedule_cache=schedule_cache), None) is not None


def review(con: sqlite3.Connection, through: str, *, schedule_cache=None) -> list[Item]:
    """Interest of months ending on or before `through` that is not yet in the ledger, or sits after it."""
    items = list(_contract_items(con, through, schedule_cache=schedule_cache))
    for rcid, rnumber, period, amount, entry_date in con.execute(
            "SELECT r.contract_id, c.number, r.period, r.amount, r.entry_date FROM active_interest_recognitions r "
            "JOIN installment_contracts c ON c.id = r.contract_id ORDER BY r.contract_id, r.period"):
        if month_end(period).isoformat() <= through < entry_date:
            items.append(Item(rcid, rnumber, period, amount, MISDATED, f"مرحّل بتاريخ {entry_date}"))
    return items


@dataclass(frozen=True)
class PostResult:
    posted: int
    failed: tuple[str, ...]


def post_ready(con: sqlite3.Connection, by, items: list[Item]) -> PostResult:
    """Post READY months dated at month end; a refusal stops only that contract's later months."""
    posted, failed, stopped = 0, [], set()
    for it in sorted((i for i in items if i.status == READY), key=lambda i: (i.contract_id, i.period)):
        if it.contract_id in stopped:
            continue
        try:
            engine.recognise_month(con, by, contract_id=it.contract_id, period=it.period,
                                   entry_date=month_end(it.period).isoformat())
            posted += 1
        except (engine.RecognitionError, ledger.LedgerError) as exc:
            stopped.add(it.contract_id)
            failed.append(f"{it.number} {it.period}: {exc}")
    return PostResult(posted, tuple(failed))
