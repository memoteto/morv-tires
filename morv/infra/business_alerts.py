"""Read-only business alerts shared by the dashboard and notification center."""
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from morv.infra import (backup, bank_reconciliation, cash_closing, installment_view, interest_review,
                        inventory_writedowns, ledger, period_lock, reports, safe_count, stock_asof,
                        stock_view, suspended_balances, users, whatsapp_reminders)

OLD_DOT_YEARS = stock_view.OLD_DOT_YEARS


@dataclass(frozen=True)
class Alert:
    tone: str
    kind: str              # Stable source identifier; the UI formats the wording.
    count: int
    amount: int
    detail: str             # a customer name, an item name, or the backup message verbatim; "" if none
    nav_key: str | None
    through: str | None = None  # immutable review cutoff for scoped actions


def _due_alerts(con: sqlite3.Connection, today_s: str) -> list[Alert]:
    alerts = []
    late = installment_view.list_view(con, filter_key="late", today=today_s)
    if late.kpis.late_count:
        oldest = max((date.fromisoformat(today_s) - date.fromisoformat(r.next_due)).days for r in late.rows)
        alerts.append(Alert("bad", "late", late.kpis.late_count, late.kpis.late_amount,
                            f"أقدمها متأخر {oldest} يومًا", "installments"))
    due_today = installment_view.list_view(con, filter_key="today", today=today_s)
    if due_today.kpis.today_count:
        detail = due_today.rows[0].customer_name if len(due_today.rows) == 1 else ""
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
    condition, cutoff = stock_view.old_dot_condition(today)
    rows = con.execute(
        "SELECT l.qty_on_hand, i.name FROM stock_lots l JOIN items i ON i.id = l.item_id "
        f"WHERE {condition} ORDER BY l.mfg_key, l.id", (cutoff,)).fetchall()
    count = sum(qty for qty, _ in rows)
    oldest_name = rows[0][1] if rows else ""
    if not count:
        return None
    return Alert("warn", "old_dot", count, 0, oldest_name or "", "inventory")


def get(con: sqlite3.Connection, today: str | None = None, *, by=None, cache=None) -> tuple[Alert, ...]:
    """Use existing alert rules; by=None is the internal unrestricted reporting API."""
    today_d = date.fromisoformat(today) if today else date.today()
    today_s = today_d.isoformat()
    permissions = users.permissions(con, by) if by is not None else set(_PERMISSIONS.values())
    permitted = lambda kind: _PERMISSIONS[kind] in permissions
    alerts = _due_alerts(con, today_s) if permitted('late') else []
    if by is not None and permitted("whatsapp_reminders") and "whatsapp.communicate" in permissions:
        count = whatsapp_reminders.reminder_count(con, by, today=today_s)
        if count:
            alerts.append(Alert("warn", "whatsapp_reminders", count, 0, "", "installments"))
    old_dot = _old_dot_alert(con, today_d) if permitted('old_dot') else None
    if old_dot:
        alerts.append(old_dot)
    safe_alert = _safe_alert(con, today_s) if permitted('safe_count') else None
    if safe_alert:
        alerts.append(safe_alert)
    if permitted('backup'):
        level, msg = backup.health(con)
        alerts.append(Alert({"ok": "ok", "warn": "warn", "danger": "bad"}[level], "backup", 0, 0, msg, "settings"))
    alerts.extend(_management_alerts(con, today_d, permitted, cache))

    return tuple(alerts)


def can_open(con, by, nav_key: str, *, kind=None) -> bool:
    if kind == "whatsapp_reminders":
        return nav_key == "installments" and allowed(con, by, kind)
    if nav_key == "treasury":
        if kind in ('cash_close', 'period_lock', 'bank_review'):
            return allowed(con, by, kind)
        return users.has_permission(con, by, "treasury.view")
    if nav_key == "reports":
        return users.has_permission(con, by, "reports.view")
    return nav_key in ("installments", "inventory", "settings")


