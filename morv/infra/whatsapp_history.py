"""Record manual WhatsApp handoff attempts and employee attestations without message contents."""
import json
import sqlite3
from contextlib import nullcontext
from dataclasses import dataclass

from morv.core.whatsapp import WhatsAppError
from morv.infra import users, whatsapp, whatsapp_documents, whatsapp_receipts, whatsapp_reminders, whatsapp_returns
from morv.infra import internal_documents, internal_recipients, shared_documents, whatsapp_quote, whatsapp_shared_documents
from morv.infra.db.connection import read_snapshot, transaction

_PREFIX = "whatsapp.contact."
_KINDS = {
    **{kind: (party, permission) for kind, (party, permission, _) in internal_documents.KINDS.items()},
    **{kind: (party, permission) for kind, (party, permission, _) in shared_documents.KINDS.items()},
    "purchase_request": ("supplier", "purchases.requests.view"),
    "supplier_offer": ("supplier", "purchases.rfq.view"),
    "supplier_award": ("supplier", "purchases.rfq.view"),
    "sale": ("customer", "sales.post"),
    "sale_quote": ("customer", "sales.quote.view"),
    "customer_statement": ("customer", "reports.view"),
    "supplier_statement": ("supplier", "reports.view"),
    "installment_reminder": ("customer", "installments.manage"),
    "customer_receipt": ("customer", "receipts.post"),
    "installment_receipt": ("customer", "installments.manage"),
    "sale_return": ("customer", "sales.return"),
    "purchase_return": ("supplier", "purchases.post"),
}
_OUTCOMES = ("opened", "failed")
_ENTITY = "whatsapp.contact"
_EVENTS = tuple(_PREFIX + x for x in (*_OUTCOMES, "confirmed"))


@dataclass(frozen=True)
class Contact:
    id: int
    at: str
    user_id: int
    username: str
    kind: str
    reference: str
    phone_suffix: str
    status: str
    confirmed_at: str | None


def _fresh(con, by, data):
    from morv.infra import purchase_request_communication, rfq_communication
    if isinstance(data, rfq_communication.Preview):
        fresh = rfq_communication.prepare(con, by, data.kind, data.identity, data.revision,
                                          data.supplier_id, data.phone)
        return fresh, data.kind, data.supplier_id, data.identity, data.number, None
    if isinstance(data, purchase_request_communication.Preview):
        doc = data.request
        fresh = purchase_request_communication.prepare(con, by, doc.id, doc.revision_id, data.supplier_id, data.phone)
        return fresh, "purchase_request", data.supplier_id, doc.id, f"{doc.number} / {doc.revision_no}", None
    if isinstance(data, whatsapp_shared_documents.Preview):
        fresh = whatsapp_shared_documents.prepare(con, by, data.kind, data.identity, data.party_id, data.phone,
                                                  account_scope=data.account_scope, report_scope=data.report_scope)
        return fresh, data.kind, data.party_id, data.identity, data.number, None
    if isinstance(data, whatsapp_quote.QuotePreview):
        quote = data.quote
        fresh = whatsapp_quote.prepare(con, by, quote["quote_id"], quote["revision_id"], data.phone)
        return fresh, "sale_quote", data.customer_id, quote["quote_id"], f"{quote['number']} / {quote['revision_no']}", None
    if isinstance(data, whatsapp_documents.SalePreview):
        fresh = whatsapp_documents.prepare_sale_preview(con, by, data.sale.id, data.customer_id, data.phone)
        return fresh, "sale", data.customer_id, data.sale.id, data.sale.number, None
    if isinstance(data, whatsapp_documents.StatementPreview):
        fresh = whatsapp_documents.prepare_statement_preview(
            con, by, data.kind, data.party_id, data.phone, data.date_from, data.date_to)
        return fresh, f"{data.kind}_statement", data.party_id, data.party_id, f"{data.date_from} / {data.date_to}", None
    if isinstance(data, whatsapp_receipts.ReceiptPreview):
        doc = data.document
        fresh = whatsapp_receipts.prepare_receipt_preview(con, by, doc.kind, doc.id, doc.customer_id, data.phone)
        return fresh, doc.kind, doc.customer_id, doc.id, doc.number, None
    if isinstance(data, whatsapp_returns.ReturnPreview):
        doc = data.document
        fresh = whatsapp_returns.prepare_return_preview(con, by, doc.kind, doc.id, doc.party_id, data.phone)
        return fresh, doc.kind, doc.party_id, doc.id, doc.number, None
    if isinstance(data, whatsapp_reminders.ReminderPreview):
        fresh = whatsapp_reminders.prepare_reminder_preview(
            con, by, data.contract_id, data.customer_id, data.row.no, data.phone)
        number = con.execute("SELECT number FROM installment_contracts WHERE id=?", (data.contract_id,)).fetchone()[0]
        return fresh, "installment_reminder", data.customer_id, data.contract_id, f"{number} / {data.row.no}", data.row.no
    raise WhatsAppError("نوع مستند التواصل غير مدعوم")


def begin(con, by, data):
    """Commit intent before handing data to an external application."""
    try:
        with transaction(con):
            fresh, kind, party_id, document_id, reference, row_no = _fresh(con, by, data)
            if fresh != data:
                raise WhatsAppError("تغيرت بيانات المعاينة؛ راجع الرسالة ثم أعد المحاولة")
            detail = json.dumps({"document_id": document_id, "reference": reference,
                                 "row_no": row_no, "phone_suffix": fresh.phone[-4:]}, ensure_ascii=False)
            users.audit(con, by, _PREFIX + kind, _KINDS[kind][0], party_id, detail)
            return con.execute("SELECT last_insert_rowid()").fetchone()[0]
    except sqlite3.Error as error:
        raise WhatsAppError("تعذر تسجيل محاولة فتح واتساب؛ لم يُطلب فتح المحادثة") from error


