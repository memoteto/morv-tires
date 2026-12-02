"""Read-only, recipient-bound installment reminders from the current collection view."""
from dataclasses import dataclass
from datetime import date

from morv.core.money import fmt
from morv.core.whatsapp import WhatsAppError
from morv.core.whatsapp_policy import configured_message
from morv.infra import installment_view, ledger, shop, whatsapp, whatsapp_consents
from morv.infra.db.connection import read_snapshot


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
        return date.fromisoformat(ledger.valid_date(
            today if today is not None else date.today().isoformat(), "تاريخ التذكير"))
    except (ValueError, TypeError) as error:
        raise WhatsAppError("تاريخ التذكير غير صالح") from error


def reminder_recipient(con, by, contract_id: int, *, today: str | None = None) -> ReminderRecipient:
    with read_snapshot(con):
        recipient, _, _ = _recipient(con, by, contract_id, _day(today))
        return recipient


def prepare_reminder_preview(con, by, contract_id: int, customer_id: int, row_no: int,
                             selected_phone: str, *, today: str | None = None) -> ReminderPreview:
    """Prepare a current reminder for one explicitly selected unpaid schedule row."""
    with read_snapshot(con):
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
            "رقم_القسط": str(row.no), "تاريخ_الاستحقاق": row.due_date,
            "المبلغ_المستحق": fmt(row.remaining), "المبلغ_المدفوع": fmt(row.paid),
            "المبلغ_المتأخر": fmt(view.overdue_amount), "الرصيد_المتبقي": fmt(view.remaining_total),
            "اسم_المحل": identity.name, "رقم_التواصل": identity.whatsapp or identity.phone,
        }
        message = configured_message(config, "installment_reminder", values)
        return ReminderPreview(contract_id, customer_id, phone, row, view.overdue_amount,
                               view.remaining_total, day.isoformat(), message)
