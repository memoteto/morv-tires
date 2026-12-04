"""Profit distributions and their reversals, checked line by line against the actual journal entries."""
import sqlite3
from dataclasses import dataclass, field

from morv.infra.profit import EARNINGS, RESERVE_ACCOUNT

TYPE_TEXT = {"distribution": "توزيع", "reversal": "عكس توزيع"}


@dataclass(frozen=True)
class Share:
    partner: str
    account: str
    bp: int
    amount: int      # signed: negative on a reversal


@dataclass(frozen=True)
class Doc:
    number: str
    day: str
    kind: str
    from_date: str
    through_date: str
    period_net: int | None     # only the original distribution carries it; a reversal would count it twice
    reserve: int               # signed
    amount: int                # signed
    original: str
    shares: tuple[Share, ...]
    problems: tuple[str, ...] = field(default=())


@dataclass(frozen=True)
class Statement:
    start: str
    end: str
    docs: tuple[Doc, ...]

    @property
    def problems(self) -> tuple[str, ...]:
        return tuple(p for d in self.docs for p in d.problems)

    @property
    def net_amount(self) -> int:
        return sum(d.amount for d in self.docs)

    @property
    def net_reserve(self) -> int:
        return sum(d.reserve for d in self.docs)


def _expected(sign: int, amount: int, reserve: int, shares: list[tuple[str, int]]) -> dict[str, tuple[int, int]]:
    """Debit and credit per account a distribution entry (sign 1) or its reversal (-1) must hold."""
    lines = {EARNINGS: (amount + reserve, 0)}
    if reserve:
        lines[RESERVE_ACCOUNT] = (0, reserve)
    lines.update({account: (0, part) for account, part in shares if part})
    return lines if sign > 0 else {a: (c, d) for a, (d, c) in lines.items()}


def _actual(con: sqlite3.Connection, entry_id: int) -> dict[str, tuple[int, int]]:
    return {a: (d, c) for a, d, c in con.execute(
        "SELECT account_code, sum(debit), sum(credit) FROM journal_lines WHERE entry_id = ? GROUP BY account_code",
        (entry_id,))}


def build(con: sqlite3.Connection, start: str, end: str) -> Statement:
    docs = []
    for (doc_id, number, kind, from_date, through_date, period_net, reserve, amount, origin_id, original,
         day, entry_id, status, source, source_id) in con.execute(
            "SELECT d.id, d.number, d.kind, d.from_date, d.through_date, d.period_net, d.reserve_amount, d.amount, "
            "d.reverses_id, o.number, e.entry_date, e.id, e.status, e.source_type, e.source_id "
            "FROM profit_distributions d JOIN journal_entries e ON e.id = d.journal_entry_id "
            "LEFT JOIN profit_distributions o ON o.id = d.reverses_id "
            "WHERE e.entry_date BETWEEN ? AND ? ORDER BY e.entry_date, d.id", (start, end)).fetchall():
        sign = -1 if kind == "reversal" else 1
        raw = con.execute(
            "SELECT p.name, p.current_account, l.share_bp, l.amount FROM profit_distribution_lines l "
            "JOIN partners p ON p.id = l.partner_id WHERE l.distribution_id = ? AND l.amount > 0 ORDER BY p.id",
            (origin_id or doc_id,)).fetchall()
        problems = []
        if (status, source, source_id) != ("posted", "profit_distribution", doc_id):
            problems.append("قيد المستند غير مرحّل أو غير مرتبط به")
        if sum(a for *_x, a in raw) != amount:
            problems.append("مجموع حصص الشركاء لا يساوي المبلغ")
        if _actual(con, entry_id) != _expected(sign, amount, reserve, [(acc, a) for _n, acc, _b, a in raw]):
            problems.append("سطور القيد لا تطابق المستند")
        docs.append(Doc(number, day, kind, from_date, through_date, period_net if sign > 0 else None,
                        sign * reserve, sign * amount, original or "",
                        tuple(Share(n, acc, bp, sign * a) for n, acc, bp, a in raw),
                        tuple(f"{number}: {p}" for p in problems)))
    return Statement(start, end, tuple(docs))


def _bp(bp: int) -> str:
    return f"{bp // 100}.{bp % 100:02d}%"


def table_rows(s: Statement) -> list[tuple]:
    rows = [("head", (f"تنبيه: ⁦{p.split(': ', 1)[0]}⁩: {p.split(': ', 1)[1]}", "", "", "", "", "", "", ""))
            for p in s.problems]
    for d in s.docs:
        period = f"{d.from_date} → {d.through_date}"
        rows.append(("head", (d.number, d.day, TYPE_TEXT[d.kind], period if not d.original else f"يعكس {d.original}",
                              d.period_net, "", "", d.amount)))
        if d.reserve:
            rows.append(("line", ("", "", "", "", None, "الاحتياطي", "", d.reserve)))
        rows += [("line", ("", "", "", "", None, sh.partner, _bp(sh.bp), sh.amount)) for sh in d.shares]
    if s.docs:
        rows.append(("grand", ("", "", "", "", None, "صافي الموزَّع بعد العكس", "", s.net_amount)))
        rows.append(("total", ("", "", "", "", None, "صافي الاحتياطي", "", s.net_reserve)))
        names: dict[str, int] = {}
        for d in s.docs:
            for sh in d.shares:
                names[sh.partner] = names.get(sh.partner, 0) + sh.amount
        rows += [("total", ("", "", "", "", None, f"صافي حصة {name}", "", total)) for name, total in sorted(names.items())]
    return rows