def _attempt(con, by, attempt_id):
    row = con.execute("SELECT action,user_id FROM audit_log WHERE id=?", (attempt_id,)).fetchone()
    kind = row[0].removeprefix(_PREFIX) if row and row[0].startswith(_PREFIX) else ""
    if kind not in _KINDS or by is None or row[1] != by.id:
        raise WhatsAppError("محاولة التواصل غير موجودة أو لا تخص المستخدم الحالي")
    events = dict(con.execute("SELECT action,at FROM audit_log WHERE entity=? AND entity_id=? "
                              "AND action IN (?,?,?)", (_ENTITY, str(attempt_id), *_EVENTS)))
    return kind, events


def finish(con, by, attempt_id, opened):
    """Append the observed outcome even if authorization changed after external handoff."""
    if type(opened) is not bool:
        raise WhatsAppError("نتيجة فتح واتساب غير صالحة")
    status = "opened" if opened else "failed"
    try:
        with transaction(con):
            _, events = _attempt(con, by, attempt_id)
            existing = [x for x in _OUTCOMES if _PREFIX + x in events]
            if existing:
                if existing != [status]:
                    raise WhatsAppError("تم تسجيل نتيجة مختلفة لهذه المحاولة")
                return
            users.audit(con, by, _PREFIX + status, _ENTITY, attempt_id)
    except sqlite3.Error as error:
        raise WhatsAppError("تعذر حفظ نتيجة فتح واتساب؛ تحقق من المحادثة قبل إعادة المحاولة") from error


def confirm(con, by, attempt_id):
    """Only the initiating employee can attest to sending an accepted handoff."""
    try:
        with transaction(con):
            kind, events = _attempt(con, by, attempt_id)
            whatsapp.require_communication(con, by, _KINDS[kind][1])
            if kind in internal_documents.KINDS:
                try:
                    internal_recipients.require_manager(con, by)
                except ValueError as error:
                    raise WhatsAppError(str(error)) from error
            if _PREFIX + "opened" not in events or _PREFIX + "failed" in events:
                raise WhatsAppError("لا يمكن تأكيد إرسال محاولة لم يُقبل فتحها")
            if _PREFIX + "confirmed" not in events:
                users.audit(con, by, _PREFIX + "confirmed", _ENTITY, attempt_id)
    except sqlite3.Error as error:
        raise WhatsAppError("تعذر حفظ تأكيد الإرسال") from error


def _kinds(con, by, party_kind):
    permissions = users.permissions(con, by) if by is not None else set()
    if party_kind == "internal" and (by is None or not users.is_active_manager(con, by)):
        return ()
    return tuple(kind for kind, (party, permission) in _KINDS.items()
                 if party == party_kind and permission in permissions and "whatsapp.communicate" in permissions)


def can_view(con, by, party_kind):
    return bool(_kinds(con, by, party_kind))


def history(con, by, party_kind, party_id, *, offset=0, reminder=None, limit=100):
    """Read a bounded page of authorized history, including incomplete attempts."""
    if type(party_id) is not int or party_id <= 0 or type(offset) is not int or offset < 0:
        raise WhatsAppError("مرجع سجل التواصل غير صالح")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise WhatsAppError("حجم صفحة سجل التواصل غير صالح")
    try:
        with nullcontext() if con.in_transaction else read_snapshot(con):
            return _history(con, by, party_kind, party_id, offset, reminder, limit)
    except WhatsAppError:
        raise
    except (sqlite3.Error, KeyError, TypeError, ValueError) as error:
        raise WhatsAppError("تعذر قراءة سجل التواصل") from error


def _history(con, by, party_kind, party_id, offset, reminder, limit):
    kinds = _kinds(con, by, party_kind)
    if not kinds:
        raise WhatsAppError("لا تملك صلاحية الاطلاع على سجل التواصل")
    if reminder is not None:
        if "installment_reminder" not in kinds:
            raise WhatsAppError("لا تملك صلاحية تذكيرات الأقساط")
        kinds = ("installment_reminder",)
    marks = ",".join("?" for _ in kinds)
    args = (party_kind, str(party_id), *(_PREFIX + kind for kind in kinds))
    extra = ""
    if reminder is not None:
        extra = " AND json_extract(detail,'$.document_id')=? AND json_extract(detail,'$.row_no')=?"
        args += tuple(reminder)
    attempts = con.execute(
        f"SELECT id,at,user_id,username,action,detail FROM audit_log WHERE entity=? AND entity_id=? "
        f"AND action IN ({marks}){extra} ORDER BY id DESC LIMIT ? OFFSET ?", (*args, limit, offset)).fetchall()
    return _contacts(con, attempts)


def _contacts(con, attempts):
    if not attempts:
        return ()
    marks = ",".join("?" for _ in attempts)
    events = {}
    for identity, action, at in con.execute(
            f"SELECT entity_id,action,at FROM audit_log WHERE entity=? AND entity_id IN ({marks}) "
            "AND action IN (?,?,?) ORDER BY id",
            (_ENTITY, *(str(row[0]) for row in attempts), *_EVENTS)):
        events.setdefault(identity, {})[action.removeprefix(_PREFIX)] = at
    result = []
    for identity, at, user_id, username, action, detail in attempts:
        metadata = json.loads(detail)
        state = events.get(str(identity), {})
        status = "failed" if "failed" in state else "confirmed" if "confirmed" in state else (
            "opened" if "opened" in state else "unknown")
        result.append(Contact(identity, at, user_id, username, action.removeprefix(_PREFIX),
                              metadata["reference"], metadata["phone_suffix"], status, state.get("confirmed")))
    return tuple(result)
