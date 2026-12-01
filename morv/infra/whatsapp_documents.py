"""Prepare read-only WhatsApp invoice previews from the actual posted sale and its recipient."""
from dataclasses import dataclass

from morv.core.money import fmt
from morv.core.whatsapp import WhatsAppError
from morv.core.whatsapp_policy import configured_message, require_enabled
from morv.infra import sale_view, shop, whatsapp, whatsapp_consents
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