_PERMISSIONS = {
    "late": "installments.manage", "due_today": "installments.manage",
    "whatsapp_reminders": "installments.manage",
    "old_dot": "stock.pick_lot", "safe_count": "treasury.view",
    "backup": "settings.edit", "cash_close": "treasury.close",
    "period_lock": "period.lock", "interest": "installments.manage",
    "low_stock": "items.manage", "supplier_due": "reports.view", "credit_due": "reports.view",
    "pending_contract": "installments.manage", "bank_review": "treasury.close",
    "suspended_review": "reports.view",
}


def allowed(con, by, kind):
    if kind == "whatsapp_reminders":
        return whatsapp_reminders.reminders_enabled(con, by)
    return kind in _PERMISSIONS and users.has_permission(con, by, _PERMISSIONS[kind])


def active(con, by, today=None, *, cache=None):
    kwargs = {'cache': cache} if cache is not None else {}
    return tuple(sorted(visible(con, by, get(con, today, by=by, **kwargs)),
                        key=lambda a: (0 if a.tone == "bad" else 1 if a.kind == "due_today" else 2, a.kind)))


def visible(con, by, alerts):
    """Recheck current permissions before publishing a potentially older worker snapshot."""
    permissions = users.permissions(con, by)
    filtered = tuple(a for a in alerts if a.tone != 'ok' and _PERMISSIONS.get(a.kind) in permissions
                     and (a.kind != "whatsapp_reminders" or allowed(con, by, a.kind)))
    return alerts if filtered == alerts else filtered


def _cached(con, cache, key, day, tables, extra, load):
    """Reuse expensive reviews until their immutable document streams or editable terms change.

    Financial documents are append-only, including reversals. MAX(id) is indexed;
    party terms are editable and deliberately compared in full. No database writes.
    """
    if cache is None:
        return load()
    keys = {'installment_return_adjustments': 'return_id'}
    signature = (day, *(con.execute(f'SELECT max({keys.get(table, "id")}) FROM {table}').fetchone()[0]
                        for table in tables), extra)
    old = cache.get(key)
    if old is None or old[0] != signature:
        cache[key] = (signature, load())
    return cache[key][1]


