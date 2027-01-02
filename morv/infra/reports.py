"""Report catalog: each report builds one uniform read-only Table from posted ledger data."""
import csv
import os
import re
import sqlite3
import tempfile
import threading
import time
from calendar import monthrange
from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path

from morv.core import item_kinds, report_access
from morv.core.money import fmt
from morv.core.sales_rules import PAYMENT_ACCOUNT
from morv.core.text import account_display_name
from morv.core import dot as dot_rules
from morv.infra import (installment_report, installment_view, inventory_report, profit_report, purchase_report, balance_sheet as balance_sheet_report, bank_report, cash_flow as cash_flow_report, customer_receipts,
                        deposit_report, distribution_report, income_statement, stock_asof, suspended_balances, users)
from morv.infra.db.connection import read_snapshot
from morv.infra import item_kind_sql, lot_dot, old_goods, quantity_corrections, tax_settings, tradein_report

TEXT, CODE, MONEY, DATE = "text", "code", "money", "date"
# The catalogue in reading order, grouped: a flat list of twenty mixed reports is not scannable,
# and a new report has to join a group instead of landing at the end.
GROUPS = (("المالية", ("income", "balance_sheet", "cash_flow", "trial", "journal", "ledger", "partner", "suspended", "vat", "vat_differences", "partner_distributions")),
          ("المبيعات", ("daily_sales", "sales_profit", "top_items", "returns", "tradein_profitability")),
          ("المشتريات والمخزون", ("purchases", "purchase_returns", "supplier_performance", "stock_valuation", "reorder_level", "slow_moving", "dot_ages", "inventory_turnover", "count_variances", "item_card")),
          ("ذمم العملاء والموردين", ("credit_aging", "aging", "installment_expected", "installment_efficiency", "installment_late", "installment_interest", "deposit_balances", "suppliers", "supplier_aging")),
          ("الخزينة", ("collections", "expenses", "cash_count_history", "bank_reconciliations")))
KEYS = tuple(key for _group, keys in GROUPS for key in keys)
TITLES = {"vat": "ضريبة القيمة المضافة", "vat_differences": "تفاصيل فروق الضريبة", "income": "قائمة الدخل", "balance_sheet": "قائمة المركز المالي", "cash_flow": "قائمة التدفقات النقدية", "daily_sales": "ملخص المبيعات اليومي", "top_items": "الأصناف الأكثر مبيعًا",
          "sales_profit": "المبيعات وربحية الأصناف", "slow_moving": "الأصناف بطيئة الحركة",
          "journal": "دفتر اليومية", "trial": "ميزان المراجعة", "ledger": "دفتر الأستاذ",
          "aging": "أعمار ديون التقسيط", "installment_expected": "التحصيل المتوقع للأقساط",
          "installment_efficiency": "كفاءة تحصيل الأقساط", "installment_late": "العقود المتأخرة",
          "installment_interest": "فوائد التقسيط غير المعترف بها", "credit_aging": "أعمار ديون البيع الآجل",
          "suppliers": "أرصدة الموردين", "partner": "كشف حساب الشريك",
          "suspended": "الأرصدة المعلّقة", "stock_valuation": "تقييم المخزون", "expenses": "المصروفات حسب البند",
          "cash_count_history": "سجل إقفال الصندوق وجرد الخزنة",
          "collections": "المقبوضات", "purchases": "المشتريات حسب المورد والصنف", "purchase_returns": "مرتجعات المشتريات", "supplier_performance": "أداء الموردين", "returns": "مرتجعات البيع",
          "supplier_aging": "أعمار مستحقات الموردين", "item_card": "بطاقة الصنف", "reorder_level": "حد إعادة الطلب", "dot_ages": "أعمار الإطارات حسب DOT",
          "tradein_profitability": "ربحية فواتير البيع",
          "inventory_turnover": "دوران المخزون", "count_variances": "فروقات تسويات الجرد",
          "deposit_balances": "أرصدة عربون العملاء", "bank_reconciliations": "سجل المطابقات البنكية",
          "partner_distributions": "توزيعات أرباح الشركاء"}
NEEDS_PARAM = {"credit_aging": "aging_scope", "supplier_aging": "aging_scope", "sales_profit": "group", "bank_reconciliations": "bank", "ledger": "account", "partner": "partner", "slow_moving": "days", "item_card": "item", "purchases": "purchase_group", "tradein_profitability": "exchange"}   # one choice from param_choices
IDLE_DAYS = (30, 60, 90, 180, 365)
DEFAULT_IDLE_DAYS = 90
JOURNAL_LIMIT = 3000


@dataclass(frozen=True)
class Table:
    key: str
    title: str
    subtitle: str
    headers: tuple[str, ...]
    kinds: tuple[str, ...]                   # one of TEXT/CODE/MONEY/DATE per column
    rows: tuple[tuple[str, tuple], ...]      # (row kind: head/line/total/grand, cells)
    stretch: int = 0                         # the column that takes the spare width
    centered: tuple[int, ...] = ()           # columns printed centred under their headings


WHOLE, PERCENT = "whole", "percent"
# Columns of a report that hold a count or a percentage as text, declared per report and header so Excel gets real numbers.
# Codes, barcodes, phones and document numbers are never listed; a cell that is not a plain number stays text.
TYPED_COLUMNS: dict[str, dict[str, str]] = {
    "daily_sales": {"الفواتير": WHOLE},
    "top_items": {"الترتيب": WHOLE, "الكمية الصافية": WHOLE, "النسبة": PERCENT, "التراكمي": PERCENT},
    "income": {"النسبة": PERCENT},
    "expenses": {"النسبة": PERCENT},
    "slow_moving": {"الرصيد": WHOLE, "أيام بلا بيع": WHOLE},
    "reorder_level": {"الرصيد المتاح": WHOLE, "الحد الأدنى": WHOLE, "العجز": WHOLE},
    "dot_ages": {"الكمية": WHOLE, "النسبة": PERCENT},
    "count_variances": {"زيادة (كمية)": WHOLE, "عجز (كمية)": WHOLE},
    "stock_valuation": {"الكمية": WHOLE},
    "purchases": {"الكمية": WHOLE, "الكمية السابقة": WHOLE},
    "purchase_returns": {"مرتجعات": WHOLE, "عكوس": WHOLE, "الكمية": WHOLE},
    "supplier_performance": {"الفواتير": WHOLE, "حصة المورد": PERCENT, "نسبة المرتجع": PERCENT, "كمية مرتجعة": WHOLE,
                             "منها لفواتير قبل الفترة": WHOLE},
    "returns": {"المرتجعات": WHOLE, "سليم": WHOLE, "معيب": WHOLE},
    "item_card": {"الكمية": WHOLE, "الرصيد": WHOLE},
    "sales_profit": {"الكمية الصافية": WHOLE, "الهامش": PERCENT, "تغير المبيعات": PERCENT, "تغير الربح": PERCENT},
    "installment_expected": {"الأقساط": WHOLE},
    "installment_late": {"الأقساط المتأخرة": WHOLE, "أيام التأخر": WHOLE},
}


# What still belongs above a report: its period and scope, extra balances, and anything that warns.
_HEADLINE_STARTS = ("من ", "حتى ", "مقارنة ", "الرصيد في", "الرصيد الحالي", "رأس المال", "أساس التصنيف")
_HEADLINE_ALERTS = ("تحذير", "لا يطابق", "غير متواز", "تنبيه", "أول ", "غير مشمول", "1430", "1420")
_HEADLINE_SCOPES = tuple(label for _key, label in tradein_report.EXCHANGE_CHOICES)


def headline(table: Table) -> str:
    """The subtitle as shown and printed: a catalogue report drops its explanatory parts."""
    if table.key not in KEYS:
        return table.subtitle
    return " · ".join(p for p in table.subtitle.split(" · ")
                      if p.startswith(_HEADLINE_STARTS) or p in _HEADLINE_SCOPES or p.endswith(" قيدًا")
                      or any(word in p for word in _HEADLINE_ALERTS))


def typed_columns(table: Table) -> tuple[str | None, ...]:
    """Per column: WHOLE, PERCENT or None for the report's declared count and percentage columns."""
    declared = TYPED_COLUMNS.get(table.key, {})
    return tuple(declared.get(header) for header in table.headers)


class ReportError(ValueError):
    pass


def account_choices(con: sqlite3.Connection) -> list[tuple[str, str]]:
    return [(code, f"{code} {account_display_name(code, name)}") for code, name in con.execute(
        "SELECT code, name FROM accounts WHERE postable = 1 ORDER BY code")]


def param_choices(con: sqlite3.Connection, key: str) -> list[tuple[str, str]]:
    if key in ("credit_aging", "supplier_aging"):
        return [("all", "كل الأرصدة"), ("due", "المستحق فقط")]
    if key == "partner":
        return list(con.execute("SELECT current_account, name FROM partners ORDER BY name"))
    if key == "bank_reconciliations":
        return bank_report.choices(con)
    if key == "sales_profit":
        return list(profit_report.CHOICES)
    if key == "tradein_profitability":
        return list(tradein_report.EXCHANGE_CHOICES)
    if key == "purchases":
        return list(purchase_report.GROUP_CHOICES)
    if key == "slow_moving":
        return [(str(d), f"{d} يومًا") for d in IDLE_DAYS]
    if key == "item_card":
        return [(str(i), f"{c} · {n}") for i, c, n in con.execute(
            f"SELECT id, code, name FROM items WHERE kind IN {item_kind_sql.in_list()} ORDER BY code")]
    return account_choices(con)


def _range(start: str, end: str) -> tuple[str, str]:
    try:
        start, end = date.fromisoformat((start or "").strip()).isoformat(), date.fromisoformat((end or "").strip()).isoformat()
    except ValueError as e:
        raise ReportError("تاريخ غير صالح؛ اكتبه بصيغة YYYY-MM-DD") from e
    if start > end:
        raise ReportError("تاريخ البداية بعد تاريخ النهاية")
    return start, end


def previous_range(start: str, end: str) -> tuple[str, str]:
    """Same span a month or year earlier when inside one; otherwise an equal span just before."""
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    if s.year < 2:
        raise ReportError("لا توجد فترة سابقة لهذه الفترة")
    if s.day == 1 and (e.year, e.month) == (s.year, s.month):
        last_prev = s - timedelta(days=1)
        return last_prev.replace(day=1).isoformat(), last_prev.replace(day=min(e.day, last_prev.day)).isoformat()
    if (s.month, s.day) == (1, 1) and e.year == s.year:
        py = s.year - 1
        return date(py, 1, 1).isoformat(), date(py, e.month, min(e.day, monthrange(py, e.month)[1])).isoformat()
    span = (e - s).days
    prev_end = s - timedelta(days=1)
    return (prev_end - timedelta(days=span)).isoformat(), prev_end.isoformat()


def _aligned(current: income_statement.Statement, prior: income_statement.Statement):
    """Both statements with the union of accounts, so their flat rows line up one to one."""
    def merge(a, b):
        names = {line.code: line.name for line in (*a, *b)}
        amounts = {line.code: line.amount for line in a}
        return tuple(income_statement.Line(c, names[c], amounts.get(c, 0)) for c in sorted(names))
    out = []
    for st, other in ((current, prior), (prior, current)):
        out.append(replace(st, revenue=merge(st.revenue, other.revenue),
                           cost_of_sales=merge(st.cost_of_sales, other.cost_of_sales),
                           expenses=merge(st.expenses, other.expenses)))
    return out


def income(con, start: str, end: str, compare: bool = False) -> Table:
    start, end = _range(start, end)
    current = income_statement.build(con, start, end)
    if not compare:
        rows = tuple((kind, (code, name, amount)) for _i, kind, code, name, amount
                     in income_statement.table_rows(current))
        return Table("income", TITLES["income"], f"من {start} إلى {end}", ("الحساب", "البند", "المبلغ"),
                     (CODE, TEXT, MONEY), rows, 1)
    p_start, p_end = previous_range(start, end)
    cur, prev = _aligned(current, income_statement.build(con, p_start, p_end))
    rows, in_suspense = [], False
    for a, b in zip(income_statement.table_rows(cur), income_statement.table_rows(prev), strict=True):
        _i, kind, code, name, amount = a
        in_suspense = in_suspense or name.startswith("أرصدة معلّقة")
        if amount is None:
            rows.append((kind, (code, name, None, None, None, "")))
        elif in_suspense and kind == "line":
            rows.append((kind, (code, name, amount, None, None, "")))      # balances, not period activity
        else:
            before = b[4]
            rows.append((kind, (code, name, amount, before, amount - before, _bp_text(amount - before, abs(before)))))
    return Table("income", TITLES["income"], f"من {start} إلى {end} مقارنة بـ {p_start} إلى {p_end}",
                 ("الحساب", "البند", "الفترة", "الفترة السابقة", "التغيّر", "النسبة"),
                 (CODE, TEXT, MONEY, MONEY, MONEY, CODE), tuple(rows), 1)


def balance_sheet(con, end: str) -> Table:
    _s, end = _range("0001-01-01", end)
    s = balance_sheet_report.build(con, end)
    if s.difference:
        note = f"غير متوازنة: الفرق {fmt(abs(s.difference))}"
    else:
        note = "متوازنة حسابيًا: الأصول = الالتزامات + حقوق الملكية"
    if s.warnings:
        note += f" · فيها {len(s.warnings)} تنبيه محاسبي؛ لا تُعتمد قبل مراجعته"
    rows = tuple((kind, (code, name, amount, text)) for kind, code, name, amount, text
                 in balance_sheet_report.table_rows(s))
    return Table("balance_sheet", TITLES["balance_sheet"], f"حتى {end} · {note}",
                 ("الحساب", "البند", "المبلغ", "ملاحظة"), (CODE, TEXT, MONEY, TEXT), rows, 3)


def cash_flow(con, start: str, end: str) -> Table:
    start, end = _range(start, end)
    s = cash_flow_report.build(con, start, end)
    note = "يطابق الدفتر" if s.difference == 0 else f"لا يطابق الدفتر: الفرق {fmt(abs(s.difference))}"
    if s.warnings:
        note += f" · فيه {len(s.warnings)} تنبيه؛ لا يُعتمد قبل مراجعته"
    rows = tuple((kind, cells) for kind, *cells in cash_flow_report.table_rows(s))
    return Table("cash_flow", TITLES["cash_flow"], f"من {start} إلى {end} · {note}",
                 ("البند", "مقبوضات", "مدفوعات", "الصافي"), (TEXT, MONEY, MONEY, MONEY),
                 tuple((k, tuple(c)) for k, c in rows), 0)


