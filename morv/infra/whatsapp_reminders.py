"""Read-only, recipient-bound installment reminders from the current collection view."""
from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import date, timedelta

from morv.core.money import fmt
from morv.core.text import ltr
from morv.core.whatsapp import WhatsAppError
from morv.core.whatsapp_policy import configured_message, confirmed_phone, require_enabled
from morv.infra import installment_view, shop, whatsapp, whatsapp_consents
from morv.infra.db.connection import read_snapshot
from morv.infra.users import require


@dataclass(frozen=True)
class ReminderRow:
    no: int
    due_date: str
    remaining: int
    paid: int
    days_from_due: int


@dataclass(frozen=True)
class ReminderRecipient:
    contract_id: int
    customer_id: int
    name: str
    contract_number: str
    phones: tuple[str, ...]
    rows: tuple[ReminderRow, ...]


@dataclass(frozen=True)
class ReminderPreview:
    contract_id: int
    customer_id: int
    phone: str
    row: ReminderRow
    overdue_amount: int
    remaining_total: int
    day: str
    message: str


def _recipient(con, by, contract_id, today):
    config, customer_id, name = whatsapp.reminder_context(con, by, contract_id)
    phones = whatsapp_consents.consented_phones(con, "customer", customer_id, "installment_reminder")
    if not phones:
        raise WhatsAppError("لا توجد موافقة واتساب سارية لتذكيرات العميل")
    view = installment_view.collection_view(con, contract_id, today.isoformat())
    rows = tuple(
        ReminderRow(row.no, row.due_date, row.remaining, row.paid, offset)
        for row in view.rows if row.remaining > 0
        and (offset := (today - date.fromisoformat(row.due_date)).days) in config.reminder_offsets
    )
    if not rows:
        raise WhatsAppError("لا توجد أقساط مستحقة للتذكير اليوم وفق الإعدادات")
    return ReminderRecipient(contract_id, customer_id, name, view.number, phones, rows), config, view


def _day(today):
    try:
        # A reference day is not a financial posting date.
        return date.fromisoformat(today) if today is not None else date.today()
    except (ValueError, TypeError) as error:
        raise WhatsAppError("تاريخ التذكير غير صالح") from error


def reminder_recipient(con, by, contract_id: int, *, today: str | None = None) -> ReminderRecipient:
    with read_snapshot(con):
        recipient, _, _ = _recipient(con, by, contract_id, _day(today))
        return recipient


def prepare_reminder_preview(con, by, contract_id: int, customer_id: int, row_no: int,
                             selected_phone: str, *, today: str | None = None) -> ReminderPreview:
    """Prepare a current reminder for one explicitly selected unpaid schedule row."""
    with nullcontext() if con.in_transaction else read_snapshot(con):
        day = _day(today)
        recipient, config, view = _recipient(con, by, contract_id, day)
        if type(customer_id) is not int or customer_id != recipient.customer_id:
            raise WhatsAppError("العقد لا يخص العميل المحدد")
        phone = whatsapp_consents.require_current(
            con, "customer", customer_id, "installment_reminder", selected_phone)
        row = next((r for r in recipient.rows if type(row_no) is int and r.no == row_no), None)
        if row is None:
            raise WhatsAppError("القسط غير مستحق للتذكير اليوم أو تمت تسويته")
        identity = shop.load(con)
        values = {
            "اسم_العميل": recipient.name, "رقم_العقد": recipient.contract_number,
            "رقم_القسط": str(row.no), "تاريخ_الاستحقاق": ltr(row.due_date),
            "المبلغ_المستحق": fmt(row.remaining), "المبلغ_المدفوع": fmt(row.paid),
            "المبلغ_المتأخر": fmt(view.overdue_amount), "الرصيد_المتبقي": fmt(view.remaining_total),
            "اسم_المحل": identity.name, "رقم_التواصل": identity.whatsapp or identity.phone,
        }
        message = configured_message(config, "installment_reminder", values)
        return ReminderPreview(contract_id, customer_id, phone, row, view.overdue_amount,
                               view.remaining_total, day.isoformat(), message)


def _eligible_ids(con, config, day, query):
    dates = tuple((day - timedelta(days=offset)).isoformat() for offset in config.reminder_offsets)
    if not dates:
        return ()
    marks = ",".join("?" for _ in dates)
    like = f"%{(query or '').strip()}%"
    candidates = con.execute(
        "SELECT DISTINCT c.id, cu.mobile, cu.mobile2, g.phone "
        "FROM installment_rows r JOIN installment_contracts c ON c.id=r.contract_id "
        "JOIN customers cu ON cu.id=c.customer_id "
        "JOIN whatsapp_consents g ON g.customer_id=cu.id AND g.purpose='installment_reminder' "
        "AND g.revoked_at IS NULL "
        f"WHERE r.due_date IN ({marks}) AND cu.active=1 AND cu.whatsapp_ok=1 AND c.whatsapp_ok=1 "
        "AND (cu.name LIKE ? OR cu.mobile LIKE ? OR c.number LIKE ?) "
        "AND r.amount+r.tax > "
        "coalesce((SELECT sum(amount) FROM installment_payment_lines WHERE row_id=r.id),0) + "
        "coalesce((SELECT sum(amount) FROM installment_return_allocations WHERE row_id=r.id),0) "
        "AND NOT EXISTS (SELECT 1 FROM whatsapp_consents newer WHERE newer.customer_id=g.customer_id "
        "AND newer.phone=g.phone AND newer.purpose=g.purpose AND newer.id>g.id)",
        (*dates, like, like, like)).fetchall()
    eligible = set()
    for contract_id, primary, alternate, phone in candidates:
        try:
            confirmed_phone(primary, alternate, phone)
        except WhatsAppError:
            continue
        eligible.add(contract_id)
    return tuple(sorted(eligible))


def _enabled_config(con, by):
    try:
        whatsapp.require_communication(con, by, "installments.manage")
        config = whatsapp.load(con)
        require_enabled(config, "installment_reminder")
    except WhatsAppError:
        return None
    return config


def reminders_enabled(con, by):
    return _enabled_config(con, by) is not None


def _authorized_ids(con, by, day, query):
    config = _enabled_config(con, by)
    return _eligible_ids(con, config, day, query) if config is not None else ()


def reminder_count(con, by, *, today=None):
    """Count eligible contracts without loading list KPIs; reuse the caller's read snapshot."""
    day = _day(today)
    with nullcontext() if con.in_transaction else read_snapshot(con):
        return len(_authorized_ids(con, by, day, ""))


def reminder_list_view(con, by, query="", *, today=None, limit=None, offset=0):
    """Filter authorized reminder candidates before paging; preserve the ordinary search KPIs."""
    day = _day(today)
    with read_snapshot(con):
        require(con, by, "installments.manage", WhatsAppError)
        ids = _authorized_ids(con, by, day, query)
        view = installment_view.list_view(con, query=query, filter_key="reminders",
                                          today=day.isoformat(), limit=limit, offset=offset,
                                          reminder_ids=ids)
        return replace(view, reminder_count=len(ids))
