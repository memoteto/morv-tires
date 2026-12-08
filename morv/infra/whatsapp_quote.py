"""Prepare current quotation messages using explicit recipient-bound consent."""
from contextlib import nullcontext
from dataclasses import dataclass

from morv.core.money import fmt
from morv.core.whatsapp import WhatsAppError
from morv.core.whatsapp_policy import configured_message, require_enabled
from morv.infra import sale_quotes, shop, whatsapp, whatsapp_consents
from morv.infra.db.connection import read_snapshot
from morv.infra.whatsapp_documents import SaleRecipient


@dataclass(frozen=True)
class QuotePreview:
    customer_id: int
    phone: str
    quote: dict
    shop: shop.Shop
    message: str


def _context(con, by, quote_id, revision_id):
    whatsapp.require_communication(con, by, "sales.quote.view")
    config = whatsapp.load(con)
    require_enabled(config, "sale_quote")
    try:
        quote = sale_quotes.get_quote(con, by, quote_id)
    except sale_quotes.QuoteError as error:
        raise WhatsAppError(str(error)) from error
    if quote["revision_id"] != revision_id:
        raise WhatsAppError("تغير إصدار العرض؛ أعد فتحه")
    if quote["location"] != "active" or quote["expired"] or quote["state"] not in ("draft", "sent", "accepted"):
        raise WhatsAppError("العرض غير صالح للمشاركة؛ راجع حالته")
    cid = quote["customer_id"]
    row = con.execute("SELECT name FROM customers WHERE id=? AND active=1", (cid,)).fetchone()
    if row is None:
        raise WhatsAppError("اختر عميلًا مسجلًا ونشطًا لهذا العرض")
    phones = whatsapp_consents.consented_phones(con, "customer", cid, "sale_quote")
    if not phones:
        raise WhatsAppError("لا توجد موافقة واتساب سارية لعروض الأسعار لهذا العميل")
    return quote, config, SaleRecipient(cid, row[0], phones)


def recipient(con, by, quote_id, revision_id):
    with read_snapshot(con):
        return _context(con, by, quote_id, revision_id)[2]


def prepare(con, by, quote_id, revision_id, selected_phone):
    with nullcontext() if con.in_transaction else read_snapshot(con):
        quote, config, target = _context(con, by, quote_id, revision_id)
        phone = whatsapp_consents.require_current(con, "customer", target.customer_id, "sale_quote", selected_phone)
        identity = shop.load(con)
        values = {"اسم_العميل": quote["customer"]["name"], "رقم_العرض": quote["number"],
                  "التاريخ": quote["issued"], "صالح_حتى": quote["expires"],
                  "الإجمالي": fmt(quote["totals"]["total"]), "اسم_المحل": identity.name,
                  "رقم_التواصل": identity.whatsapp or identity.phone}
        return QuotePreview(target.customer_id, phone, quote, identity, configured_message(config, "sale_quote", values))
