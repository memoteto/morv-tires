"""Prepare recipient-bound WhatsApp previews from posted documents and statements."""
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date

from morv.core.money import fmt
from morv.core.whatsapp import WhatsAppError
from morv.core.whatsapp_policy import configured_message, require_enabled
from morv.infra import (customer_statement, ledger, reports, rfq, sale_view, shop,
                        supplier_statement, whatsapp, whatsapp_consents)
from morv.infra.db.connection import read_snapshot


@dataclass(frozen=True)
class SalePreview:
    customer_id: int
    phone: str
    sale: sale_view.SaleView
    shop: shop.Shop
    message: str


@dataclass(frozen=True)
class SaleRecipient:
    customer_id: int
    name: str
    phones: tuple[str, ...]


def sale_recipient(con, by, sale_id: int) -> SaleRecipient:
    with read_snapshot(con):
        whatsapp.require_communication(con, by, "sales.post")
        require_enabled(whatsapp.load(con), "sale")
        if type(sale_id) is not int or sale_id <= 0:
            raise WhatsAppError("هوية الفاتورة غير صالحة")
        row = con.execute(
            "SELECT c.id,c.name FROM sales s JOIN customers c ON c.id=s.customer_id "
            "WHERE s.id=? AND c.active=1", (sale_id,)).fetchone()
        if row is None or sale_view.get_sale(con, sale_id).returned:
            raise WhatsAppError("لا يمكن معاينة واتساب لهذه الفاتورة")
        phones = whatsapp_consents.consented_phones(con, "customer", row[0], "sale")
        if not phones:
            raise WhatsAppError("لا توجد موافقة واتساب سارية لأرقام العميل")
        return SaleRecipient(row[0], row[1], phones)


def prepare_sale_preview(con, by, sale_id: int, customer_id: int, selected_phone: str) -> SalePreview:
    """Prepare only with current consent and both permissions; this does not send a message."""
    with nullcontext() if con.in_transaction else read_snapshot(con):
        whatsapp.require_communication(con, by, "sales.post")
        config = whatsapp.load(con)
        require_enabled(config, "sale")
        if any(type(identity) is not int or identity <= 0 for identity in (sale_id, customer_id)):
            raise WhatsAppError("هوية الفاتورة أو العميل غير صالحة")
        recipient = con.execute(
            "SELECT c.active FROM sales s JOIN customers c ON c.id=s.customer_id "
            "WHERE s.id=? AND c.id=?", (sale_id, customer_id)).fetchone()
        if recipient is None or recipient[0] != 1:
            raise WhatsAppError("الفاتورة لا تخص العميل المحدد أو العميل موقوف")
        phone = whatsapp_consents.require_current(con, "customer", customer_id, "sale", selected_phone)
        sale = sale_view.get_sale(con, sale_id)
        identity = shop.load(con)
        if sale.returned:
            raise WhatsAppError("للفاتورة مرتجعات؛ جهز مستند المرتجع عند إتاحة هذه الوظيفة")
        values = {"اسم_العميل": sale.customer_name, "رقم_الفاتورة": sale.number,
                  "التاريخ": sale.sale_date, "الإجمالي": fmt(sale.total), "اسم_المحل": identity.name,
                  "رقم_التواصل": identity.whatsapp or identity.phone}
        # Credit and installment allocations are not evidence of later collections.
        message = configured_message(config, "sale", values)
        return SalePreview(customer_id, phone, sale, identity, message)


@dataclass(frozen=True)
class RfqRecipients:
    request_id: int
    revision_id: int
    suppliers: tuple[tuple[int, str, tuple[str, ...]], ...]


@dataclass(frozen=True)
class RfqPreview:
    request_id: int
    revision_id: int
    supplier_id: int
    phone: str
    message: str


def _open_request(con, by, request_id, revision_id=None):
    whatsapp.require_communication(con, by, "purchases.rfq.view")
    try:
        request = rfq.get_request(con, by, request_id, revision_id=revision_id)
    except ValueError as error:
        raise WhatsAppError(str(error)) from error
    if request["state"] != "open" or request["expires"] < date.today().isoformat():
        raise WhatsAppError("الطلب ملغى أو منتهي؛ لا يمكن تجهيز رسالة واتساب له")
    return request


def rfq_recipients(con, by, request_id: int) -> RfqRecipients:
    """Only invited, active suppliers with a current RFQ grant are offered; others are never named."""
    with read_snapshot(con):
        require_enabled(whatsapp.load(con), "supplier_rfq")
        request = _open_request(con, by, request_id)
        suppliers = []
        for supplier_id in request["supplier_ids"]:
            row = con.execute("SELECT name FROM suppliers WHERE id=? AND active=1", (supplier_id,)).fetchone()
            phones = whatsapp_consents.consented_phones(con, "supplier", supplier_id, "supplier_rfq") if row else ()
            if phones:
                suppliers.append((supplier_id, row[0], phones))
        if not suppliers:
            raise WhatsAppError("لا يوجد مورد مدعو لديه موافقة واتساب سارية لطلبات عروض الأسعار")
        return RfqRecipients(request_id, request["revision_id"], tuple(suppliers))