def deposit_balances(con, end: str) -> Table:
    _s, end = _range("0001-01-01", end)
    s = deposit_report.build(con, end)
    note = "يطابق حساب 2340" if s.difference == 0 else f"لا يطابق حساب 2340: الفرق {fmt(abs(s.difference))}"
    return Table("deposit_balances", TITLES["deposit_balances"], f"حتى {end} · {note}",
                 ("العميل", "المحصَّل", "المطبَّق", "المردود", "أثر العكس", "الرصيد"),
                 (TEXT, MONEY, MONEY, MONEY, MONEY, MONEY), tuple(deposit_report.table_rows(s)), 0)


def bank_reconciliations(con, account: str, start: str, end: str) -> Table:
    start, end = _range(start, end)
    if account not in ("", bank_report.ALL, *bank_report.ACCOUNTS):
        raise ReportError("اختر حسابًا بنكيًا")
    rows = bank_report.rows(con, account, start, end)
    return Table("bank_reconciliations", TITLES["bank_reconciliations"],
                 f"من {start} إلى {end} · {len(rows)} سجل · الأرصدة كما حُفظت وقت المطابقة",
                 ("المستند", "الحساب", "النوع", "تاريخ الكشف", "تاريخ التسجيل", "رصيد الكشف", "رصيد البرنامج",
                  "الفرق", "يلغي", "المرجع والبيان"),
                 (CODE, TEXT, TEXT, DATE, DATE, MONEY, MONEY, MONEY, CODE, TEXT),
                 tuple(("line", tuple(r)) for r in rows), 9)


def partner_distributions(con, start: str, end: str) -> Table:
    start, end = _range(start, end)
    s = distribution_report.build(con, start, end)
    note = "القيود تطابق المستندات" if not s.problems else f"فيه {len(s.problems)} تنبيه؛ لا يُعتمد قبل مراجعته"
    return Table("partner_distributions", TITLES["partner_distributions"],
                 f"من {start} إلى {end} · {len(s.docs)} مستند · {note}",
                 ("المستند", "التاريخ", "النوع", "الفترة", "صافي الفترة", "البند", "النسبة", "المبلغ"),
                 (CODE, DATE, TEXT, CODE, MONEY, TEXT, CODE, MONEY), tuple(distribution_report.table_rows(s)), 5)


def trial_balance(con, end: str) -> Table:
    """Debit and credit totals per account up to the end date; both totals must be equal."""
    _s, end = _range("0001-01-01", end)
    data = con.execute(
        "SELECT a.code, a.name, coalesce(sum(l.debit), 0), coalesce(sum(l.credit), 0) FROM accounts a "
        "JOIN journal_lines l ON l.account_code = a.code JOIN journal_entries e ON e.id = l.entry_id "
        "WHERE e.status = 'posted' AND e.entry_date <= ? GROUP BY a.code ORDER BY a.code", (end,)).fetchall()
    rows, debit_total, credit_total = [], 0, 0
    for code, name, debit, credit in data:
        net = debit - credit
        d, c = (net, 0) if net > 0 else (0, -net)
        rows.append(("line", (code, account_display_name(code, name), d, c)))
        debit_total, credit_total = debit_total + d, credit_total + c
    rows.append(("grand", ("", "الإجمالي", debit_total, credit_total)))
    note = "متوازن" if debit_total == credit_total else f"غير متوازن: الفرق {fmt(debit_total - credit_total)}"
    return Table("trial", TITLES["trial"], f"حتى {end} · {note}", ("الحساب", "اسم الحساب", "مدين", "دائن"),
                 (CODE, TEXT, MONEY, MONEY), tuple(rows), 1)


def account_statement(con, account: str, start: str, end: str) -> Table:
    start, end = _range(start, end)
    acc = con.execute("SELECT code, name, normal_side FROM accounts WHERE code = ? AND postable = 1",
                      (account,)).fetchone()
    if acc is None:
        raise ReportError("اختر حسابًا")
    sign = 1 if acc[2] == "debit" else -1             # the balance is shown on the account's normal side
    opening = sign * con.execute(
        "SELECT coalesce(sum(l.debit) - sum(l.credit), 0) FROM journal_lines l JOIN journal_entries e "
        "ON e.id = l.entry_id WHERE e.status = 'posted' AND l.account_code = ? AND e.entry_date < ?",
        (account, start)).fetchone()[0]
    rows = [("head", ("", "", "رصيد افتتاحي", 0, 0, opening))]
    balance, debit_total, credit_total = opening, 0, 0
    for day, doc, memo, debit, credit in con.execute(
            "SELECT e.entry_date, e.source_type || '#' || e.source_id, coalesce(e.memo, ''), l.debit, l.credit "
            "FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id WHERE e.status = 'posted' "
            "AND l.account_code = ? AND e.entry_date BETWEEN ? AND ? ORDER BY e.entry_date, e.id, l.line_no",
            (account, start, end)):
        balance += sign * (debit - credit)
        debit_total, credit_total = debit_total + debit, credit_total + credit
        rows.append(("line", (day, doc, memo, debit, credit, balance)))
    rows.append(("grand", ("", "", "الإجمالي والرصيد الختامي", debit_total, credit_total, balance)))
    return Table("ledger", f"{TITLES['ledger']} {acc[0]} {account_display_name(acc[0], acc[1])}", f"من {start} إلى {end}",
                 ("التاريخ", "المستند", "البيان", "مدين", "دائن", "الرصيد"),
                 (DATE, CODE, TEXT, MONEY, MONEY, MONEY), tuple(rows), 2)


def suspended(con) -> Table:
    r = suspended_balances.build(con)
    rows: list[tuple[str, tuple]] = [("head", ("", "", "", f"عجز غير مسوّى (مصروف): {fmt(r.shortage_total)}"))]
    rows += [("line", (d.day, d.source, d.number, f"{fmt(d.amount)} · {d.memo}")) for d in r.shortages]
    rows.append(("head", ("", "", "", f"زيادة قيد التحقيق (التزام): {fmt(r.overage_total)}")))
    rows += [("line", (d.day, d.source, d.number, f"{fmt(d.amount)} · {d.memo}")) for d in r.overages]
    rows.append(("head", ("", "", "", "شركاء جاريهم مدين: " + ("لا يوجد" if not r.partner_debts else ""))))
    rows += [("line", ("", "جاري شريك", d.name, fmt(d.amount))) for d in r.partner_debts]
    note = ""
    if r.shortage_drift or r.overage_drift:
        note = f" · تحذير: المستندات لا تطابق الدفتر (عجز {fmt(r.shortage_drift)}، زيادة {fmt(r.overage_drift)})"
    return Table("suspended", TITLES["suspended"], "للقراءة فقط" + note, ("التاريخ", "المصدر", "المرجع", "التفاصيل"),
                 (DATE, TEXT, CODE, TEXT), tuple(rows), 3)


def _count_entry_matches(con, source, doc_id, entry_id, difference, accounts, cancelled):
    cash, shortage, overage = accounts
    if not difference:
        return entry_id is None
    amount = abs(difference)
    expected = ([(shortage, amount, 0), (cash, 0, amount)] if difference < 0
                else [(cash, amount, 0), (overage, 0, amount)])
    if cancelled:
        expected = [(account, credit, debit) for account, debit, credit in expected]
    actual = con.execute(
        "SELECT l.account_code, l.debit, l.credit FROM journal_entries e JOIN journal_lines l ON l.entry_id=e.id "
        "WHERE e.id=? AND e.status='posted' AND e.source_type=? AND e.source_id=?",
        (entry_id, source, doc_id)).fetchall()
    return sorted(tuple(row) for row in actual) == sorted(expected)


def cash_count_history(con, start: str, end: str) -> Table:
    start, end = _range(start, end)
    records = []
    mismatches = 0
    for table, day_col, source, action, label, accounts in (
        ("cash_closings", "closing_date", "cash_closing", "cash.close", "إقفال الصندوق",
         ("1110", "5291", "2320")),
        ("safe_counts", "count_date", "safe_count", "safe.count", "جرد الخزنة",
         ("1130", "5292", "2330")),
    ):
        data = con.execute(
            f"SELECT c.id, c.{day_col}, c.number, c.kind, c.book_balance, c.counted, c.difference, "
            "c.memo, c.at, c.journal_entry_id, original.number, reversal.number, c.request_key, "
            "coalesce((SELECT a.username FROM audit_log a WHERE a.entity=? AND a.entity_id=c.id "
            "AND a.action=CASE WHEN c.kind='cancel' THEN ? ELSE ? END ORDER BY a.id LIMIT 1), "
            "u.username, '—') "
            f"FROM {table} c LEFT JOIN {table} original ON original.id=c.cancels_id "
            f"LEFT JOIN {table} reversal ON reversal.cancels_id=c.id "
            "LEFT JOIN users u ON u.id=c.user_id "
            f"WHERE c.{day_col} BETWEEN ? AND ? ORDER BY c.{day_col}, c.id",
            (source, action + ".cancel", action, start, end))
        for doc_id, day, number, kind, book, counted, diff, memo, at, entry, original, reversal, key, user in data:
            cancelled = kind == "cancel"
            matches = _count_entry_matches(con, source, doc_id, entry, diff, accounts, cancelled)
            mismatches += not matches
            state = "إلغاء" if cancelled else "ملغى" if reversal else "ساري"
            details = [label, f"المستخدم: {user}", f"وقت التسجيل: {at}"]
            if original:
                details.append(f"يلغي: {original}")
            if reversal:
                details.append(f"أُلغي بالمستند: {reversal}")
            if memo:
                details.append(f"السبب: {memo}")
            if source == "cash_closing" and not cancelled:
                handover = con.execute(
                    "SELECT number FROM treasury_movements WHERE request_key=?", (key + ":h",)).fetchone()
                if handover:
                    details.append(f"حركة تسليم مستقلة: {handover[0]}")
            if not matches:
                details.append("تحذير: قيد الفرق لا يطابق المستند")
            amounts = (None, None, None) if cancelled else (book, counted, diff)
            records.append((day, at, number, ("line", (day, number, state, *amounts, " · ".join(details)))))
    rows = tuple(r[3] for r in sorted(records, key=lambda r: r[:3], reverse=True))
    note = (f"تحذير: {mismatches} قيد فرق غير مطابق" if mismatches else "قيود الفروق تطابق المستندات")
    subtitle = (f"من {start} إلى {end} · {note} · الحالة الحالية؛ التاريخ تاريخ الإقفال أو الجرد، "
                "والفرق = العد − الرصيد الدفتري؛ الإلغاء لا يكرر مبالغ الأصل")
    return Table("cash_count_history", TITLES["cash_count_history"], subtitle,
                 ("التاريخ", "المستند", "الحالة", "الدفتري", "الفعلي", "الفرق", "التفاصيل"),
                 (DATE, CODE, TEXT, MONEY, MONEY, MONEY, TEXT), rows, 6)


