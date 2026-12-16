"""Balance sheet as of a date from posted ledger lines; the cumulative unclosed result is shown apart."""
import sqlite3
from dataclasses import dataclass

from morv.core.money import fmt
from morv.core.text import account_display_name
from morv.infra import supplier_statement
from morv.infra.db.connection import read_snapshot

RESULT_LABEL = "نتيجة الأعمال المتراكمة غير المقفلة"
CLEARING = "3500"
CARD_BANK = "1220"
SUPPLIERS = "2110"
KIND_OF_PREFIX = {"1": "asset", "2": "liability", "3": "equity", "4": "revenue", "5": "expense"}
CARD_NOTE = "قد يشمل بطاقات غير مسوّاة"
CARD_FOOTNOTE = ("ملاحظة بنك البطاقات (1220): رصيد بنكي؛ لا يوجد حساب لمستحقات البطاقات غير المسوّاة، "
                 "فإن وُجدت فهي ضمن هذا الرصيد")


@dataclass(frozen=True)
class Line:
    code: str
    name: str
    amount: int
    note: str = ""


@dataclass(frozen=True)
class Section:
    title: str
    lines: tuple[Line, ...]
    total: int


@dataclass(frozen=True)
class Statement:
    end: str
    assets: tuple[Section, ...]
    liabilities: tuple[Section, ...]
    equity: Section            # includes the unclosed result as its last line
    result: int
    assets_total: int
    liabilities_total: int
    difference: int            # assets - liabilities - equity; non-zero only if the ledger itself is unbalanced
    warnings: tuple[str, ...]


def _rows(con: sqlite3.Connection, end: str):
    return con.execute(
        "SELECT a.code, a.name, a.kind, a.normal_side, a.parent_code, p.name, "
        "coalesce(sum(l.debit), 0), coalesce(sum(l.credit), 0) FROM journal_lines l "
        "JOIN journal_entries e ON e.id = l.entry_id JOIN accounts a ON a.code = l.account_code "
        "LEFT JOIN accounts p ON p.code = a.parent_code "
        "WHERE e.status = 'posted' AND e.entry_date <= ? GROUP BY a.code ORDER BY a.code", (end,)).fetchall()


def build(con: sqlite3.Connection, end: str) -> Statement:
    """Keep ledger totals and supplier balances in the same snapshot."""
    if con.in_transaction:
        return _build(con, end)
    with read_snapshot(con):
        return _build(con, end)


def _build(con: sqlite3.Connection, end: str) -> Statement:
    """Classification follows accounts.kind, never the code prefix; asset balances are debit minus credit."""
    groups: dict[str, dict[str, list[Line]]] = {"asset": {}, "liability": {}, "equity": {}}
    names: dict[str, str] = {}
    result, warnings = 0, []
    for code, name, kind, side, parent, parent_name, debit, credit in _rows(con, end):
        if KIND_OF_PREFIX.get(code[:1]) != kind:
            warnings.append(f"الحساب {code} مصنف خلافًا لمجموعته؛ راجع دليل الحسابات")
        if kind in ("revenue", "expense"):
            result += credit - debit      # revenue adds, expense subtracts
            continue
        amount = (debit - credit) if kind == "asset" else (credit - debit)
        if code == SUPPLIERS and kind == "liability":
            parties = supplier_statement.balances_as_of(con, end)
            if None in parties or sum(parties.values()) != amount:
                warnings.append("حساب الموردين 2110: تعذر فصل الأرصدة حسب المورد؛ راجع الدفتر قبل اعتماد القائمة")
            else:
                advances = sum(-value for value in parties.values() if value < 0)
                amount = sum(value for value in parties.values() if value > 0)
                if advances:
                    title = "أصول متداولة أخرى"
                    names[title] = "15"
                    groups["asset"].setdefault(title, []).append(
                        Line(code, "دفعات مقدمة للموردين", advances, "إعادة تصنيف للعرض فقط من حساب 2110"))
        if amount == 0:
            continue
        name = account_display_name(code, name)
        note = ""
        if kind == "equity":
            note = "يخصم من حقوق الملكية" if amount < 0 else ""
        elif (amount > 0) != ((side == "debit") == (kind == "asset")):
            note = "رصيد على غير طبيعته"
            warnings.append(f"الحساب {code} {name}: رصيد على غير طبيعته")
        if code == CARD_BANK:
            note = CARD_NOTE
        if code == CLEARING:
            note = "تحذير: يجب أن يكون صفرًا"
            warnings.append(f"الحساب الانتقالي {CLEARING} رصيده {fmt(abs(amount))} ويجب أن يكون صفرًا؛ "
                            "لا تُعتمد القائمة قبل تسويته")
        title = parent_name or name
        names[title] = parent or code
        groups[kind].setdefault(title, []).append(Line(code, name, amount, note))

    def sections(kind: str) -> tuple[Section, ...]:
        return tuple(Section(title, tuple(lines), sum(x.amount for x in lines))
                     for title, lines in sorted(groups[kind].items(), key=lambda kv: names[kv[0]]))

    assets, liabilities = sections("asset"), sections("liability")
    equity_lines = tuple(line for _t, lines in groups["equity"].items() for line in lines)
    equity_lines += (Line("", RESULT_LABEL, result, "تراكمية منذ بداية التشغيل"),)
    equity = Section("حقوق الملكية", equity_lines, sum(x.amount for x in equity_lines))
    assets_total = sum(s.total for s in assets)
    liabilities_total = sum(s.total for s in liabilities)
    return Statement(end, assets, liabilities, equity, result, assets_total, liabilities_total,
                     assets_total - liabilities_total - equity.total, tuple(warnings))


def table_rows(s: Statement):
    """Rows of (kind, code, name, amount, note) in reading order; warnings come first."""
    rows = []
    if s.difference:
        rows.append(("head", "", f"المعادلة غير متحققة؛ الفرق {fmt(abs(s.difference))}",
                     None, ""))
    rows += [("head", "", f"تنبيه: {w}", None, "") for w in s.warnings]
    for title, sections, total_label, total in (("الأصول", s.assets, "إجمالي الأصول", s.assets_total),
                                                ("الالتزامات", s.liabilities, "إجمالي الالتزامات", s.liabilities_total)):
        rows.append(("head", "", title, None, ""))
        for section in sections:
            rows.append(("head", "", section.title, None, ""))
            rows += [("line", x.code, x.name, x.amount, x.note) for x in section.lines]
            if len(section.lines) > 1:
                rows.append(("total", "", f"إجمالي {section.title}", section.total, ""))
        rows.append(("grand", "", total_label, total, ""))
    rows.append(("head", "", s.equity.title, None, ""))
    rows += [("line", x.code, x.name, x.amount, x.note) for x in s.equity.lines]
    rows.append(("grand", "", "إجمالي حقوق الملكية", s.equity.total, ""))
    rows.append(("grand", "", "إجمالي الالتزامات وحقوق الملكية", s.liabilities_total + s.equity.total, ""))
    if any(x.code == CARD_BANK for sec in s.assets for x in sec.lines):
        rows.append(("line", "", CARD_FOOTNOTE, None, ""))
    return rows