def prepare_rfq_preview(con, by, request_id: int, revision_id: int, supplier_id: int,
                        selected_phone: str) -> RfqPreview:
    """The text lists the sealed revision lines only and names just the selected supplier."""
    with read_snapshot(con):
        config = whatsapp.load(con)
        require_enabled(config, "supplier_rfq")
        request = _open_request(con, by, request_id, revision_id)
        if type(supplier_id) is not int or supplier_id not in request["supplier_ids"]:
            raise WhatsAppError("المورد غير مدعو إلى هذا الطلب")
        row = con.execute("SELECT name FROM suppliers WHERE id=? AND active=1", (supplier_id,)).fetchone()
        if row is None:
            raise WhatsAppError("المورد غير موجود أو موقوف")
        phone = whatsapp_consents.require_current(con, "supplier", supplier_id, "supplier_rfq", selected_phone)
        identity = shop.load(con)
        lines = []
        for no, line in enumerate(request["lines"], start=1):
            text = f"{no}. {line['item_snapshot']['name']} — الكمية: {line['qty']}"
            if line["minimum_year"]:
                text += f" — أقل سنة تصنيع: {line['minimum_year']}"
            if line["notes"]:
                text += f" — {line['notes']}"
            lines.append(text)
        values = {"اسم_المورد": row[0], "رقم_الطلب": request["number"], "تاريخ_الطلب": request["issued"],
                  "صالح_حتى": request["expires"], "الأصناف": "\n".join(lines), "اسم_المحل": identity.name,
                  "رقم_التواصل": identity.whatsapp or identity.phone}
        message = configured_message(config, "supplier_rfq", values)
        return RfqPreview(request_id, request["revision_id"], supplier_id, phone, message)


@dataclass(frozen=True)
class StatementRecipient:
    kind: str
    party_id: int
    name: str
    phones: tuple[str, ...]


@dataclass(frozen=True)
class StatementPreview:
    kind: str
    party_id: int
    phone: str
    date_from: str
    date_to: str
    table: reports.Table
    shop: shop.Shop
    message: str


_STATEMENT_PARTIES = {"customer": ("customers", "العميل"), "supplier": ("suppliers", "المورد")}


def _statement_recipient(con, by, kind, party_id):
    whatsapp.require_communication(con, by, "reports.view")
    if type(kind) is not str or kind not in _STATEMENT_PARTIES or type(party_id) is not int or party_id <= 0:
        raise WhatsAppError("هوية مستلم كشف الحساب غير صالحة")
    config = whatsapp.load(con)
    purpose = f"{kind}_statement"
    require_enabled(config, purpose)
    table, _label = _STATEMENT_PARTIES[kind]
    row = con.execute(f"SELECT name FROM {table} WHERE id=? AND active=1", (party_id,)).fetchone()
    if row is None:
        raise WhatsAppError("المستلم غير موجود أو موقوف")
    phones = whatsapp_consents.consented_phones(con, kind, party_id, purpose)
    if not phones:
        raise WhatsAppError("لا توجد موافقة واتساب سارية على كشف الحساب")
    return StatementRecipient(kind, party_id, row[0], phones), config


def statement_recipient(con, by, kind, party_id):
    with read_snapshot(con):
        recipient, _config = _statement_recipient(con, by, kind, party_id)
        return recipient


def prepare_statement_preview(con, by, kind, party_id, selected_phone, date_from, date_to):
    with nullcontext() if con.in_transaction else read_snapshot(con):
        recipient, config = _statement_recipient(con, by, kind, party_id)
        purpose = f"{kind}_statement"
        phone = whatsapp_consents.require_current(con, kind, party_id, purpose, selected_phone)
        try:
            start = ledger.valid_date(date_from, "تاريخ البداية")
            end = ledger.valid_date(date_to, "تاريخ النهاية")
            if start > end:
                raise ledger.LedgerError("تاريخ البداية بعد تاريخ النهاية")
            if kind == "customer":
                if any(row[0] <= end for row in customer_statement.unassigned(con)):
                    raise ledger.LedgerError("توجد حركات في حساب العملاء غير مرتبطة بعميل؛ راجع الدفتر")
                data = customer_statement.statement(con, party_id, start, end)
            else:
                data = supplier_statement.statement(con, party_id, start, end)
        except (LookupError, ValueError) as error:
            raise WhatsAppError(str(error)) from error
        _table, label = _STATEMENT_PARTIES[kind]
        if data.closing == 0:
            status = "لا يوجد رصيد مستحق"
        elif (data.closing > 0) == (kind == "customer"):
            status = "مستحق للمحل"
        else:
            status = "مستحق للعميل" if kind == "customer" else "مستحق للمورد"
        rows = [("head", ("", "", "رصيد أول المدة", 0, 0, data.opening))]
        rows.extend(("line", (r.date, r.doc, r.text, r.debit, r.credit, r.balance)) for r in data.rows)
        rows.append(("grand", ("", "", "الإجمالي والرصيد الختامي",
                               data.debit_total, data.credit_total, data.closing)))
        table = reports.Table(purpose, f"كشف حساب {label} — {recipient.name}",
                              f"من {start} إلى {end} · {status}",
                              ("التاريخ", "المستند", "البيان", "مدين", "دائن", "الرصيد"),
                              (reports.DATE, reports.CODE, reports.TEXT, reports.MONEY, reports.MONEY, reports.MONEY),
                              tuple(rows), 2)
        identity = shop.load(con)
        values = {f"اسم_{label}": recipient.name, "بداية_الفترة": start, "نهاية_الفترة": end,
                  "الرصيد": fmt(abs(data.closing)), "حالة_الرصيد": status,
                  "اسم_المحل": identity.name, "رقم_التواصل": identity.whatsapp or identity.phone}
        message = configured_message(config, purpose, values)
        return StatementPreview(kind, party_id, phone, start, end, table, identity, message)