def _management_alerts(con, today, permitted, cache):
    alerts = []
    day = today.isoformat()
    through = interest_review.default_through(today)
    if permitted('cash_close'):
        state = cash_closing.coverage(con, (today - timedelta(days=1)).isoformat())
        if state.missing_days or state.late_lines:
            alerts.append(Alert('warn', 'cash_close', len(state.missing_days), 0,
                                f'{len(state.missing_days)} أيام سابقة بلا إقفال · '
                                f'{state.late_lines} حركات تحتاج مراجعة التغطية', 'treasury'))
    if permitted('pending_contract'):
        waiting = installment_view.invoices_without_contract(con)
        if waiting:
            alerts.append(Alert('bad', 'pending_contract', len(waiting), 0,
                                f'{len(waiting)} فواتير تقسيط بانتظار استكمال العقد', 'installments'))
    period = permitted('period_lock')
    bank = permitted('bank_review')
    last = period_lock.latest_lock(con) if period or bank else None
    after = last[2] if last else '0001-01-01'
    unlocked = after < through
    items = ()
    if permitted('interest') or (period and unlocked):
        items = _cached(con, cache, 'interest', through,
                        ('installment_contracts', 'installment_rows', 'interest_recognitions',
                         'interest_recognition_reversals', 'sale_returns', 'installment_return_adjustments'), (),
                        lambda: interest_review.review(con, through))
        if items and permitted('interest'):
            attention = sum(i.status != interest_review.READY for i in items)
            alerts.append(Alert('bad' if attention else 'warn', 'interest', len(items),
                                sum(i.amount or 0 for i in items),
                                f'{len(items)} أشهر تحتاج إجراء حتى {through} · {attention} حالات للمراجعة',
                                'installments'))
    if unlocked and (period or bank):
        checks = bank_reconciliation.lock_checks(con, through)
        pending = bank_reconciliation.review_checks(con, through, checks=checks)
        if bank and pending:
            urgent = any(c.issue in ('drift', 'difference') for c in pending)
            alerts.append(Alert('bad' if urgent else 'warn', 'bank_review', len(pending), 0,
                                f'{len(pending)} حسابات تحتاج مراجعة المطابقة حتى {through}', 'treasury', through))
        if period:
            activity = con.execute("SELECT 1 FROM journal_entries WHERE status='posted' "
                                   "AND entry_date > ? AND entry_date <= ? LIMIT 1", (after, through)).fetchone()
            till = cash_closing.coverage(con, through)
            negative = _cached(con, cache, 'negative_history', through, ('cost_layers', 'cost_allocations'), (),
                               lambda: stock_asof.negative_history(con, through))
            other = period_lock.additional_blockers(con, through, negative=negative)
            notes = inventory_writedowns.revaluation_warnings(con, through)
            # Previously approved differences alone do not create a new period reminder.
            # Once review is warranted, show the actual blockers for the new period,
            # including any difference requiring a fresh period-specific approval.
            other_blocked = bool(other or items or till.never_closed or till.missing_days or till.late_lines)
            if activity or other_blocked or pending or notes:
                blocked = other_blocked or any(c.problem for c in checks)
                detail = (f'موانع قفل حتى {through}؛ راجع إجراءات الفترة والتنبيهات المرتبطة' if blocked else
                          f'تنبيهات تقييم تحتاج مراجعة حتى {through}' if notes else
                          f'نشاط في فترة منتهية لم تُقفل حتى {through}')
                alerts.append(Alert('bad' if blocked else 'warn', 'period_lock', 1, 0, detail, 'treasury'))
    if permitted('suspended_review'):
        state = suspended_balances.build(con)
        drift_count = bool(state.shortage_drift) + bool(state.overage_drift)
        if drift_count:
            alerts.append(Alert('bad', 'suspended_review', drift_count, 0,
                                'عدم تطابق مستندات الفروق مع الدفتر؛ راجع تقرير الأرصدة المعلقة', 'reports'))
    if permitted('low_stock'):
        rows = stock_view.summary(con, filter_key='low', limit=-1)
        if rows:
            alerts.append(Alert('warn', 'low_stock', len(rows), 0,
                                f'{len(rows)} أصناف تحت حد الطلب', 'inventory'))
    if permitted('supplier_due'):
        terms = tuple(con.execute('SELECT id, name, payment_days FROM suppliers ORDER BY id'))
        table = _cached(con, cache, 'supplier_due', day,
                        ('purchase_invoices', 'purchase_returns', 'treasury_movements', 'personal_funding_documents',
                         'opening_balances'),
                        terms, lambda: reports.supplier_aging(con, day, due_only=True))
        _debt_alert(alerts, table, 'supplier_due', 'موردين لهم مستحقات حان سدادها')
    if permitted('credit_due'):
        terms = (tuple(con.execute('SELECT id, name, credit_days FROM customers ORDER BY id')),
                 con.execute("SELECT max(id) FROM sale_payments WHERE method='credit'").fetchone()[0])
        table = _cached(con, cache, 'credit_due', day,
                        ('sale_returns', 'customer_receipts', 'customer_deposits', 'opening_balances'),
                        terms, lambda: reports.credit_aging(con, day, due_only=True))
        _debt_alert(alerts, table, 'credit_due', 'عملاء لهم مديونيات حان تحصيلها')
    return alerts


def _debt_alert(alerts, table, kind, description):
    rows = [cells for row_kind, cells in table.rows if row_kind == 'line' and cells[-1] > 0]
    if rows:
        alerts.append(Alert('warn', kind, len(rows), sum(c[-1] for c in rows),
                            f'{len(rows)} {description}', 'reports'))
