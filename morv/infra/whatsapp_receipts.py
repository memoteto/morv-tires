"""Prepare immutable posted receipt snapshots for manually authorized WhatsApp handoff."""
from contextlib import nullcontext
from dataclasses import dataclass

from morv.core.money import fmt
from morv.core.whatsapp import WhatsAppError
from morv.core.whatsapp_policy import configured_message, require_enabled
from morv.infra import shop, whatsapp, whatsapp_consents
from morv.infra.db.connection import read_snapshot

PERMISSIONS = {"customer_receipt": "receipts.post", "installment_receipt": "installments.manage"}
METHOD_LABELS = {"cash": "نقدًا", "card": "بطاقة", "transfer": "تحويل", "wallet": "محفظة إلكترونية"}


@dataclass(frozen=True)
class ReceiptDocument:
    kind: str
    id: int
    number: str
    customer_id: int
    customer_name: str
    day: str
    method: str
    amount: int
    contract_number: str = ""
    allocations: tuple[tuple[int, str, int], ...] = ()


@dataclass(frozen=True)
class ReceiptRecipient:
    customer_id: int
    name: str
    phones: tuple[str, ...]


@dataclass(frozen=True)
class ReceiptPreview:
    document: ReceiptDocument
    phone: str
    shop: shop.Shop
    message: str


def _authorize(con, by, kind):
    if type(kind) is not str or kind not in PERMISSIONS:
        raise WhatsAppError("نوع الإيصال غير صالح")
    whatsapp.require_communication(con, by, PERMISSIONS[kind])
    config = whatsapp.load(con)
    require_enabled(config, kind)
    return config


def _document(con, kind, document_id):
    if type(document_id) is not int or document_id <= 0:
        raise WhatsAppError("هوية الإيصال غير صالحة")
    if kind == "customer_receipt":
        row = con.execute(
            "SELECT r.id,r.number,r.customer_id,c.name,r.receipt_date,r.method,r.amount "
            "FROM customer_receipts r JOIN customers c ON c.id=r.customer_id "
            "WHERE r.id=? AND c.active=1 AND r.kind='receipt' "
            "AND NOT EXISTS(SELECT 1 FROM customer_receipts x WHERE x.reverses_id=r.id)",
            (document_id,)).fetchone()
        if row is None:
            raise WhatsAppError("سند القبض غير موجود أو معكوس أو العميل موقوف")
        doc = ReceiptDocument(kind, *row)
    else:
        row = con.execute(
            "SELECT p.id,p.number,k.customer_id,c.name,p.payment_date,p.method,p.amount,k.number,k.id "
            "FROM installment_payments p JOIN installment_contracts k ON k.id=p.contract_id "
            "JOIN customers c ON c.id=k.customer_id "
            "WHERE p.id=? AND c.active=1 "
            "AND NOT EXISTS(SELECT 1 FROM sale_returns r WHERE r.sale_id=k.sale_id)",
            (document_id,)).fetchone()
        if row is None:
            raise WhatsAppError("الإيصال غير موجود أو للعقد مرتجعات أو العميل موقوف")
        allocations = tuple(con.execute(
            "SELECT r.no,r.due_date,l.amount FROM installment_payment_lines l "
            "JOIN installment_rows r ON r.id=l.row_id WHERE l.payment_id=? AND r.contract_id=? ORDER BY r.no",
            (document_id, row[-1])).fetchall())
        if not allocations or sum(line[2] for line in allocations) != row[6]:
            raise WhatsAppError("توزيع التحصيل لا يطابق مبلغ الإيصال؛ راجع المستند")
        doc = ReceiptDocument(kind, *row[:-1], allocations)
    if doc.method not in METHOD_LABELS or type(doc.amount) is not int or doc.amount <= 0:
        raise WhatsAppError("بيانات الإيصال المرحّل غير صالحة")
    return doc


def receipt_recipient(con, by, kind, document_id):
    with read_snapshot(con):
        _authorize(con, by, kind)
        doc = _document(con, kind, document_id)
        phones = whatsapp_consents.consented_phones(con, "customer", doc.customer_id, kind)
        if not phones:
            raise WhatsAppError("لا توجد موافقة واتساب سارية لهذا النوع من الإيصالات")
        return ReceiptRecipient(doc.customer_id, doc.customer_name, phones)


def prepare_receipt_preview(con, by, kind, document_id, customer_id, selected_phone):
    with nullcontext() if con.in_transaction else read_snapshot(con):
        config = _authorize(con, by, kind)
        doc = _document(con, kind, document_id)
        if type(customer_id) is not int or customer_id != doc.customer_id:
            raise WhatsAppError("الإيصال لا يخص العميل المحدد")
        phone = whatsapp_consents.require_current(con, "customer", customer_id, kind, selected_phone)
        identity = shop.load(con)
        values = {"اسم_العميل": doc.customer_name, "رقم_الإيصال": doc.number, "التاريخ": doc.day,
                  "المبلغ_المحصل": fmt(doc.amount), "طريقة_الدفع": METHOD_LABELS[doc.method],
                  "اسم_المحل": identity.name, "رقم_التواصل": identity.whatsapp or identity.phone}
        if kind == "installment_receipt":
            values["رقم_العقد"] = doc.contract_number
        return ReceiptPreview(doc, phone, identity, configured_message(config, kind, values))


def installment_receipts(con, by, contract_id, *, offset=0, limit=100):
    """Return eligible payment documents for one contract; never select a receipt implicitly."""
    if (type(contract_id) is not int or contract_id <= 0 or type(offset) is not int or offset < 0
            or type(limit) is not int or not 1 <= limit <= 100):
        raise WhatsAppError("مرجع سجل التحصيل غير صالح")
    with read_snapshot(con):
        _authorize(con, by, "installment_receipt")
        row = con.execute(
            "SELECT k.customer_id FROM installment_contracts k JOIN customers c ON c.id=k.customer_id "
            "WHERE k.id=? AND c.active=1 AND NOT EXISTS(SELECT 1 FROM sale_returns r WHERE r.sale_id=k.sale_id)",
            (contract_id,)).fetchone()
        if not row:
            raise WhatsAppError("العقد غير موجود أو له مرتجعات أو العميل موقوف")
        if not whatsapp_consents.consented_phones(con, "customer", row[0], "installment_receipt"):
            raise WhatsAppError("لا توجد موافقة واتساب سارية على إيصالات التحصيل")
        ids = con.execute("SELECT id FROM installment_payments WHERE contract_id=? ORDER BY id DESC LIMIT ? OFFSET ?",
                          (contract_id, limit, offset)).fetchall()
        return tuple(_document(con, "installment_receipt", identity) for (identity,) in ids)
