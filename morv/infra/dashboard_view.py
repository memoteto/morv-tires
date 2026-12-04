"""Read-only aggregates for the home dashboard: period KPIs, alerts, and recent activity."""
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from morv.core.sales_rules import PAYMENT_ACCOUNT
from morv.infra import business_alerts, cash_closing, installment_view, ledger, users
from morv.infra.business_alerts import Alert as Alert
from morv.infra.business_alerts import _old_dot_alert as _old_dot_alert

CASH_ACCOUNTS = ("1110", "1130", "1210", "1220", "1230")
PERIODS = (("today", "اليوم"), ("week", "هذا الأسبوع"), ("month", "هذا الشهر"))
KPI_PERMISSIONS = {
    "sales": frozenset({"sales.post", "reports.view"}),
    "coll": frozenset({"reports.view"}),
    "due": frozenset({"installments.manage"}),
    "cash": frozenset({"treasury.view"}),
    "recent": frozenset({"sales.post"}),
}


def visible_groups(con, by) -> frozenset[str]:
    if by is None:
        return frozenset(KPI_PERMISSIONS)
    permissions = users.permissions(con, by)
    return frozenset(key for key, required in KPI_PERMISSIONS.items() if required & permissions)


@dataclass(frozen=True)
class DashboardView:
    period: str
    sales_total: int | None
    sales_count: int | None
    collected_total: int | None
    due_count: int | None
    due_amount: int | None
    cash_balance: int | None
    chart_days: tuple            # (label_date, total) x7, oldest first
    alerts: tuple
    recent: tuple                 # (number, customer_name, methods, total, sale_date)
    pay_today: tuple              # (method, amount), today only
    top_month: tuple              # (item_name, qty), this month only
    account_balances: tuple[tuple[str, int], ...] = ()
    last_closing: tuple | None = None     # (closing date, actual time, difference)
    unclosed_days: int = 0
    chart_counts: tuple[int, ...] = ()    # invoices per chart day, same order as chart_days
    chart_total: int | None = 0           # sum of the seven chart days
    allowed: frozenset[str] = frozenset()


def _period_start(period: str, today: date) -> str:
    if period == "week":
        return (today - timedelta(days=today.weekday())).isoformat()
    if period == "month":
        return today.replace(day=1).isoformat()
    return today.isoformat()


def _sales_in(con: sqlite3.Connection, start: str, end: str) -> tuple[int, int]:
    return con.execute("SELECT coalesce(sum(total), 0), count(*) FROM sales WHERE sale_date BETWEEN ? AND ?",
                       (start, end)).fetchone()


def _collections_in(con: sqlite3.Connection, start: str, end: str) -> tuple:
    rows = con.execute(
        "SELECT l.account_code, sum(l.debit) FROM journal_lines l "
        "JOIN journal_entries e ON e.id = l.entry_id "
        "WHERE e.status = 'posted' AND e.entry_date BETWEEN ? AND ? "
        "AND e.source_type IN ('sale', 'installment_contract', 'installment_payment') "
        "AND l.account_code IN ('1110', '1210', '1220', '1230') AND l.debit > 0 "
        "GROUP BY l.account_code ORDER BY sum(l.debit) DESC, l.account_code", (start, end)).fetchall()
    methods = {code: method for method, code in PAYMENT_ACCOUNT.items()}
    return tuple((methods[code], amount) for code, amount in rows)


def get(con: sqlite3.Connection, period: str = "today", today: str | None = None, *, by=None,
        include_alerts: bool = True) -> DashboardView:
    today_d = date.fromisoformat(today) if today else date.today()
    today_s = today_d.isoformat()
    start = _period_start(period, today_d)
    allowed = visible_groups(con, by)
    sales_total, sales_count = _sales_in(con, start, today_s) if "sales" in allowed else (None, None)
    collected_total = (sum(amount for _, amount in _collections_in(con, start, today_s))
                       if "coll" in allowed else None)

    due_count = due_amount = None
    if "due" in allowed:
        due = installment_view.list_view(con, filter_key="all", today=today_s)
        due_count = sum(row.amount_now > 0 for row in due.rows)
        due_amount = due.kpis.late_amount + due.kpis.today_amount
    account_balances = ()
    cash_balance = None
    last_closing = None
    unclosed_days = 0
    if "cash" in allowed:
        account_balances = tuple((code, ledger.account_balance(con, code)) for code in CASH_ACCOUNTS)
        cash_balance = sum(amount for _, amount in account_balances)
        latest = cash_closing.latest_closing(con)
        last_closing = (latest[2], latest[3], latest[4]) if latest else None
        unclosed_days = cash_closing.unclosed_days(con, today_s)

    chart_days, chart_counts = (), ()
    if "sales" in allowed:
        days = [(today_d - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
        per_day = {d: (total, n) for d, total, n in con.execute(
            "SELECT sale_date, coalesce(sum(total), 0), count(*) FROM sales WHERE sale_date BETWEEN ? AND ? "
            "GROUP BY sale_date", (days[0], today_s))}
        chart_days = [(d, per_day.get(d, (0, 0))[0]) for d in days]
        chart_counts = tuple(per_day.get(d, (0, 0))[1] for d in days)

    alerts = business_alerts.get(con, today_s, by=by) if include_alerts else ()

    recent = ()
    if "recent" in allowed:
        recent = con.execute(
            "SELECT s.number, coalesce(c.name, 'عميل نقدي'), "
            "(SELECT group_concat(DISTINCT p.method) FROM sale_payments p WHERE p.sale_id = s.id), s.total, s.sale_date "
            "FROM sales s LEFT JOIN customers c ON c.id = s.customer_id ORDER BY s.id DESC LIMIT 5").fetchall()

    pay_today, top_month = (), ()
    if "coll" in allowed:
        pay_today = _collections_in(con, today_s, today_s)

        month_start = today_d.replace(day=1).isoformat()
        top_month = con.execute(
            "SELECT i.name, sum(sl.qty) q FROM sale_lines sl JOIN sales s ON s.id = sl.sale_id "
            "JOIN items i ON i.id = sl.item_id WHERE s.sale_date BETWEEN ? AND ? "
            "GROUP BY sl.item_id ORDER BY q DESC LIMIT 5", (month_start, today_s)).fetchall()

    return DashboardView(period, sales_total, sales_count, collected_total, due_count, due_amount, cash_balance,
                         tuple(chart_days), tuple(alerts), tuple(recent), tuple(pay_today), tuple(top_month), account_balances,
                         last_closing, unclosed_days,
                         chart_counts, sum(total for _, total in chart_days) if "sales" in allowed else None,
                         allowed)
