"""Prepare read-only WhatsApp invoice previews from the actual posted sale and its recipient."""
from dataclasses import dataclass
from datetime import date

from morv.core.money import fmt
from morv.core.whatsapp import WhatsAppError
from morv.core.whatsapp_policy import configured_message, require_enabled
from morv.infra import rfq, sale_view, shop, whatsapp, whatsapp_consents
from morv.infra.db.connection import read_snapshot
from morv.infra.users import require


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
        require(con, by, "sales.post", WhatsAppError)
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
    """Prepare only with current consent; viewing and consent still do not authorize sending."""
    with read_snapshot(con):
        require(con, by, "sales.post", WhatsAppError)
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
    require(con, by, "purchases.rfq.view", WhatsAppError)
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
