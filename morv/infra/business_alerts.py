"""Read-only business alerts shared by the dashboard and notification center."""
import sqlite3
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta

from morv.infra import backup, installment_view, ledger, safe_count, users

OLD_DOT_YEARS = 3


@dataclass(frozen=True)
class Alert:
    tone: str
    kind: str              # Stable source identifier; the UI formats the wording.
    count: int
    amount: int
    detail: str             # a customer name, an item name, or the backup message verbatim; "" if none
    nav_key: str | None


def _due_alerts(con: sqlite3.Connection, today_s: str) -> list[Alert]:
    alerts = []
    late = installment_view.list_view(con, filter_key="late", today=today_s)
    if late.kpis.late_count:
        oldest = max((date.fromisoformat(today_s) - date.fromisoformat(r.next_due)).days for r in late.rows)
        alerts.append(Alert("bad", "late", late.kpis.late_count, late.kpis.late_amount,
                            f"أقدمها متأخر {oldest} يومًا", "installments"))
    due_today = installment_view.list_view(con, filter_key="today", today=today_s)
    if due_today.kpis.today_count:
        customers = con.execute(
            "SELECT DISTINCT c.id, cu.name FROM installment_rows r "
            "JOIN installment_contracts c ON c.id = r.contract_id "
            "JOIN customers cu ON cu.id = c.customer_id WHERE r.due_date = ? "
            "AND r.amount + r.tax > coalesce((SELECT sum(p.amount) FROM installment_payment_lines p "
            "WHERE p.row_id = r.id), 0)", (today_s,)).fetchall()
        detail = customers[0][1] if len(customers) == 1 else ""
        alerts.append(Alert("warn", "due_today", due_today.kpis.today_count, due_today.kpis.today_amount,
                            detail, "installments"))
    return alerts


def _safe_alert(con: sqlite3.Connection, today_s: str) -> Alert | None:
    """Warns when the safe holds money and was never counted, or not counted for a week."""
    balance = ledger.account_balance(con, safe_count.SAFE)
    days = safe_count.days_since_count(con, today_s)
    if balance == 0 or (days is not None and days <= safe_count.ALERT_AFTER_DAYS):
        return None
    return Alert("warn", "safe_count", -1 if days is None else days, balance, "", "treasury")


def _old_dot_alert(con: sqlite3.Connection, today: date) -> Alert | None:
    year = today.year - OLD_DOT_YEARS
    anniversary = date(year, today.month, min(today.day, monthrange(year, today.month)[1]))
    # DOT identifies a week, so wait until the whole manufacturing week has aged.
    sunday = anniversary - timedelta(days=anniversary.isoweekday() % 7)
    iso_year, week, _ = sunday.isocalendar()
    cutoff = (iso_year % 100) * 100 + week
    rows = con.execute(
        "SELECT l.qty_on_hand, i.name FROM stock_lots l JOIN items i ON i.id = l.item_id "
        "WHERE i.kind = 'tire' AND l.qty_on_hand > 0 AND l.mfg_key IS NOT NULL "
        "AND l.mfg_key <= ? ORDER BY l.mfg_key, l.id", (cutoff,)).fetchall()
    count = sum(qty for qty, _ in rows)
    oldest_name = rows[0][1] if rows else ""
    if not count:
        return None
    return Alert("warn", "old_dot", count, 0, oldest_name or "", "inventory")


def get(con: sqlite3.Connection, today: str | None = None, *, by=None) -> tuple[Alert, ...]:
    """Use existing alert rules; by=None is the internal unrestricted reporting API."""
    today_d = date.fromisoformat(today) if today else date.today()
    today_s = today_d.isoformat()
    alerts = _due_alerts(con, today_s)
    old_dot = _old_dot_alert(con, today_d)
    if old_dot:
        alerts.append(old_dot)
    level, msg = backup.health(con)
    safe_alert = _safe_alert(con, today_s) if by is None or users.has_permission(con, by, "treasury.view") else None
    if safe_alert:
        alerts.append(safe_alert)
    alerts.append(Alert({"ok": "ok", "warn": "warn", "danger": "bad"}[level], "backup", 0, 0, msg, "settings"))

    return tuple(alerts)


def can_open(con, by, nav_key: str) -> bool:
    if nav_key == "treasury":
        return users.has_permission(con, by, "treasury.view")
    return nav_key in ("installments", "inventory", "settings")


_PERMISSIONS = {
    "late": "installments.manage", "due_today": "installments.manage",
    "old_dot": "stock.pick_lot", "safe_count": "treasury.view",
    "backup": "settings.edit", "cash_close": "treasury.close",
    "period_lock": "period.lock", "interest": "installments.manage",
    "low_stock": "items.manage", "supplier_due": "reports.view", "credit_due": "reports.view",
}


def allowed(con, by, kind):
    return kind in _PERMISSIONS and users.has_permission(con, by, _PERMISSIONS[kind])


def active(con, by, today=None):
    return tuple(sorted((a for a in get(con, today, by=by)
                         if a.tone != "ok" and allowed(con, by, a.kind)),
                        key=lambda a: (0 if a.tone == "bad" else 1, a.kind)))