def _bp_text(part: int, whole: int) -> str:
    """Percentage with one decimal from integers, empty when there is no base."""
    if whole <= 0:
        return ""
    tenths = (abs(part) * 1000 + whole // 2) // whole
    return f"{'-' if part < 0 else ''}{tenths // 10}.{tenths % 10}%"


def _change(current: int, previous: int) -> str:
    if previous > 0:
        return _bp_text(current - previous, previous) or "0.0%"
    return "جديد" if previous == 0 and current > 0 else ""


def sales_profit(con, start: str, end: str, group: str = "item", compare: bool = False) -> Table:
    """Sales and returns against real stock cost, grouped by item, brand, kind, size or customer."""
    start, end = _range(start, end)
    group = group or "item"
    if group not in profit_report.LEAD:
        raise ReportError("اختر طريقة التجميع")
    lead = profit_report.LEAD[group]
    lead_kinds = (CODE, TEXT) if group == "item" else (TEXT,)
    now = profit_report.collect(con, start, end, group)
    display = profit_report.display_labeler(con, group)
    notes = [f"من {start} إلى {end}", "المبيعات والمرتجعات والخصومات دون الضريبة", "التكلفة من تخصيص طبقات المخزون الفعلية"]
    if group in profit_report.CURRENT_CARD:
        notes.append("التجميع بحسب بيانات الصنف الحالية لا وقت البيع")
    if group == "customer":
        notes.append("مجمل الربح قبل المصروفات")
    if not compare:
        rows, total = [], profit_report.Figures()
        for key in sorted(now, key=display):
            f = now[key]
            rows.append(("line", (*display(key), str(f.qty), f.sales, f.returns, f.net_cost, f.profit, _bp_text(f.profit, f.net_sales), f.discount)))
            for name in total.__slots__:
                setattr(total, name, getattr(total, name) + getattr(f, name))
        rows.append(("grand", (*([""] * (len(lead) - 1)), "الإجمالي", "", total.sales, total.returns, total.net_cost, total.profit,
                               _bp_text(total.profit, total.net_sales), total.discount)))
        return Table("sales_profit", TITLES["sales_profit"], " · ".join(notes),
                     (*lead, "الكمية الصافية", "المبيعات", "المرتجعات", "التكلفة", "الربح", "الهامش", "الخصومات"),
                     (*lead_kinds, CODE, MONEY, MONEY, MONEY, MONEY, CODE, MONEY), tuple(rows), len(lead) - 1)
    p_start, p_end = previous_range(start, end)
    before = profit_report.collect(con, p_start, p_end, group)
    zero = profit_report.Figures()
    rows, sums = [], [0, 0, 0, 0]
    for key in sorted(set(now) | set(before), key=display):
        cur, prev = now.get(key, zero), before.get(key, zero)
        rows.append(("line", (*display(key), str(cur.qty), cur.net_sales, prev.net_sales, cur.net_sales - prev.net_sales,
                              _change(cur.net_sales, prev.net_sales), cur.profit, prev.profit, cur.profit - prev.profit,
                              _change(cur.profit, prev.profit))))
        sums = [sums[0] + cur.net_sales, sums[1] + prev.net_sales, sums[2] + cur.profit, sums[3] + prev.profit]
    rows.append(("grand", (*([""] * (len(lead) - 1)), "الإجمالي", "", sums[0], sums[1], sums[0] - sums[1], _change(sums[0], sums[1]),
                           sums[2], sums[3], sums[2] - sums[3], _change(sums[2], sums[3]))))
    notes.append(f"مقارنة بـ {p_start} إلى {p_end}")
    return Table("sales_profit", TITLES["sales_profit"], " · ".join(notes),
                 (*lead, "الكمية الصافية", "صافي المبيعات", "صافي المبيعات السابق", "فرق المبيعات", "تغير المبيعات",
                  "الربح", "الربح السابق", "فرق الربح", "تغير الربح"),
                 (*lead_kinds, CODE, MONEY, MONEY, MONEY, CODE, MONEY, MONEY, MONEY, CODE), tuple(rows), len(lead) - 1)


BUCKETS = ((0, "لم يحل"), (30, "1-30 يومًا"), (60, "31-60 يومًا"), (90, "61-90 يومًا"), (None, "أكثر من 90"))


def installment_aging(con, end: str) -> Table:
    """Unpaid instalment rows as of the end date, per contract, by how many days past due they are."""
    _s, end = _range("0001-01-01", end)
    today = date.fromisoformat(end)
    per: dict[str, list] = {}
    for number, name, due, remaining in con.execute(
            "SELECT c.number, cu.name, r.due_date, r.amount + r.tax - "
            "coalesce((SELECT sum(l.amount) FROM installment_line_events l "
            "WHERE l.row_id = r.id AND l.event_date <= ?), 0) - "
            "coalesce((SELECT sum(a.amount) FROM installment_return_allocations a JOIN sale_returns sr "
            "ON sr.id = a.return_id WHERE a.row_id = r.id AND sr.return_date <= ?), 0) "
            "FROM installment_rows r JOIN installment_contracts c ON c.id = r.contract_id "
            "JOIN customers cu ON cu.id = c.customer_id WHERE c.contract_date <= ? ORDER BY c.number, r.no",
            (end, end, end)):
        if remaining <= 0:
            continue
        late = (today - date.fromisoformat(due)).days
        idx = next(i for i, (limit, _t) in enumerate(BUCKETS) if limit is None or late <= limit)
        row = per.setdefault(number, [name, [0] * len(BUCKETS)])
        row[1][idx] += remaining
    rows = [("line", (number, name, *buckets, sum(buckets))) for number, (name, buckets) in per.items()]
    column_totals = [sum(r[1][2 + i] for r in rows) for i in range(len(BUCKETS) + 1)]
    rows.append(("grand", ("", "الإجمالي", *column_totals)))
    waiting = sum(1 for invoice in installment_view.invoices_without_contract(con) if invoice[3] <= end)
    count_text = {1: "فاتورة تقسيط واحدة", 2: "فاتورتا تقسيط"}.get(waiting, f"{waiting} فواتير تقسيط")
    note = (f" · {count_text} بانتظار استكمال العقد غير {'مشمولة' if waiting != 2 else 'مشمولتين'} هنا"
            if waiting else "")
    return Table("aging", TITLES["aging"], f"حتى {end} · حسب عمر القسط المستحق{note}",
                 ("العقد", "العميل", *(t for _l, t in BUCKETS), "الإجمالي"),
                 (CODE, TEXT, *([MONEY] * (len(BUCKETS) + 1))), tuple(rows), 1)


def installment_expected(con, start: str, end: str) -> Table:
    """Instalments falling due in the range by month and contract, with what is still open at the end date."""
    start, end = _range(start, end)
    rows: list[tuple[str, tuple]] = []
    month, grand = None, [0, 0, 0, 0]
    for m, number, customer, count, due, collected, remaining in installment_report.expected(con, start, end):
        if m != month:
            month = m
            rows.append(("head", (f"استحقاق {m}", "", "", "", "", "")))
        rows.append(("line", (number, customer, count, due, collected, remaining)))
        for i, v in enumerate((count, due, collected, remaining)):
            grand[i] += v
    rows.append(("grand", ("", "الإجمالي", *grand)))
    return Table("installment_expected", TITLES["installment_expected"],
                 f"أقساط تستحق من {start} إلى {end} · المحصَّل والمتبقي محسوبان حتى {end} بعد المرتجعات",
                 ("العقد", "العميل", "الأقساط", "المستحق", "المحصَّل", "المتبقي"),
                 (CODE, TEXT, CODE, MONEY, MONEY, MONEY), tuple(rows), 1)


def installment_efficiency(con, start: str, end: str) -> Table:
    """Share of the range's own dues collected inside it; arrears and early payments are shown apart."""
    start, end = _range(start, end)
    e = installment_report.efficiency(con, start, end)
    ratio = _bp_text(e.collected, e.required) if e.required > 0 else "غير منطبقة"
    lines = (("مستحقات الفترة بعد المرتجعات", e.due, ""), ("مسدّد قبل بداية الفترة", e.prepaid, ""),
             ("المطلوب تحصيله في الفترة", e.required, ""), ("محصَّل من مستحقات الفترة", e.collected, ratio),
             ("متبقٍ من مستحقات الفترة", e.remaining, ""), ("تحصيل متأخرات من فترات سابقة", e.arrears, ""),
             ("سداد مبكر لأقساط لاحقة", e.early, ""))
    rows = [("line", line) for line in lines]
    ledger = _ledger_net(con, "1320", start, end, ("installment_payment", "installment_payment_reversal"), credit=True)
    note = "يطابق الدفتر" if e.all_paid == ledger else f"لا يطابق الدفتر 1320: {fmt(ledger)}"
    rows.append(("total", ("إجمالي التحصيل في الفترة", e.all_paid, "")))
    return Table("installment_efficiency", TITLES["installment_efficiency"],
                 f"من {start} إلى {end} · الأرصدة حتى {end} · الكفاءة = المحصَّل ÷ المطلوب تحصيله · {note}",
                 ("البند", "المبلغ", "الكفاءة"), (TEXT, MONEY, CODE), tuple(rows), 0)


def installment_late(con, end: str) -> Table:
    """Contracts with instalments due before the end date and still open, oldest arrears first."""
    _s, end = _range("0001-01-01", end)
    today = date.fromisoformat(end)
    rows = [("line", (number, customer, count, amount, oldest, str((today - date.fromisoformat(oldest)).days), last))
            for number, customer, count, amount, oldest, last in installment_report.late_contracts(con, end)]
    rows.append(("grand", ("", "الإجمالي", sum(r[1][2] for r in rows), sum(r[1][3] for r in rows), "", "", "")))
    return Table("installment_late", TITLES["installment_late"],
                 f"الأرصدة حتى {end} · أقساط استحقت قبل هذا التاريخ ولم تُسدَّد بعد المرتجعات",
                 ("العقد", "العميل", "الأقساط المتأخرة", "المبلغ المتأخر", "أقدم استحقاق", "أيام التأخر", "آخر سداد"),
                 (CODE, TEXT, CODE, MONEY, DATE, CODE, DATE), tuple(rows), 1)


def installment_interest(con, end: str) -> Table:
    """Interest of ended months not yet in the ledger, tied to the deferred-interest account 2410."""
    _s, end = _range("0001-01-01", end)
    items = installment_report.unrecognised(con, end)
    pending = sum(i[3] or 0 for i in items)
    unknown = sum(1 for i in items if i[3] is None)
    rows = [("line", (number, customer, period, amount if amount is not None else 0, status, reason))
            for number, customer, period, amount, status, reason in items]
    rows.append(("total", ("", "إجمالي غير المعترف به", "", pending, "", "")))
    reg = installment_report.interest_register(con, end)
    rows.append(("head", ("مطابقة الحساب 2410", "", "", "", "", "")))
    rows.append(("line", ("", "من سجلات العقود (فوائد العقود − المعترف به)", "", reg.register, "", "")))
    rows.append(("line", ("", "من قيود الدفتر لتلك العقود نفسها", "", reg.scoped_ledger, "", "")))
    rows.append(("total", ("", "فرق المطابقة", "", reg.difference,
                           "يطابق" if reg.difference == 0 else "لا يطابق", "")))
    rows.append(("line", ("", f"خارج المطابقة المستقلة ({reg.adjusted} عقدًا بمرتجع أو تعديل، وأي قيد آخر)", "", reg.outside,
                           "من الدفتر فقط", "")))
    rows.append(("grand", ("", "رصيد الحساب 2410 في الدفتر", "", reg.ledger, "", "")))
    tail = f" · {unknown} شهرًا لم يُحسب مبلغه" if unknown else ""
    return Table("installment_interest", TITLES["installment_interest"],
                 f"حتى {end} · أشهر انتهت ولم تُرحَّل فوائدها{tail} · مطابقة 2410 جزئية: القسم الأخير يبيّن ما لا يطابَق مستقلًا",
                 ("العقد", "العميل", "الشهر", "الفائدة", "الحالة", "السبب"),
                 (CODE, TEXT, CODE, MONEY, TEXT, TEXT), tuple(rows), 5)


# The current-only view drops an opening even when its reversal is after the report cutoff.
_OPENING_LINES_AS_OF = (
    "(SELECT l.*, o.opening_date FROM opening_balance_lines l "
    "JOIN opening_balances o ON o.id = l.opening_id "
    "WHERE o.kind = 'opening' AND o.opening_date <= :end "
    "AND NOT EXISTS (SELECT 1 FROM opening_balances r WHERE r.reverses_id = o.id "
    "AND r.opening_date <= :end))"
)


def credit_aging(con, end: str, *, due_only: bool = False) -> Table:
    """Open credit invoices per customer by days past due; receipts settle the oldest first."""
    _s, end = _range("0001-01-01", end)
    today = date.fromisoformat(end)
    invoices: dict[int, list] = {}      # customer -> [name, [[sale_id, due, open]]]
    by_sale: dict[int, list] = {}
    for sid, cid, name, day, days, amount in con.execute(
            "SELECT s.id, s.customer_id, cu.name, s.sale_date, cu.credit_days, sum(p.amount) FROM sales s "
            "JOIN sale_payments p ON p.sale_id = s.id AND p.method = 'credit' JOIN customers cu ON cu.id = s.customer_id "
            "WHERE s.sale_date <= ? GROUP BY s.id ORDER BY s.sale_date, s.id", (end,)):
        due = (date.fromisoformat(day) + timedelta(days=days)).isoformat()
        entry = [sid, due, amount]
        invoices.setdefault(cid, [name, []])[1].append(entry)
        by_sale[sid] = entry
    for cid, name, day, days, amount in con.execute(
            f"SELECT cu.id, cu.name, o.opening_date, cu.credit_days, o.amount FROM {_OPENING_LINES_AS_OF} o "
            "JOIN customers cu ON cu.id = o.customer_id ORDER BY o.opening_date DESC, o.id DESC", {"end": end}):
        due = (date.fromisoformat(day) + timedelta(days=days)).isoformat()
        invoices.setdefault(cid, [name, []])[1].insert(0, [None, due, amount])   # the opening is the oldest debt
    settled: dict[int, int] = {}
    for sid, cid, refunded in con.execute(
            f"SELECT r.sale_id, s.customer_id, sum({customer_receipts.CREDIT_PART}) FROM sale_returns r "
            "JOIN sales s ON s.id = r.sale_id WHERE r.return_date <= ? AND s.customer_id IS NOT NULL "
            "GROUP BY r.sale_id", (end,)):
        take = min(refunded, by_sale[sid][2]) if sid in by_sale else 0
        if sid in by_sale:
            by_sale[sid][2] -= take
        # A credit refund beyond the invoice's own credit still lowers the customer's balance
        if refunded > take:
            settled[cid] = settled.get(cid, 0) + refunded - take
    for cid, net in con.execute(
            "SELECT customer_id, sum(CASE kind WHEN 'receipt' THEN amount ELSE -amount END) "
            "FROM customer_receipts WHERE receipt_date <= ? GROUP BY customer_id", (end,)):
        settled[cid] = settled.get(cid, 0) + net
    for cid, net in con.execute(
            "SELECT d.customer_id, sum(CASE WHEN d.kind = 'apply' THEN d.amount WHEN d.kind = 'reversal' "
            "AND o.kind = 'apply' THEN -d.amount ELSE 0 END) FROM customer_deposits d "
            "LEFT JOIN customer_deposits o ON o.id = d.reverses_id WHERE d.doc_date <= ? GROUP BY d.customer_id",
            (end,)):
        settled[cid] = settled.get(cid, 0) + net
    for cid, net in settled.items():
        left = net
        for entry in invoices.get(cid, (None, []))[1]:
            take = min(left, entry[2])
            entry[2] -= take
            left -= take
    rows = []
    for name, entries in sorted(invoices.values(), key=lambda customer: customer[0]):
        buckets = [0] * len(BUCKETS)
        for _sid, due, remaining in entries:
            if remaining > 0 and (not due_only or due <= end):
                late = (today - date.fromisoformat(due)).days
                buckets[next(i for i, (limit, _t) in enumerate(BUCKETS) if limit is None or late <= limit)] += remaining
        if sum(buckets):
            rows.append(("line", (name, *buckets, sum(buckets))))
    totals = [sum(r[1][1 + i] for r in rows) for i in range(len(BUCKETS) + 1)]
    rows.append(("grand", ("الإجمالي", *totals)))
    ledger_1310 = con.execute(
        "SELECT coalesce(sum(l.debit) - sum(l.credit), 0) FROM journal_lines l JOIN journal_entries e "
        "ON e.id = l.entry_id WHERE e.status = 'posted' AND l.account_code = '1310' AND e.entry_date <= ?",
        (end,)).fetchone()[0]
    tie = ("المستحق حتى اليوم فقط" if due_only else
           "يطابق الدفتر" if ledger_1310 == totals[-1] else f"تحذير: الدفتر 1310 = {fmt(ledger_1310)}")
    return Table("credit_aging", TITLES["credit_aging"], f"حتى {end} · حسب تاريخ استحقاق الفاتورة · {tie}",
                 ("العميل", *(t for _l, t in BUCKETS), "الإجمالي"), (TEXT, *([MONEY] * (len(BUCKETS) + 1))),
                 tuple(rows), 0)


def partner_statement(con, account: str, start: str, end: str) -> Table:
    """The partner's current account: a positive balance is owed to the partner by the shop."""
    row = con.execute("SELECT name, capital_account FROM partners WHERE current_account = ?", (account,)).fetchone()
    if row is None:
        raise ReportError("اختر شريكًا")
    table = account_statement(con, account, start, end)
    capital = -_balance_to(con, row[1], _range(start, end)[1])       # the capital when the period ended
    return Table("partner", f"كشف حساب الشريك {row[0]}",
                 f"{table.subtitle} · رأس المال {fmt(capital)} · الرصيد الموجب مستحق للشريك على المحل",
                 table.headers, table.kinds, table.rows, table.stretch)


SOURCE_TEXT = {"sale": "بيع", "old_goods_sale": "بيع قديم", "sale_return": "مرتجع بيع", "purchase_invoice": "فاتورة شراء",
               "treasury_movement": "حركة خزينة", "cash_closing": "إقفال صندوق", "safe_count": "جرد خزنة",
               "installment_contract": "عقد تقسيط", "installment_payment": "تحصيل قسط",
               "installment_payment_reversal": "عكس تحصيل قسط", "old_goods_sale_reversal": "عكس بيع قديم",
               "customer_receipt": "سند قبض",
               "interest_recognition": "فوائد تقسيط", "interest_recognition_reversal": "عكس فوائد تقسيط", "opening_balance": "رصيد افتتاحي", "stock_adjustment": "تسوية جرد",
               "customer_deposit": "عربون عميل", "purchase_return": "مرتجع مورد", "profit_distribution": "توزيع أرباح",
               "stock_issue": "صرف مخزون", "quantity_correction": "تصحيح كمية بيع",
               "sale_quantity_correction": "تصحيح كمية بيع",
               "expense_reclassification": "إعادة تصنيف مصروف"}


def _journal_groups(con, start: str, end: str):
    """Yield ((id, day, source, source_id, memo), lines) per posted entry from one ordered cursor."""
    # Materialised and ordered first, so the lines of each entry stream out without sorting the whole join.
    cur = con.execute("WITH e AS MATERIALIZED (SELECT id, entry_date, source_type, source_id, memo FROM journal_entries "
                      "WHERE status = 'posted' AND entry_date BETWEEN ? AND ? ORDER BY entry_date, id) "
                      "SELECT e.id, e.entry_date, e.source_type, e.source_id, coalesce(e.memo, ''), "
                      "l.account_code, a.name, l.debit, l.credit FROM e "
                      "LEFT JOIN journal_lines l ON l.entry_id = e.id LEFT JOIN accounts a ON a.code = l.account_code "
                      "ORDER BY e.entry_date, e.id, l.line_no", (start, end))
    try:
        head, lines = None, []
        for entry_id, day, source, source_id, memo, code, name, debit, credit in cur:
            if head is None or entry_id != head[0]:
                if head is not None:
                    yield head, lines
                head, lines = (entry_id, day, source, source_id, memo), []
            if code is not None:
                lines.append((code, account_display_name(code, name), debit, credit))
        if head is not None:
            yield head, lines
    finally:
        cur.close()


def _journal_count(con, start: str, end: str) -> int:
    return con.execute("SELECT count(*) FROM journal_entries WHERE status = 'posted' AND entry_date BETWEEN ? AND ?",
                       (start, end)).fetchone()[0]


def journal(con, start: str, end: str, full: bool = False) -> Table:
    """Posted entries with all their lines, oldest first; the screen stops at a line limit, exports do not."""
    start, end = _range(start, end)
    rows, shown, truncated = [], 0, False
    debit_total = credit_total = 0
    for (_id, day, source, source_id, memo), lines in _journal_groups(con, start, end):
        if not full and shown + len(lines) > JOURNAL_LIMIT:
            truncated = True
            break
        rows.append(("head", (day, f"{SOURCE_TEXT.get(source, source)} #{source_id}", memo, "", None, None)))
        for code, name, debit, credit in lines:
            rows.append(("line", ("", "", "", f"{code} {name}", debit, credit)))
            debit_total, credit_total = debit_total + debit, credit_total + credit
        shown += len(lines)
    rows.append(("grand", ("", "", "الإجمالي", "", debit_total, credit_total)))
    note = f" · عُرضت أول {shown} سطرًا فقط؛ ضيّق الفترة أو صدّر التقرير للكل" if truncated else ""
    return Table("journal", TITLES["journal"], f"من {start} إلى {end} · {_journal_count(con, start, end)} قيدًا{note}",
                 ("التاريخ", "المستند", "البيان", "الحساب", "مدين", "دائن"),
                 (DATE, CODE, TEXT, TEXT, MONEY, MONEY), tuple(rows), 2)


_PUBLISH_LOCK = threading.Lock()
_PUBLISH_TRIES, _PUBLISH_WAIT = 20, 0.05


def _publish(part: str, path: str, *, authorize=None) -> None:
    """Replace path with part; Windows refuses overlapping or shared replaces, so serialize and retry."""
    with _PUBLISH_LOCK:
        for attempt in range(1, _PUBLISH_TRIES + 1):
            if authorize is not None:
                authorize()
            try:
                os.replace(part, path)
                return
            except PermissionError:
                if attempt == _PUBLISH_TRIES:
                    raise
                time.sleep(_PUBLISH_WAIT)


def journal_csv(con, start: str, end: str, path: str, *, authorize=None) -> None:
    """Stream the whole journal to CSV in one read snapshot; same bytes as to_csv of journal(full=True)."""
    start, end = _range(start, end)
    kinds = (DATE, CODE, TEXT, TEXT, MONEY, MONEY)
    if authorize is not None:
        authorize()
    fd, part = tempfile.mkstemp(prefix=Path(path).name + ".", suffix=".part", dir=Path(path).parent)
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8-sig") as f, read_snapshot(con):
            w = csv.writer(f)
            _csv_head(w, TITLES["journal"], f"من {start} إلى {end} · {_journal_count(con, start, end)} قيدًا",
                      ("التاريخ", "المستند", "البيان", "الحساب", "مدين", "دائن"))
            debit_total = credit_total = 0
            for (_id, day, source, source_id, memo), lines in _journal_groups(con, start, end):
                w.writerow(_csv_row((day, f"{SOURCE_TEXT.get(source, source)} #{source_id}", memo, "", None, None), kinds))
                for code, name, debit, credit in lines:
                    w.writerow(_csv_row(("", "", "", f"{code} {name}", debit, credit), kinds))
                    debit_total, credit_total = debit_total + debit, credit_total + credit
            w.writerow(_csv_row(("", "", "الإجمالي", "", debit_total, credit_total), kinds))
        _publish(part, path, authorize=authorize)
    except BaseException:
        Path(part).unlink(missing_ok=True)
        raise


def journal_csv_for(con, actor, start: str, end: str, path: str) -> None:
    journal_csv(con, start, end, path, authorize=lambda: _cost_access(con, actor, "journal"))


RECEIVABLE_ACCOUNTS = (PAYMENT_ACCOUNT["credit"], PAYMENT_ACCOUNT["installment"])


def daily_sales(con, start: str, end: str) -> Table:
    """Per day: invoices, sales, returns, net, and sales split by payment; old goods is its own column."""
    start, end = _range(start, end)
    days: dict[str, list] = {}

    def day(d):
        return days.setdefault(d, [0] * 8)      # invoices, sales, returns, cash, electronic, credit, old goods, old goods handed back

    for d, count, total in con.execute("SELECT sale_date, count(*), sum(total) FROM sales "
                                       "WHERE sale_date BETWEEN ? AND ? GROUP BY sale_date", (start, end)):
        day(d)[0], day(d)[1] = count, total
    for d, method, amount in con.execute(
            "SELECT s.sale_date, p.method, sum(p.amount) FROM sale_payments p JOIN sales s ON s.id = p.sale_id "
            "WHERE s.sale_date BETWEEN ? AND ? GROUP BY s.sale_date, p.method", (start, end)):
        account = PAYMENT_ACCOUNT[method]       # the sale ledger's own class: till, receivables, or a bank/wallet
        day(d)[3 if account == PAYMENT_ACCOUNT["cash"] else 5 if account in RECEIVABLE_ACCOUNTS else 4] += amount
    if old_goods.enabled(con):          # Received old goods settle part of the due: the ledger's 1420 debit on the sale
        for d, value in con.execute(
                "SELECT s.sale_date, sum(t.value) FROM sale_trade_ins t JOIN sales s ON s.id = t.sale_id "
                "WHERE s.sale_date BETWEEN ? AND ? GROUP BY s.sale_date", (start, end)):
            day(d)[6] = value
        # Handing the old item itself back is its own movement (ledger 1420 credit); a refund of its value is not.
        for d, value in con.execute(
                "SELECT r.return_date, sum(t.value) FROM sale_return_trade_ins t JOIN sale_returns r ON r.id = t.return_id "
                "WHERE t.handling = 'item' AND r.return_date BETWEEN ? AND ? GROUP BY r.return_date", (start, end)):
            day(d)[7] = value
    for d, total in con.execute("SELECT return_date, sum(total) FROM sale_returns "
                                "WHERE return_date BETWEEN ? AND ? GROUP BY return_date", (start, end)):
        day(d)[2] = total
    rows, totals = [], [0] * 8
    for d in sorted(days):
        invoices, sales, returns, cash, electronic, credit, old, handed_back = days[d]
        rows.append(("line", (d, str(invoices), sales, returns, sales - returns, cash, electronic, credit, old,
                              handed_back, old - handed_back)))
        totals = [a + b for a, b in zip(totals, days[d], strict=True)]
    rows.append(("grand", ("الإجمالي", str(totals[0]), totals[1], totals[2], totals[1] - totals[2],
                           totals[3], totals[4], totals[5], totals[6], totals[7], totals[6] - totals[7])))
    return Table("daily_sales", TITLES["daily_sales"], f"من {start} إلى {end} · مبالغ الفواتير شاملة الضريبة إن وجدت · الصافي بعد المرتجعات · القديم المستلم يسدّد جزءًا من المستحق فهو غير داخل في طرق الدفع · القديم المردود بعينه حركة مستقلة تخفض صافي القديم، ورد قيمته نقدًا يظهر في تسويات المرتجع لا هنا · صافي القديم المستلم = المستلم − المردود (يطابق صافي 1420)",
                 ("التاريخ", "الفواتير", "المبيعات", "المرتجعات", "الصافي", "نقدي", "بطاقة وتحويل ومحفظة", "آجل وتقسيط", "قديم مستلم", "قديم مردود",
                  "صافي القديم"),
                 (DATE, CODE, MONEY, MONEY, MONEY, MONEY, MONEY, MONEY, MONEY, MONEY, MONEY), tuple(rows), 0)


def top_items(con, start: str, end: str) -> Table:
    """Items by net sales value after returns with ABC classes; zero or negative net is left unclassified."""
    start, end = _range(start, end)
    items: dict[int, list] = {}
    for item_id, code, name, qty, net in con.execute(
            "SELECT i.id, i.code, i.name, sum(sl.qty), sum(sl.net_total - sl.tax_amount) FROM sale_lines sl JOIN sales s "
            "ON s.id = sl.sale_id JOIN items i ON i.id = sl.item_id WHERE s.sale_date BETWEEN ? AND ? "
            "GROUP BY i.id", (start, end)):
        items[item_id] = [code, name, qty, net]
    if quantity_corrections.available(con):
        # Purchase corrections never enter sale stats; a decrease subtracts, a reversal undoes whichever it was.
        for item_id, code, name, qty in con.execute(
                "SELECT c.item_id, i.code, i.name, sum(CASE WHEN (c.kind = 'correction') = (c.direction = 'increase') "
                "THEN c.qty ELSE -c.qty END) FROM quantity_corrections c JOIN items i ON i.id = c.item_id "
                "WHERE c.doc_type = 'sale' AND c.posting_date BETWEEN ? AND ? GROUP BY c.item_id", (start, end)):
            items.setdefault(item_id, [code, name, 0, 0])[2] += qty
    for item_id, code, name, qty, value in con.execute(
            "SELECT sl.item_id, i.code, i.name, sum(rl.qty), sum(rl.value - rl.tax_amount) FROM sale_return_lines rl "
            "JOIN sale_returns r ON r.id = rl.return_id JOIN sale_lines sl ON sl.id = rl.sale_line_id "
            "JOIN items i ON i.id = sl.item_id WHERE r.return_date BETWEEN ? AND ? GROUP BY sl.item_id", (start, end)):
        entry = items.setdefault(item_id, [code, name, 0, 0])
        entry[2] -= qty
        entry[3] -= value
    ordered = sorted(items.values(), key=lambda v: (-v[3], v[0]))
    ranked = [v for v in ordered if v[3] > 0]
    unranked = [v for v in ordered if v[3] <= 0]
    base = sum(v[3] for v in ranked)
    rows, running, i = [], 0, 0
    while i < len(ranked):
        j = i
        while j < len(ranked) and ranked[j][3] == ranked[i][3]:       # equal values share one class
            j += 1
        klass = "A" if running * 100 < 80 * base else "B" if running * 100 < 95 * base else "C"
        for code, name, qty, net in ranked[i:j]:
            running += net
            rows.append(("line", (str(len(rows) + 1), code, name, str(qty), net, _bp_text(net, base),
                                  _bp_text(running, base), klass)))
        i = j
    rows += [("line", ("", code, name, str(qty), net, "", "", "غير مصنف")) for code, name, qty, net in unranked]
    actual = sum(v[3] for v in ordered)
    rows.append(("grand", ("", "", "الإجمالي الفعلي", str(sum(v[2] for v in ordered)), actual, "", "", "")))
    note = "" if actual == base else f" · أساس التصنيف (الموجب فقط) {fmt(base)}"
    return Table("top_items", TITLES["top_items"],
                 f"أي الأصناف تصنع معظم المبيعات: A أول 80% وB حتى 95% وC الباقي · من {start} إلى {end} · صافي بعد المرتجعات دون "
                 f"الضريبة · المتساوون يتشاركون الفئة{note}",
                 ("الترتيب", "الكود", "الصنف", "الكمية الصافية", "المبيعات الصافية", "النسبة", "التراكمي", "الفئة"),
                 (CODE, CODE, TEXT, CODE, MONEY, CODE, CODE, CODE), tuple(rows), 2)


def slow_moving(con, end: str, days: str) -> Table:
    """Stocked items idle N days or more since their last sale, or first receipt if never sold."""
    _s, end = _range("0001-01-01", end)
    try:
        limit = int(days)
    except (TypeError, ValueError) as e:
        raise ReportError("اختر عدد الأيام") from e
    today, rows, total = date.fromisoformat(end), [], 0
    # One grouped pass instead of a per-item subquery: sale_lines has no item index, so the subquery rescanned it.
    last_sale_of = dict(con.execute(
        "SELECT sl.item_id, max(s.sale_date) FROM sale_lines sl JOIN sales s ON s.id = sl.sale_id "
        "WHERE s.sale_date <= ? GROUP BY sl.item_id", (end,)))
    if stock_asof.is_current(end):
        value_of = dict(con.execute("SELECT item_id, sum(cost_remaining) FROM cost_layers GROUP BY item_id"))
        data = [(code, name, qty, first_in, last_sale_of.get(item_id), value_of.get(item_id, 0))
                for item_id, code, name, qty, first_in in con.execute(
                    "SELECT i.id, i.code, i.name, sum(l.qty_on_hand), min(l.received_date) "
                    "FROM items i JOIN stock_lots l ON l.item_id = i.id WHERE i.kind <> 'service' "
                    "AND l.received_date <= ? GROUP BY i.id HAVING sum(l.qty_on_hand) > 0", (end,)).fetchall()]
    else:
        held, first_in = stock_asof.per_item(con, end), stock_asof.lot_facts(con, end)[1]
        data = [(code, name, held[item_id][0], first_in.get(item_id, end), last_sale_of.get(item_id), held[item_id][1])
                for item_id, code, name in con.execute(
                    "SELECT id, code, name FROM items WHERE kind <> 'service' ORDER BY id") if item_id in held]
    for code, name, qty, first_in, last_sale, value in data:
        basis = last_sale or first_in
        idle = (today - date.fromisoformat(basis)).days
        if idle >= limit:
            rows.append((idle, ("line", (code, name, str(qty), value, last_sale or "لم يُبع", str(idle)))))
            total += value
    out = [r for _idle, r in sorted(rows, key=lambda x: (-x[0], x[1][1][0]))]
    out.append(("grand", ("", "الإجمالي", "", total, "", "")))
    return Table("slow_moving", TITLES["slow_moving"],
                 f"حتى {end} · بلا بيع منذ {limit} يومًا فأكثر · الرصيد والقيمة "
                 + ("حاليان" if stock_asof.is_current(end) else f"في {end}"),
                 ("الكود", "الصنف", "الرصيد", "القيمة الدفترية", "آخر بيع", "أيام بلا بيع"),
                 (CODE, TEXT, CODE, MONEY, DATE, CODE), tuple(out), 1)


def reorder_level(con) -> Table:
    """Items below their minimum right now; the minimum is today's setting, so there is no past date."""
    data = inventory_report.reorder_rows(con)
    rows = tuple(("line", (code, name, str(on_hand), str(minimum), str(short))) for code, name, on_hand, minimum, short in data)
    return Table("reorder_level", TITLES["reorder_level"],
                 f"أصناف رصيدها المتاح تحت حدها الأدنى الآن (العجز ما ينقص للوصول للحد وليس كمية شراء) · "
                 f"{len(rows)} صنف بتاريخ {date.today().isoformat()} · دون المعيب والموقوف وعروض الموردين",
                 ("الكود", "الصنف", "الرصيد المتاح", "الحد الأدنى", "العجز"), (CODE, TEXT, CODE, CODE, CODE), rows, 1)


def dot_ages(con, end: str) -> Table:
    """Tire quantities by manufacturing age band with the items and lots in each, no book values."""
    _s, end = _range("0001-01-01", end)
    lots = inventory_report.dot_lots(con, end)
    later = lot_dot.LaterCorrections(con)
    total = sum(q for *_x, q in lots)
    rows = []
    for band, label in enumerate(inventory_report.BANDS):
        part = sorted((x for x in lots if x[0] == band), key=lambda x: (-(x[5] if x[5] is not None else -1), x[1], x[3]))
        qty = sum(x[6] for x in part)
        if not part:
            continue
        rows.append(("head", (label, "", "", "", "", str(qty), _bp_text(qty, total))))
        for _b, code, name, ref, dot, weeks, q in part:
            year = f"20{dot[2:]}" if weeks is not None else ""
            shown = dot + later.note(ref, f"{end} 23:59:59") if dot else dot
            rows.append(("line", (f"{code} · {name}", ref, shown, year, dot_rules.format_age(weeks), str(q), _bp_text(q, total))))
    rows.append(("grand", ("الإجمالي", "", "", "", "", str(total), "100.0%" if total else "")))
    label = "الرصيد الحالي" if stock_asof.is_current(end) else f"الكميات في {end} من الحركات المسجلة"
    return Table("dot_ages", TITLES["dot_ages"],
                 f"كم إطارًا في كل عمر تصنيع لتقرر تصريف الأقدم · {label} · العمر حتى {end} · العمر وحده لا يعني عدم صلاحية الإطار",
                 ("الشريحة / الصنف", "الدفعة", "DOT", "سنة التصنيع", "العمر", "الكمية", "النسبة"),
                 (TEXT, CODE, CODE, CODE, CODE, CODE, CODE), tuple(rows), 0)


def inventory_turnover(con, start: str, end: str) -> Table:
    """Net cost of sales over average inventory for the chosen period, never annualised."""
    start, end = _range(start, end)
    t = inventory_report.turnover(con, start, end)
    unavailable = "غير قابل للحساب"
    ratio = t.ratio_hundredths
    days = t.days_in_stock
    rows = (("line", ("قيمة المخزون أول الفترة", t.opening, "")),
            ("line", ("قيمة المخزون آخر الفترة", t.closing, "")),
            ("line", ("متوسط قيمة المخزون", t.average, "")),
            *(("line", (f"تكلفة ال{item_kinds.PLURALS[k]} {code}", t.cogs[code], ""))
              for k, code in item_kinds.COGS_ACCOUNTS.items()),
            ("total", ("صافي تكلفة المبيعات", t.net_cogs, "")),
            ("grand", ("معدل دوران المخزون مرة خلال الفترة", "", unavailable if ratio is None else f"{ratio // 100}.{ratio % 100:02d}")),
            ("grand", ("متوسط أيام بقاء المخزون", "", unavailable if days is None else str(days))))
    tie = _tie(t.ledger_gross, t.layers_closing, "1410")
    return Table("inventory_turnover", TITLES["inventory_turnover"],
                 f"كم مرة دار المخزون خلال الفترة المختارة فقط (ليس سنويًا) · من {start} إلى {end} · {t.days} يومًا · الأول قبل البداية والآخر حتى النهاية · "
                 f"مخزون 1410 بعد مخصص 1490 دون 1420 و1430 · {tie}",
                 ("البند", "المبلغ", "القيمة"), (TEXT, MONEY, CODE), rows, 0)


def count_variances(con, start: str, end: str) -> Table:
    """Count adjustment lines with gains and shortages by quantity and value, tied to account 1410."""
    start, end = _range(start, end)
    data = inventory_report.variance_rows(con, start, end)
    rows = []
    gain_q = loss_q = gain_v = loss_v = 0
    for number, day, kind, original, code, name, direction, qty, value, reason, user in data:
        gain = direction == "gain"
        gain_q, gain_v = gain_q + (qty if gain else 0), gain_v + (value if gain else 0)
        loss_q, loss_v = loss_q + (0 if gain else qty), loss_v + (0 if gain else value)
        kind_text = "تسوية" if kind == "adjustment" else f"عكس {original}"
        rows.append(("line", (number, day, kind_text, f"{code} · {name}", str(qty) if gain else "", "" if gain else str(qty),
                              value if gain else 0, 0 if gain else value, reason, user)))
    rows.append(("grand", ("الإجمالي", "", "", "", str(gain_q), str(loss_q), gain_v, loss_v, "", "")))
    rows.append(("total", ("صافي الفروقات", "", "", "", str(gain_q - loss_q), "", gain_v - loss_v, "", "", "")))
    ledger_net, allowance = inventory_report.variance_ledger(con, start, end)
    tie = _tie(ledger_net, gain_v - loss_v, "1410")
    released = f" · مخصص انخفاض محرَّر {fmt(allowance)}" if allowance else ""
    return Table("count_variances", TITLES["count_variances"],
                 f"فروق تسويات الجرد بالزيادة والعجز وعكسها دون إصلاح المعيب · من {start} إلى {end} · {tie}{released}",
                 ("المستند", "التاريخ", "النوع", "الصنف", "زيادة (كمية)", "عجز (كمية)", "زيادة (قيمة)", "عجز (قيمة)", "السبب", "المستخدم"),
                 (CODE, DATE, TEXT, TEXT, CODE, CODE, MONEY, MONEY, TEXT, TEXT), tuple(rows), 8)


def supplier_balances(con, end: str) -> Table:
    """Per supplier: invoices net of returns less payments up to the end date, tied to account 2110."""
    _s, end = _range("0001-01-01", end)
    labels = purchase_report.supplier_labels(con)
    per: dict[int, list] = {}
    for sid, name, total in con.execute(
            "SELECT s.id, s.name, sum(p.total) FROM purchase_invoices p JOIN suppliers s ON s.id = p.supplier_id "
            "JOIN journal_entries e ON e.id = p.journal_entry_id WHERE e.entry_date <= ? GROUP BY s.id", (end,)):
        per[sid] = [name, total, 0]
    for sid, name, back in con.execute(
            # settlement_amount, not the inventory book value, is what changed what the supplier is owed
            "SELECT s.id, s.name, sum(CASE r.kind WHEN 'return' THEN r.settlement_amount ELSE -r.settlement_amount END) "
            "FROM purchase_returns r JOIN suppliers s ON s.id = r.supplier_id "
            "JOIN journal_entries e ON e.id = r.journal_entry_id WHERE e.entry_date <= ? GROUP BY s.id", (end,)):
        per.setdefault(sid, [name, 0, 0])[1] -= back
    for sid, name, opening in con.execute(
            f"SELECT s.id, s.name, sum(o.amount) FROM {_OPENING_LINES_AS_OF} o "
            "JOIN suppliers s ON s.id = o.supplier_id GROUP BY s.id", {"end": end}):
        per.setdefault(sid, [name, 0, 0])[1] += opening
    for sid, name, paid in con.execute(
            "SELECT s.id, s.name, sum(m.effect) FROM supplier_payment_events m "
            "JOIN suppliers s ON s.id=m.supplier_id WHERE m.payment_date<=? GROUP BY s.id", (end,)):
        per.setdefault(sid, [name, 0, 0])[2] = paid
    rows = [("line", (name, invoiced, paid, invoiced - paid)) for name, invoiced, paid in sorted((labels[sid], v[1], v[2]) for sid, v in per.items())
            if invoiced or paid]
    totals = [sum(r[1][i] for r in rows) for i in (1, 2, 3)]
    rows.append(("grand", ("الإجمالي", *totals)))
    ledger_2110 = con.execute(
        "SELECT coalesce(sum(l.credit) - sum(l.debit), 0) FROM journal_lines l JOIN journal_entries e "
        "ON e.id = l.entry_id WHERE e.status = 'posted' AND l.account_code = '2110' AND e.entry_date <= ?",
        (end,)).fetchone()[0]
    tie = "يطابق الدفتر" if ledger_2110 == totals[2] else f"تحذير: الدفتر 2110 = {fmt(ledger_2110)}"
    return Table("suppliers", TITLES["suppliers"], f"حتى {end} · {tie}",
                 ("المورد", "الفواتير", "المسدَّد", "المتبقي"), (TEXT, MONEY, MONEY, MONEY), tuple(rows), 0)


def _tie(ledger_value: int, report_value: int, label: str) -> str:
    return "يطابق الدفتر" if ledger_value == report_value else f"تحذير: الدفتر {label} = {fmt(ledger_value)}"


def _ledger_net(con, account: str, start: str, end: str, source: str | tuple | None = None,
                credit: bool = False) -> int:
    """Net posted movement of one account in the range, optionally of one source type or several."""
    sign = "l.credit - l.debit" if credit else "l.debit - l.credit"
    sql = (f"SELECT coalesce(sum({sign}), 0) FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id "
           "WHERE e.status = 'posted' AND l.account_code = ? AND e.entry_date BETWEEN ? AND ?")
    args = [account, start, end]
    if source:
        kinds = (source,) if isinstance(source, str) else tuple(source)
        sql += f" AND e.source_type IN ({','.join('?' * len(kinds))})"
        args += kinds
    return con.execute(sql, args).fetchone()[0]


def stock_valuation(con, end: str) -> Table:
    """Stock per item at book cost from the FIFO layers as of the end date, with oldest DOT and its age."""
    _s, end = _range("0001-01-01", end)
    on = date.fromisoformat(end)
    rows, qty_total, value_total = [], 0, 0
    if stock_asof.is_current(end):
        per_item = {i: (q, v) for i, q, v in con.execute(
            "SELECT item_id, sum(qty_remaining), sum(cost_remaining) FROM cost_layers WHERE qty_remaining > 0 "
            "GROUP BY item_id")}
    else:
        per_item = stock_asof.per_item(con, end)
    oldest = stock_asof.live_oldest_dot(con) if stock_asof.is_current(end) else stock_asof.lot_facts(con, end)[0]
    later = lot_dot.LaterCorrections(con)
    for item_id, code, name in con.execute("SELECT id, code, name FROM items ORDER BY code"):
        if item_id not in per_item:
            continue
        qty, value = per_item[item_id]
        dot = oldest.get(item_id, "")
        shown = dot + later.note_for_item(item_id, dot, f"{end} 23:59:59") if dot else dot
        rows.append(("line", (code, name, str(qty), value, (value + qty // 2) // qty, shown,
                              dot_rules.format_age(dot_rules.age_weeks(dot, on)))))
        qty_total, value_total = qty_total + qty, value_total + value
    rows.append(("grand", ("", "الإجمالي", str(qty_total), value_total, "", "", "")))
    balance = {code: _balance_to(con, code, end) for code in ("1410", "1420", "1430")}
    note = f" · معيب بانتظار المورد 1430: {fmt(balance['1430'])}" if balance["1430"] else ""
    note += f" · بطاريات قديمة 1420: {fmt(balance['1420'])}" if balance["1420"] else ""
    label = "الرصيد الحالي" if stock_asof.is_current(end) else f"الرصيد في {end}"
    return Table("stock_valuation", TITLES["stock_valuation"],
                 f"{label} بتكلفة طبقات FIFO · {_tie(balance['1410'], value_total, '1410')}{note}",
                 ("الكود", "الصنف", "الكمية", "القيمة الدفترية", "متوسط التكلفة", "أقدم DOT", "عمر الدفعة"),
                 (CODE, TEXT, CODE, MONEY, MONEY, CODE, CODE), tuple(rows), 1)


def _balance_to(con, code: str, end: str) -> int:
    return con.execute("SELECT coalesce(sum(l.debit) - sum(l.credit), 0) FROM journal_lines l JOIN journal_entries e "
                       "ON e.id = l.entry_id WHERE e.status = 'posted' AND l.account_code = ? AND e.entry_date <= ?",
                       (code, end)).fetchone()[0]


def expenses(con, start: str, end: str) -> Table:
    """Operating expense accounts (52xx) in the range with each one's share of the total."""
    start, end = _range(start, end)
    data = con.execute(
        "SELECT a.code, a.name, sum(l.debit) - sum(l.credit) FROM accounts a JOIN journal_lines l "
        "ON l.account_code = a.code JOIN journal_entries e ON e.id = l.entry_id WHERE a.parent_code = '52' "
        "AND e.status = 'posted' AND e.entry_date BETWEEN ? AND ? GROUP BY a.code ORDER BY a.code",
        (start, end)).fetchall()
    data = [d for d in data if d[2]]
    total = sum(d[2] for d in data)
    rows = [("line", (code, name, amount, _bp_text(amount, total))) for code, name, amount in data]
    rows.append(("grand", ("", "الإجمالي", total, _bp_text(total, total))))
    return Table("expenses", TITLES["expenses"], f"من {start} إلى {end} · حسابات 52 (دون تكلفة المبيعات)",
                 ("الحساب", "البند", "المبلغ", "النسبة"), (CODE, TEXT, MONEY, CODE), tuple(rows), 1)


def collections(con, start: str, end: str) -> Table:
    """Receipts, instalment payments and net deposits per day, split cash and non-cash, tied to the ledger."""
    start, end = _range(start, end)
    days: dict[str, list] = {}

    def add(day, slot, method, amount):
        row = days.setdefault(day, [0, 0, 0, 0, 0])   # receipts, instalments, deposits, cash, non-cash
        row[slot] += amount
        row[3 if method == "cash" else 4] += amount

    for day, method, amount in con.execute(
            "SELECT receipt_date, method, sum(CASE kind WHEN 'receipt' THEN amount ELSE -amount END) "
            "FROM customer_receipts WHERE receipt_date BETWEEN ? AND ? GROUP BY receipt_date, method", (start, end)):
        add(day, 0, method, amount)
    for day, method, amount in con.execute(
            "SELECT event_date, method, sum(amount) FROM installment_payment_events WHERE event_date BETWEEN ? AND ? "
            "GROUP BY event_date, method", (start, end)):
        add(day, 1, method, amount)
    deposit_money = applied = 0
    for day, method, kind, original, amount in con.execute(
            "SELECT d.doc_date, d.method, d.kind, o.kind, d.amount FROM customer_deposits d "
            "LEFT JOIN customer_deposits o ON o.id = d.reverses_id WHERE d.doc_date BETWEEN ? AND ?", (start, end)):
        if kind == "apply" or original == "apply":
            applied += amount if kind == "apply" else -amount
            continue
        signed = amount if (kind == "deposit" or original == "refund") else -amount
        deposit_money += signed
        add(day, 2, method, signed)
    rows = [("line", (day, v[0], v[1], v[2], v[0] + v[1] + v[2], v[3], v[4])) for day, v in sorted(days.items())]
    totals = [sum(r[1][i] for r in rows) for i in range(1, 7)]
    rows.append(("grand", ("الإجمالي", *totals)))
    ok_receipts = _ledger_net(con, "1310", start, end, "customer_receipt", credit=True) == totals[0]
    ok_instal = _ledger_net(con, "1320", start, end, ("installment_payment", "installment_payment_reversal"),
                            credit=True) == totals[1]
    ok_deposits = _ledger_net(con, "2340", start, end, "customer_deposit", credit=True) + applied == deposit_money
    tie = "يطابق الدفتر" if ok_receipts and ok_instal and ok_deposits else "تحذير: لا يطابق الدفتر"
    return Table("collections", TITLES["collections"], f"من {start} إلى {end} · {tie}",
                 ("التاريخ", "سندات القبض", "أقساط التقسيط", "عربون (صافٍ)", "الإجمالي", "نقدًا", "غير نقدي"),
                 (DATE, MONEY, MONEY, MONEY, MONEY, MONEY, MONEY), tuple(rows), 0)


_PURCHASE_LEAD = {"supplier": ("المورد", "الكود", "الصنف"), "item": ("الكود", "الصنف"), "brand": ("الماركة",)}


def _unit(basis: int, qty: int) -> int | None:
    return (basis + qty // 2) // qty if qty > 0 else None


def _purchases_grouped(con, start: str, end: str, group: str, compare: bool) -> Table:
    """Purchases by item or brand, or weighted tax-free unit prices against the previous period."""
    labels = purchase_report.supplier_labels(con)

    def shown(prices):
        if group != "supplier":
            return prices
        return {(labels[k[0]], *k[1:]): v for k, v in sorted(prices.items(), key=lambda kv: (labels[kv[0][0]], *kv[0][1:]))}

    lead, now = _PURCHASE_LEAD[group], purchase_report.item_prices(con, start, end, group)
    pad = [""] * (len(lead) - 1)
    kinds = (*([TEXT] * len(lead)),)
    note = "السعر = متوسط مرجح بالكميات بعد الخصومات وقبل الضريبة وشاملًا الشحن الموزع"
    if not compare:
        rows = [("line", (*key, str(qty), gross, _unit(basis, qty))) for key, (qty, gross, basis) in shown(now).items()]
        grand = sum(v[1] for v in now.values())
        rows.append(("grand", (*pad, "الإجمالي", "", grand, None)))
        tie = _tie(_ledger_net(con, "2110", start, end, "purchase_invoice", credit=True), grand, "2110")
        return Table("purchases", TITLES["purchases"], f"من {start} إلى {end} · {note} · {tie}",
                     (*lead, "الكمية", "المستحق شامل الضريبة", "متوسط سعر الشراء"),
                     (*kinds, CODE, MONEY, MONEY), tuple(rows), len(lead) - 1)
    p_start, p_end = previous_range(start, end)
    before = purchase_report.item_prices(con, p_start, p_end, group)
    rows = []
    for key in sorted(set(now) | set(before), key=lambda k: (labels[k[0]], *k[1:]) if group == "supplier" else k):
        qty, _g, basis = now.get(key, (0, 0, 0))
        p_qty, _pg, p_basis = before.get(key, (0, 0, 0))
        cur, prev = _unit(basis, qty), _unit(p_basis, p_qty)
        rows.append(("line", (*((labels[key[0]], *key[1:]) if group == "supplier" else key), str(qty), cur, str(p_qty), prev,
                              _change(cur, prev) if cur is not None and prev is not None else "")))
    rows.append(("grand", (*pad, "الإجمالي", str(sum(v[0] for v in now.values())), None,
                           str(sum(v[0] for v in before.values())), None, "")))
    return Table("purchases", TITLES["purchases"], f"من {start} إلى {end} · مقارنة بـ {p_start} إلى {p_end} · {note}",
                 (*lead, "الكمية", "متوسط سعر الشراء", "الكمية السابقة", "متوسط السعر السابق", "تغير السعر"),
                 (*kinds, CODE, MONEY, CODE, MONEY, CODE), tuple(rows), len(lead) - 1)


def purchases(con, start: str, end: str, group: str = "supplier", compare: bool = False) -> Table:
    """Purchase invoices per supplier with their items, tied to the credits posted on account 2110."""
    start, end = _range(start, end)
    group = group or "supplier"
    if group not in dict(purchase_report.GROUP_CHOICES):
        raise ReportError("اختر طريقة التجميع")
    if group != "supplier" or compare:
        return _purchases_grouped(con, start, end, group, compare)
    labels = purchase_report.supplier_labels(con)
    suppliers_rows: dict[int, list] = {}
    for sid, code, name, qty, amount, deductible in con.execute(
            # Gross payable includes the allocated freight/discount and any additive VAT.
            # Acquisition cost excludes only the saved deductible input VAT.
            f"SELECT s.id, i.code, i.name, sum({purchase_report.invoice_units_sql(con)}), "
            "sum(pl.net_total + CASE WHEN p.prices_tax_inclusive=0 THEN pl.tax_amount ELSE 0 END), "
            "sum(pl.deductible_tax_amount) FROM purchase_invoices p "
            "JOIN journal_entries e ON e.id = p.journal_entry_id JOIN suppliers s ON s.id = p.supplier_id "
            "JOIN purchase_lines pl ON pl.invoice_id = p.id JOIN items i ON i.id = pl.item_id "
            "WHERE e.entry_date BETWEEN :start AND :end GROUP BY s.id, i.id ORDER BY i.code",
            {"start": start, "end": end}):
        suppliers_rows.setdefault(sid, [labels[sid], []])[1].append((code, name, qty, amount, amount - deductible))
    rows, grand = [], 0
    for sname, items in sorted(suppliers_rows.values(), key=lambda v: v[0]):
        total = sum(i[3] for i in items)
        grand += total
        rows.append(("head", (sname, "", "", total, "")))
        rows += [("line", (name, code, str(qty), amount, (cost + qty // 2) // qty))
                 for code, name, qty, amount, cost in items]
    rows.append(("grand", ("الإجمالي", "", "", grand, "")))
    tie = _tie(_ledger_net(con, "2110", start, end, "purchase_invoice", credit=True), grand, "2110")
    return Table("purchases", TITLES["purchases"], f"من {start} إلى {end} · {tie}",
                 ("المورد / الصنف", "الكود", "الكمية", "المستحق شامل الضريبة", "متوسط تكلفة الاقتناء"),
                 (TEXT, CODE, CODE, MONEY, MONEY), tuple(rows), 0)


def purchase_returns(con, start: str, end: str) -> Table:
    """Supplier returns by supplier, reason and document; reversals subtract on their own posting date."""
    start, end = _range(start, end)
    docs = purchase_report.return_docs(con, start, end)
    rows = []

    def counts(items):
        return (str(sum(1 for d in items if not d.reversal)), str(sum(1 for d in items if d.reversal)),
                str(sum(d.qty for d in items)), sum(d.settlement for d in items), sum(d.book for d in items),
                sum(d.settlement - d.book for d in items))

    for title, label in (("حسب المورد", lambda d: d.supplier_id), ("حسب السبب", lambda d: d.reason)):
        groups: dict = {}
        for d in docs:
            groups.setdefault(label(d), []).append(d)
        rows.append(("head", (title, "", "", "", "", "", "")))
        named = [(items[0].supplier if title == "حسب المورد" else key, items) for key, items in groups.items()]
        rows += [("line", (text, *counts(items)))
                 for text, items in sorted(named, key=lambda v: (-sum(d.settlement for d in v[1]), v[0]))]
        rows.append(("total", ("المجموع", *counts(docs))))
    rows.append(("head", ("قائمة المستندات", "", "", "", "", "", "")))
    rows += [("line", (f"{d.number} · {d.day} · {'عكس ' if d.reversal else ''}{d.supplier} · {d.reason}",
                       "" if d.reversal else "1", "1" if d.reversal else "", str(d.qty), d.settlement, d.book,
                       d.settlement - d.book)) for d in docs]
    rows.append(("total", ("المجموع", *counts(docs))))
    total = sum(d.settlement for d in docs)
    tie = _tie(_ledger_net(con, "2110", start, end, "purchase_return"), total, "2110")
    return Table("purchase_returns", TITLES["purchase_returns"],
                 f"من {start} إلى {end} · بتاريخ ترحيل المستند وبقيمة التسوية مع المورد · {tie}",
                 ("البيان", "مرتجعات", "عكوس", "الكمية", "قيمة التسوية", "قيمة المخزون", "فرق التسوية"),
                 (TEXT, CODE, CODE, CODE, MONEY, MONEY, MONEY), tuple(rows), 0)


def supplier_performance(con, start: str, end: str) -> Table:
    """Purchase volume, share of the total and net returns per supplier, on the stated return-rate basis."""
    start, end = _range(start, end)
    volumes = purchase_report.supplier_volumes(con, start, end)
    returned: dict[int, list] = {}
    for d in purchase_report.return_docs(con, start, end):
        row = returned.setdefault(d.supplier_id, [d.supplier, 0, 0])
        row[1] += d.settlement
        row[2] += d.qty
    earlier = purchase_report.earlier_invoice_qty(con, start, end)
    names = {sid: v[0] for sid, v in volumes.items()} | {sid: v[0] for sid, v in returned.items()}
    bought = sum(v[2] for v in volumes.values())
    rows = []
    for sid in sorted(names, key=lambda i: (-volumes.get(i, ("", 0, 0))[2], names[i])):
        _n, count, total = volumes.get(sid, ("", 0, 0))
        _r, back, qty = returned.get(sid, ("", 0, 0))
        rows.append(("line", (names[sid], str(count), total, _bp_text(total, bought), back,
                              _bp_text(back, total), str(qty), str(earlier.get(sid, 0)))))
    back_total = sum(v[1] for v in returned.values())
    rows.append(("grand", ("الإجمالي", str(sum(v[1] for v in volumes.values())), bought, _bp_text(bought, bought) if bought else "",
                           back_total, _bp_text(back_total, bought), str(sum(v[2] for v in returned.values())),
                           str(sum(earlier.values())))))
    tie = _tie(_ledger_net(con, "2110", start, end, "purchase_invoice", credit=True), bought, "2110")
    return Table("supplier_performance", TITLES["supplier_performance"],
                 f"من {start} إلى {end} · المرتجعات بتاريخ ترحيلها وتشمل فواتير الفترات السابقة، "
                 f"والنسبة = تسوية المرتجعات الصافية ÷ مشتريات الفترة نفسها (فارغة بلا مشتريات) · {tie}",
                 ("المورد", "الفواتير", "المشتريات", "حصة المورد", "مرتجعات التسوية", "نسبة المرتجع",
                  "كمية مرتجعة", "منها لفواتير قبل الفترة"),
                 (TEXT, CODE, MONEY, CODE, MONEY, CODE, CODE, CODE), tuple(rows), 0)


def returns(con, start: str, end: str) -> Table:
    """Sale returns by reason and by item, sound against defective, tied to account 4190."""
    start, end = _range(start, end)
    base = ("FROM sale_return_lines rl JOIN sale_returns r ON r.id = rl.return_id JOIN sale_lines sl "
            "ON sl.id = rl.sale_line_id JOIN items i ON i.id = sl.item_id WHERE r.return_date BETWEEN ? AND ? ")
    sums = ("count(DISTINCT r.id), coalesce(sum(CASE rl.condition WHEN 'sound' THEN rl.qty END), 0), "
            "coalesce(sum(CASE rl.condition WHEN 'defective' THEN rl.qty END), 0), sum(rl.value - rl.tax_amount) ")
    rows, total = [], 0
    for title, label, group in (("حسب السبب", "r.reason", "r.reason"), ("حسب الصنف", "i.code || ' · ' || i.name", "i.id")):
        data = con.execute(f"SELECT {label}, {sums}{base}GROUP BY {group} ORDER BY sum(rl.value - rl.tax_amount) DESC, 1",
                           (start, end)).fetchall()
        section = sum(d[4] for d in data)
        rows.append(("head", (title, "", "", "", "")))
        rows += [("line", (name, str(n), str(sound), str(bad), value)) for name, n, sound, bad, value in data]
        rows.append(("total", ("المجموع", "", str(sum(d[2] for d in data)), str(sum(d[3] for d in data)), section)))
        total = section
    docs = con.execute(
        "SELECT r.number, r.return_date, coalesce(c.name, 'بيع بلا عميل'), s.number, r.reason, "
        "coalesce(sum(CASE rl.condition WHEN 'sound' THEN rl.qty END), 0), "
        "coalesce(sum(CASE rl.condition WHEN 'defective' THEN rl.qty END), 0), sum(rl.value - rl.tax_amount) "
        "FROM sale_returns r JOIN sales s ON s.id = r.sale_id LEFT JOIN customers c ON c.id = s.customer_id "
        "JOIN sale_return_lines rl ON rl.return_id = r.id WHERE r.return_date BETWEEN ? AND ? "
        "GROUP BY r.id ORDER BY r.return_date, r.id", (start, end)).fetchall()
    rows.append(("head", ("قائمة المستندات", "", "", "", "")))
    rows += [("line", (f"{no} · {day} · {customer} · فاتورة {sale} · {reason}", "1", str(sound), str(bad), value))
             for no, day, customer, sale, reason, sound, bad, value in docs]
    rows.append(("total", ("المجموع", "", str(sum(d[5] for d in docs)), str(sum(d[6] for d in docs)), sum(d[7] for d in docs))))
    tie = _tie(_ledger_net(con, "4190", start, end), total, "4190")
    return Table("returns", TITLES["returns"], f"من {start} إلى {end} · القيمة دون الضريبة · {tie}",
                 ("البيان", "المرتجعات", "سليم", "معيب", "القيمة"),
                 (TEXT, CODE, CODE, CODE, MONEY), tuple(rows), 0)


def tradein_profitability(con, start: str, end: str, exchange: str = "all") -> Table:
    """Gross profit per sale invoice; old-goods columns are filled only where the invoice took old goods.

    Item revenue and cost come from the item profit report's own engine. The old item's received value is a
    settlement fact and its resale cost basis, so it is never added into a profit. Everything is "as of end".
    """
    start, end = _range(start, end)
    exchange = exchange or "all"
    labels = dict(tradein_report.EXCHANGE_CHOICES)
    if exchange not in labels:
        raise ReportError("اختيار الاستبدال غير معروف")
    # One snapshot for every query, so a posting committed mid-read cannot split the figures; a caller
    # already inside a transaction has that view by itself.
    with nullcontext() if con.in_transaction else read_snapshot(con):
        deals = tradein_report.collect(con, start, end, exchange)
        with_tax = tax_settings.load(con).enabled      # the tax-inclusive breakeven column only means anything then
    old = exchange != "without"
    columns = [("الفاتورة", CODE, lambda r: r.number), ("التاريخ", DATE, lambda r: r.sale_date),
               ("العميل", TEXT, lambda r: r.customer), ("صافي الإيراد", MONEY, lambda r: r.revenue),
               ("التكلفة", MONEY, lambda r: r.cost), ("ربح الأصناف", MONEY, lambda r: r.items_profit)]
    if old:
        columns += [("قيمة القديم المستلم", MONEY, lambda r: r.received_value if r.has_trade_in else None),
                    ("قيمة القديم المتبقي", MONEY, lambda r: r.remaining_value if r.has_trade_in else None),
                    ("ربح القديم المباع", MONEY, lambda r: r.realized_old_profit if r.has_trade_in else None)]
    columns += [("ربح الفاتورة", MONEY, lambda r: r.invoice_profit),
                ("مدفوع بفاتورة البيع", MONEY, lambda r: r.collected_at_sale),
                ("المردود للعميل", MONEY, lambda r: r.refunded)]
    summed = len(columns) - 3                          # every money column up to here adds across invoices
    if old:
        columns.append(("التعادل قبل الضريبة", MONEY, lambda r: r.compensation_before_tax))
        if with_tax:
            columns.append(("التعادل شامل الضريبة", MONEY, lambda r: r.compensation_with_tax))
    rows = [("line", tuple(cell(r) for _h, _k, cell in columns)) for r in deals]
    grand = ["", "", "الإجمالي"] + [sum(cells[i] or 0 for _kind, cells in rows) for i in range(3, summed + 3)]
    rows.append(("grand", tuple(grand + [None] * (len(columns) - len(grand)))))
    note = "مجمل الربح قبل المصروفات ودون فوائد التقسيط · المدفوع بالفاتورة لا يشمل الآجل ولا مقدم العقد ولا أي سداد لاحق · المردود هو ما خرج من الصندوق والبنوك والمحافظ"
    if old:
        note += " · التعادل هو كامل سعر بيع القديم المتبقي ليصل ربح فاتورته إلى الصفر"
    return Table("tradein_profitability", TITLES["tradein_profitability"],
                 f"من {start} إلى {end} · {labels[exchange]} · حسب تاريخ الفاتورة، ونتائجها حتى {end} · {note}",
                 tuple(h for h, _k, _c in columns), tuple(k for _h, k, _c in columns), tuple(rows), 2)


def supplier_aging(con, end: str, *, due_only: bool = False) -> Table:
    """Open supplier balances by days past due; returns and payments settle the oldest invoice first."""
    _s, end = _range("0001-01-01", end)
    today = date.fromisoformat(end)
    invoices: dict[int, list] = {}      # supplier -> [name, [[due, open]]]
    for sid, name, days, day, total, fixed_due in con.execute(
            "SELECT s.id, s.name, s.payment_days, p.invoice_date, p.total, p.due_date FROM purchase_invoices p "
            "JOIN suppliers s ON s.id = p.supplier_id JOIN journal_entries e ON e.id = p.journal_entry_id "
            "WHERE e.entry_date <= ? ORDER BY p.invoice_date, p.id", (end,)):
        # a converted quote fixes its own due date at posting; other invoices follow the supplier's current terms
        due = fixed_due or (date.fromisoformat(day) + timedelta(days=days)).isoformat()
        invoices.setdefault(sid, [name, []])[1].append([due, total])
    for sid, name, days, day, amount in con.execute(
            f"SELECT s.id, s.name, s.payment_days, o.opening_date, o.amount FROM {_OPENING_LINES_AS_OF} o "
            "JOIN suppliers s ON s.id = o.supplier_id ORDER BY o.opening_date DESC, o.id DESC", {"end": end}):
        due = (date.fromisoformat(day) + timedelta(days=days)).isoformat()
        invoices.setdefault(sid, [name, []])[1].insert(0, [due, amount])        # the opening is the oldest debt
    settled: dict[int, int] = {}
    for sid, net in con.execute(
            # settlement_amount, not the inventory book value, is what actually changed what's owed (as in supplier_balances)
            "SELECT r.supplier_id, sum(CASE r.kind WHEN 'return' THEN r.settlement_amount ELSE -r.settlement_amount END) "
            "FROM purchase_returns r JOIN journal_entries e ON e.id = r.journal_entry_id "
            "WHERE e.entry_date <= ? GROUP BY r.supplier_id", (end,)):
        settled[sid] = net
    for sid, net in con.execute(
            "SELECT supplier_id,sum(effect) FROM supplier_payment_events "
            "WHERE payment_date<=? GROUP BY supplier_id", (end,)):
        settled[sid] = settled.get(sid, 0) + net
    names = purchase_report.supplier_labels(con)
    rows = []
    for sid in sorted(set(invoices) | set(settled), key=lambda i: names[i]):
        left = settled.get(sid, 0)
        buckets = [0] * len(BUCKETS)
        for due, amount in invoices.get(sid, (None, []))[1]:
            take = min(max(left, 0), amount)
            left -= take
            if amount - take > 0 and (not due_only or due <= end):
                late = (today - date.fromisoformat(due)).days
                buckets[next(i for i, (limit, _t) in enumerate(BUCKETS) if limit is None or late <= limit)] += amount - take
        credit = 0 if due_only else -max(left, 0)  # supplier credit is not an amount payable
        if sum(buckets) or credit:
            rows.append(("line", (names[sid], *buckets, credit, sum(buckets) + credit)))
    totals = [sum(r[1][1 + i] for r in rows) for i in range(len(BUCKETS) + 2)]
    rows.append(("grand", ("الإجمالي", *totals)))
    ledger_2110 = con.execute(
        "SELECT coalesce(sum(l.credit) - sum(l.debit), 0) FROM journal_lines l JOIN journal_entries e "
        "ON e.id = l.entry_id WHERE e.status = 'posted' AND l.account_code = '2110' AND e.entry_date <= ?",
        (end,)).fetchone()[0]
    return Table("supplier_aging", TITLES["supplier_aging"],
                 f"حتى {end} · حسب تاريخ استحقاق الفاتورة · "
                 f"{'المستحق حتى اليوم فقط' if due_only else _tie(ledger_2110, totals[-1], '2110')}",
                 ("المورد", *(t for _l, t in BUCKETS), "رصيد لنا", "الإجمالي"),
                 (TEXT, *([MONEY] * (len(BUCKETS) + 2))), tuple(rows), 0)


ITEM_CARD_LABELS = {"receipt": "استلام شراء", "issue": "صرف", "return": "مرتجع بيع", "restock": "عكس مرتجع مورد",
                    "adjust_in": "زيادة جرد", "adjust_out": "عجز جرد", "opening_in": "رصيد افتتاحي",
                    "opening_out": "عكس رصيد افتتاحي", "correction_in": "تصحيح كمية (دخول مخزون)",
                    "correction_out": "تصحيح كمية (خروج مخزون)"}


def item_card(con, item_id: str, start: str, end: str) -> Table:
    """Every stock movement of one item with its lot and running quantity, opening balance first."""
    start, end = _range(start, end)
    try:
        item = con.execute(f"SELECT id, code, name FROM items WHERE id = ? AND kind IN {item_kind_sql.in_list()}",
                           (int(item_id),)).fetchone()
    except ValueError:
        item = None
    if item is None:
        raise ReportError("اختر صنفًا مخزّنًا")
    opening = con.execute("SELECT coalesce(sum(qty), 0) FROM stock_movements WHERE item_id = ? AND date(at) < ?",
                          (item[0], start)).fetchone()[0]
    rows = [("head", ("", "رصيد أول الفترة", "", "", str(opening), ""))]
    running = opening
    later = lot_dot.LaterCorrections(con)
    from morv.infra import inventory
    fields, join = "NULL, NULL, NULL, NULL", ""
    if inventory.has_column(con, "stock_movements", "correction_id"):
        fields = "qc.number, qc.kind, qc.doc_type, qc.direction"
        join = ("LEFT JOIN quantity_corrections qc ON qc.id = coalesce(m.correction_id, "
                "CASE WHEN si.source_type='quantity_correction' THEN si.source_id END) ")
    for at, kind, qty, ref, dot, src_type, src_no, pr_no, number, action, doc, direction in con.execute(
            "SELECT m.at, m.kind, m.qty, l.ref_no, coalesce(l.dot, ''), si.source_type, "
            f"coalesce(s.number, ''), coalesce(prt.number, ''), {fields} FROM stock_movements m "
            "JOIN stock_lots l ON l.id = m.lot_id LEFT JOIN stock_issues si ON si.id = m.issue_id "
            "LEFT JOIN sales s ON si.source_type = 'sale' AND s.id = si.source_id "
            "LEFT JOIN purchase_return_lines prl ON prl.id = m.purchase_return_line_id "
            "LEFT JOIN purchase_returns prt ON prt.id = prl.return_id "
            f"{join}WHERE m.item_id = ? AND date(m.at) BETWEEN ? AND ? ORDER BY m.at, m.id", (item[0], start, end)):
        running += qty
        if number:
            prefix = "عكس " if action == "reversal" else ""
            source = "بيع" if doc == "sale" else "شراء"
            change = "زيادة" if direction == "increase" else "نقص"
            label = f"{prefix}تصحيح كمية {source} ({change})"
        elif kind == "issue" and src_type == "purchase_return":
            label = "مرتجع للمورد"
        else:
            label = ITEM_CARD_LABELS[kind]
        rows.append(("line", (at[:10], label, f"{ref}" + (f" · DOT {dot}{later.note(ref, at)}" if dot else ""), number or src_no or pr_no,
                              str(qty), str(running))))
    closing = running
    rows.append(("grand", ("", "رصيد آخر الفترة", "", "", str(closing), "")))
    on_hand = con.execute("SELECT coalesce(sum(qty_on_hand), 0) FROM stock_lots WHERE item_id = ?",
                          (item[0],)).fetchone()[0]
    after = con.execute("SELECT coalesce(sum(qty), 0) FROM stock_movements WHERE item_id = ? AND date(at) > ?",
                        (item[0], end)).fetchone()[0]
    tie = "يطابق رصيد الدفعات" if closing + after == on_hand else f"تحذير: رصيد الدفعات الحالي = {on_hand}"
    return Table("item_card", TITLES["item_card"],
                 f"{item[1]} · {item[2]} · تاريخ التسجيل من {start} إلى {end} · {tie}",
                 ("تاريخ التسجيل", "الحركة", "الدفعة", "المرجع", "الكمية", "الرصيد"),
                 (DATE, TEXT, CODE, CODE, CODE, CODE), tuple(rows), 1)


_VAT_RECONCILIATION = """
        WITH period_entries AS (
            SELECT id, entry_date, source_type, source_id FROM journal_entries
            WHERE status='posted' AND entry_date BETWEEN :start AND :end
        ), docs AS (
            SELECT e.id, 'sale' AS kind, s.number AS document, 0 AS input_vat, s.tax_total AS output_vat
            FROM sales s JOIN period_entries e
                ON e.id=s.journal_entry_id AND e.source_type='sale' AND e.source_id=s.id
            --OLD_GOODS_ARM--
            UNION ALL
            SELECT e.id, 'sale_return', r.number, 0, -r.tax_total
            FROM sale_returns r JOIN period_entries e
                ON e.id=r.journal_entry_id AND e.source_type='sale_return' AND e.source_id=r.id
            UNION ALL
            SELECT e.id, 'installment_interest', c.number, 0, c.tax_amount
            FROM installment_contracts c JOIN period_entries e
                ON e.id=c.journal_entry_id AND e.source_type='installment_contract' AND e.source_id=c.id
            WHERE c.tax_amount > 0
            UNION ALL
            SELECT e.id, 'purchase', p.number, coalesce(sum(l.deductible_tax_amount),0), 0
            FROM purchase_invoices p JOIN period_entries e
                ON e.id=p.journal_entry_id AND e.source_type='purchase_invoice' AND e.source_id=p.id
            LEFT JOIN purchase_lines l ON l.invoice_id=p.id
            GROUP BY e.id
            UNION ALL
            SELECT e.id, CASE r.kind WHEN 'return' THEN 'purchase_return' ELSE 'purchase_reversal' END, r.number,
                CASE r.kind WHEN 'return' THEN -r.deductible_tax_total ELSE r.deductible_tax_total END, 0
            FROM purchase_returns r JOIN period_entries e
                ON e.id=r.journal_entry_id AND e.source_type='purchase_return' AND e.source_id=r.id
            UNION ALL
            SELECT e.id, coalesce(o.kind,m.kind), m.number,
                CASE WHEN m.debit_account='1520' THEN m.amount WHEN m.credit_account='1520' THEN -m.amount ELSE 0 END,
                CASE WHEN m.credit_account='2350' THEN m.amount WHEN m.debit_account='2350' THEN -m.amount ELSE 0 END
            FROM treasury_movements m JOIN period_entries e
                ON e.id=m.journal_entry_id AND e.source_type='treasury_movement' AND e.source_id=m.id
            LEFT JOIN treasury_movements o ON o.id=m.reverses_id
            WHERE coalesce(o.kind,m.kind) IN ('vat_settlement','vat_payment') AND m.vat_period_end IS NOT NULL
        ), vat_entries AS (
            SELECT e.id, e.entry_date,
                sum(CASE WHEN l.account_code='1520' THEN l.debit-l.credit ELSE 0 END) AS i,
                sum(CASE WHEN l.account_code='2350' THEN l.credit-l.debit ELSE 0 END) AS o
            FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id
            WHERE e.status='posted' AND e.entry_date<=:end AND l.account_code IN ('1520','2350')
            GROUP BY e.id
        ), paired AS (
            SELECT d.id, d.kind, d.document, d.input_vat AS expected_i, d.output_vat AS expected_o,
                coalesce(v.i,0) AS i, coalesce(v.o,0) AS o,
                CASE WHEN d.input_vat<>coalesce(v.i,0) OR d.output_vat<>coalesce(v.o,0) THEN 1 ELSE 0 END AS bad
            FROM docs d LEFT JOIN vat_entries v ON v.id=d.id
            UNION ALL
            SELECT v.id, 'other', NULL, NULL, NULL, v.i, v.o, 1 FROM vat_entries v
            WHERE v.entry_date>=:start AND NOT EXISTS (SELECT 1 FROM docs d WHERE d.id=v.id)
        )
"""


def _vat_reconciliation(con) -> str:
    """The document query; the old-goods arm exists only once its table does (older fixtures lack it)."""
    def has(table):
        return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
    arm = (_OLD_GOODS_VAT_ARM + (_OLD_GOODS_VAT_REVERSAL_ARM if has("old_goods_sale_reversals") else "")
           if has("old_goods_sales") else "")
    return _VAT_RECONCILIATION.replace("--OLD_GOODS_ARM--\n", arm)


_OLD_GOODS_VAT_ARM = """            UNION ALL
            SELECT e.id, 'old_goods_sale', g.number, 0, g.tax_total
            FROM old_goods_sales g JOIN period_entries e
                ON e.id=g.journal_entry_id AND e.source_type='old_goods_sale' AND e.source_id=g.id
            WHERE g.tax_total > 0
"""
_OLD_GOODS_VAT_REVERSAL_ARM = """            UNION ALL
            SELECT e.id, 'old_goods_sale', v.number, 0, -g.tax_total
            FROM old_goods_sale_reversals v JOIN old_goods_sales g ON g.id=v.sale_id JOIN period_entries e
                ON e.id=v.journal_entry_id AND e.source_type='old_goods_sale_reversal' AND e.source_id=v.id
            WHERE g.tax_total > 0
"""


def vat(con, start: str, end: str) -> Table:
    """Posted VAT in normal account signs: input debit-positive, output credit-positive.

    Compare each posted document to its own journal, in one read snapshot. Other
    movements are visible, never assumed to be tax payments or netted into document VAT.
    """
    start, end = _range(start, end)
    data = con.execute(_vat_reconciliation(con) + """
        SELECT kind, sum(i), sum(o), sum(bad) FROM paired GROUP BY kind
        UNION ALL
        SELECT 'opening', coalesce(sum(i),0), coalesce(sum(o),0), 0
        FROM vat_entries WHERE entry_date<:start
        """, {"start": start, "end": end}).fetchall()
    groups = {kind: (i, o, bad) for kind, i, o, bad in data}

    def get(kind):
        return groups.get(kind, (0, 0, 0))

    opening_i, opening_o, _ = get("opening")
    sale, sale_return = get("sale")[1], get("sale_return")[1]
    purchase, purchase_return, reversal = (get(k)[0] for k in
                                           ("purchase", "purchase_return", "purchase_reversal"))
    interest = get("installment_interest")[1]
    old_goods_tax = get("old_goods_sale")[1]
    net_o = sale + sale_return + interest + old_goods_tax
    net_i = purchase + purchase_return + reversal
    period_i = sum(v[0] for k, v in groups.items() if k != "opening")
    period_o = sum(v[1] for k, v in groups.items() if k != "opening")
    other_i, other_o, _ = get("other")
    settled, paid = -get("vat_settlement")[1], -get("vat_payment")[1]
    closing_i, closing_o = opening_i + period_i, opening_o + period_o
    accounts = dict(account_choices(con))
    input_account = accounts.get("1520", "1520")
    output_account = accounts.get("2350", "2350")
    rows = [
        ("head", ("ضريبة المخرجات", "")),
        ("line", ("ضريبة المبيعات", sale)),
        ("line", ("ضريبة مرتجعات البيع", sale_return)),
        *([("line", ("ضريبة بيع القديم", old_goods_tax))] if old_goods_tax or "old_goods_sale" in groups else []),
        *([("line", ("ضريبة فوائد التقسيط", interest))] if interest or "installment_interest" in groups else []),
        ("total", ("صافي ضريبة المخرجات", net_o)),
        ("head", ("ضريبة المدخلات القابلة للخصم", "")),
        ("line", ("ضريبة المشتريات القابلة للخصم", purchase)),
        ("line", ("ضريبة مرتجعات الشراء القابلة للخصم", purchase_return)),
        ("line", ("ضريبة عكس مرتجعات الشراء", reversal)),
        ("total", ("صافي ضريبة المدخلات", net_i)),
        ("total", ("صافي ضريبة الفترة قبل التسويات", net_o - net_i)),
        ("head", ("أرصدة دفتر الأستاذ", "")),
        ("line", (f"رصيد {input_account} أول الفترة (مدين)", opening_i)),
        ("line", (f"رصيد {output_account} أول الفترة (دائن)", opening_o)),
        ("line", ("تسويات الضريبة بين الحسابين (صافي العكس)", settled)),
        ("line", ("سداد الضريبة (صافي العكس)", paid)),
        ("line", (f"حركات أخرى في {input_account}", other_i)),
        ("line", (f"حركات أخرى في {output_account}", other_o)),
        ("line", (f"رصيد {input_account} آخر الفترة (مدين)", closing_i)),
        ("line", (f"رصيد {output_account} آخر الفترة (دائن)", closing_o)),
        ("grand", ("صافي الرصيد الختامي (دائن / مدين بالسالب)", closing_o - closing_i)),
    ]
    mismatches = sum(v[2] for k, v in groups.items() if k not in ("opening", "other"))
    unknown = get("other")[2]
    if mismatches or unknown:
        note = f"تحذير: {mismatches} مستند غير مطابق و{unknown} قيد غير مصنف؛ لا يعتمد التقرير قبل المراجعة"
    else:
        note = "مستندات الفترة تطابق الدفتر"
    return Table("vat", TITLES["vat"],
                 f"من {start} إلى {end} · {note} · الموجب مستحق والسالب رصيد مدين في الصافي",
                 ("البيان", "المبلغ"), (TEXT, MONEY), tuple(rows), 0)


def vat_differences(con, start: str, end: str) -> Table:
    """Explain the same posted-entry exceptions as VAT, without offsetting different accounts."""
    start, end = _range(start, end)
    exceptions = con.execute(_vat_reconciliation(con) + """
        SELECT e.entry_date, e.id, e.source_type, e.source_id, p.kind, p.document,
            p.expected_i, p.expected_o, p.i, p.o
        FROM paired p JOIN period_entries e ON e.id=p.id
        WHERE p.bad=1
        ORDER BY e.entry_date, e.id, p.kind
        """, {"start": start, "end": end}).fetchall()
    rows = []
    mismatches = unknown = 0
    for day, entry, source, source_id, kind, document, expected_i, expected_o, actual_i, actual_o in exceptions:
        unclassified = kind == "other"
        unknown += int(unclassified)
        mismatches += int(not unclassified)
        for account, expected, actual in (("1520", expected_i, actual_i), ("2350", expected_o, actual_o)):
            if unclassified:
                if not actual and (actual_i or actual_o):
                    continue
            elif expected == actual:
                continue
            rows.append(("line", (day, document or f"{source}#{source_id}", str(entry), account,
                                  expected, actual, None if expected is None else actual - expected)))
    note = (f"تحذير: {mismatches} مستند غير مطابق و{unknown} قيد غير مصنف؛ لا يعتمد التقرير قبل المراجعة"
            if exceptions else "لا توجد فروق في مطابقة القيود المرتبطة بالمستندات")
    return Table("vat_differences", TITLES["vat_differences"],
                 f"من {start} إلى {end} · {note} · الفرق = القيد − المستند؛ الفراغ يعني قيدًا غير مصنف",
                 ("التاريخ", "المستند / المصدر", "القيد", "الحساب", "ضريبة المستند", "ضريبة القيد", "الفرق"),
                 (DATE, CODE, CODE, CODE, MONEY, MONEY, MONEY), tuple(rows), 1)


def build(con, key: str, start: str, end: str, account: str = "", compare: bool = False,
          full: bool = False) -> Table:
    if key == "vat":
        return vat(con, start, end)
    if key == "vat_differences":
        return vat_differences(con, start, end)
    if key == "income":
        return income(con, start, end, compare)
    if key == "trial":
        return trial_balance(con, end)
    if key == "balance_sheet":
        return balance_sheet(con, end)
    if key == "cash_flow":
        return cash_flow(con, start, end)
    if key == "deposit_balances":
        return deposit_balances(con, end)
    if key == "bank_reconciliations":
        return bank_reconciliations(con, account, start, end)
    if key == "partner_distributions":
        return partner_distributions(con, start, end)
    if key == "ledger":
        return account_statement(con, account, start, end)
    if key == "sales_profit":
        return sales_profit(con, start, end, account, compare)
    if key == "aging":
        return installment_aging(con, end)
    if key == "installment_expected":
        return installment_expected(con, start, end)
    if key == "installment_efficiency":
        return installment_efficiency(con, start, end)
    if key == "installment_late":
        return installment_late(con, end)
    if key == "installment_interest":
        return installment_interest(con, end)
    if key == "credit_aging":
        return credit_aging(con, end, due_only=account == "due")
    if key == "partner":
        return partner_statement(con, account, start, end)
    if key == "daily_sales":
        return daily_sales(con, start, end)
    if key == "top_items":
        return top_items(con, start, end)
    if key == "slow_moving":
        return slow_moving(con, end, account)
    if key == "journal":
        return journal(con, start, end, full)
    if key == "suppliers":
        return supplier_balances(con, end)
    if key == "suspended":
        return suspended(con)
    if key == "cash_count_history":
        return cash_count_history(con, start, end)
    if key == "stock_valuation":
        return stock_valuation(con, end)
    if key == "reorder_level":
        return reorder_level(con)
    if key == "dot_ages":
        return dot_ages(con, end)
    if key == "inventory_turnover":
        return inventory_turnover(con, start, end)
    if key == "count_variances":
        return count_variances(con, start, end)
    if key == "expenses":
        return expenses(con, start, end)
    if key == "collections":
        return collections(con, start, end)
    if key == "purchases":
        return purchases(con, start, end, account or "supplier", compare)
    if key == "purchase_returns":
        return purchase_returns(con, start, end)
    if key == "supplier_performance":
        return supplier_performance(con, start, end)
    if key == "returns":
        return returns(con, start, end)
    if key == "tradein_profitability":
        return tradein_profitability(con, start, end, account)
    if key == "supplier_aging":
        return supplier_aging(con, end, due_only=account == "due")
    if key == "item_card":
        return item_card(con, account, start, end)
    raise ReportError("تقرير غير معروف")


def restrict(table: Table, can_cost: bool) -> Table:
    """Drop the columns, and subtitle parts naming them, that reveal cost without cost rights."""
    hidden = report_access.hidden_columns(table.key)
    if can_cost or not hidden:
        return table
    keep = [i for i, h in enumerate(table.headers) if h not in hidden]
    stretch = sum(1 for i in keep if i < table.stretch)
    centered = tuple(keep.index(i) for i in table.centered if i in keep)      # indexes shift when columns hide
    return replace(table, subtitle=report_access.clean_subtitle(table.subtitle), centered=centered,
                   headers=tuple(table.headers[i] for i in keep), kinds=tuple(table.kinds[i] for i in keep),
                   rows=tuple((kind, tuple(cells[i] for i in keep)) for kind, cells in table.rows), stretch=stretch)


def _cost_access(con, actor, key: str) -> bool:
    rights = users.permissions(con, actor) if actor is not None else set()
    return _check_rights(rights, key)


def available_keys(con, actor) -> set[str]:
    """One live permission snapshot for the picker. Builds still recheck independently."""
    rights = users.permissions(con, actor) if actor is not None else set()
    allowed = set()
    for key in KEYS:
        try:
            _check_rights(rights, key)
        except ReportError:
            continue
        allowed.add(key)
    return allowed


def _check_rights(rights, key: str) -> bool:
    if report_access.VIEW_PERMISSION not in rights:
        raise ReportError("لا تملك صلاحية الاطلاع على التقارير")
    extra = report_access.EXTRA_PERMISSION.get(key)
    if extra and extra not in rights:
        raise ReportError("هذا التقرير يلزم له صلاحية الاطلاع على الخزينة")
    can_cost = report_access.COST_PERMISSION in rights
    if report_access.requires_cost(key) and not can_cost:
        raise ReportError("هذا التقرير يعرض التكلفة؛ يلزم صلاحية رؤية التكلفة والهامش")
    return can_cost


def require_table(con, actor, table: Table) -> None:
    if report_access.leaks(table.key, table.headers, _cost_access(con, actor, table.key)):
        raise ReportError("لم تعد تملك صلاحية رؤية التكلفة والهامش")


def build_for(con, actor, key: str, start: str, end: str, account: str = "", compare: bool = False,
              full: bool = False) -> Table:
    """Check live rights before and after building, never widening the initial access."""
    can_cost = _cost_access(con, actor, key)
    table = build(con, key, start, end, account, compare, full)
    current_cost = _cost_access(con, actor, key)
    return restrict(table, can_cost and current_cost)


def export_for(con, actor, table: Table, path: str, render) -> None:
    """Render to a private sibling file; check live rights again at each publication attempt."""
    require_table(con, actor, table)
    fd, part = tempfile.mkstemp(prefix=Path(path).name + ".", suffix=".part", dir=Path(path).parent)
    os.close(fd)
    try:
        render(table, part)
        _publish(part, path, authorize=lambda: require_table(con, actor, table))
    finally:
        Path(part).unlink(missing_ok=True)


def _cell(value, kind: str) -> str:
    return fmt(value) if kind == MONEY and type(value) is int else ("" if value is None else str(value))


_FORMULA_LEAD = ("=", "+", "-", "@", "\t", "\r")
_NEGATIVE_NUMBER = re.compile(r"-[0-9]+(\.[0-9]+)?")


def _safe(text: str) -> str:
    """Neutralise spreadsheet formulas: a text cell starting with =+-@ would run when opened in Excel."""
    if text.startswith(_FORMULA_LEAD) and not _NEGATIVE_NUMBER.fullmatch(text):     # a plain number is no formula
        return "'" + text
    return text


def _csv_row(cells, kinds) -> list[str]:
    return [_cell(v, k).replace(",", "") if k == MONEY else _safe(_cell(v, k)) for v, k in zip(cells, kinds, strict=True)]


def _csv_head(w, title: str, subtitle: str, headers) -> None:
    w.writerow([_safe(title)])
    w.writerow([_safe(subtitle)])
    w.writerow([_safe(h) for h in headers])


def to_csv(table: Table, path: str) -> None:
    """UTF-8 with BOM so Excel opens Arabic correctly; money as plain pounds with two decimals."""
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        _csv_head(w, table.title, headline(table), table.headers)
        for _kind, cells in table.rows:
            w.writerow(_csv_row(cells, table.kinds))
