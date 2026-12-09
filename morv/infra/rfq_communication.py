"""Prepare supplier-only RFQ documents with current WhatsApp permission and purpose consent."""
from contextlib import nullcontext
from dataclasses import dataclass

from morv.core.whatsapp import WhatsAppError
from morv.core.whatsapp_policy import configured_message, require_enabled
from morv.infra import rfq_documents, shop, whatsapp, whatsapp_consents
from morv.infra.db.connection import read_snapshot
from morv.infra.reports import Table


@dataclass(frozen=True)
class Recipient:
    supplier_id: int
    name: str
    phones: tuple[str, ...]


@dataclass(frozen=True)
class Preview:
    kind: str
    identity: int
    revision: int
    supplier_id: int
    number: str
    phone: str
    message: str
    table: Table
    shop: shop.Shop


def _resolve(con, by, kind, identity, revision):
    whatsapp.require_communication(con, by, "purchases.rfq.view")
    if kind not in ("supplier_offer", "supplier_award") or any(
            type(value) is not int or value <= 0 for value in (identity, revision)):
        raise WhatsAppError("هوية مستند المورد غير صالحة")
    config = whatsapp.load(con)
    require_enabled(config, kind)
    try:
        builder = rfq_documents.external_offer if kind == "supplier_offer" else rfq_documents.external_award
        supplier, number, table = builder(con, by, identity, revision)
    except ValueError as error:
        raise WhatsAppError(str(error)) from error
    row = con.execute("SELECT name FROM suppliers WHERE id=? AND active=1", (supplier,)).fetchone()
    if row is None:
        raise WhatsAppError("المورد غير موجود أو موقوف")
    return config, supplier, row[0], number, table


def recipient(con, by, kind, identity, revision):
    with nullcontext() if con.in_transaction else read_snapshot(con):
        _, supplier, name, _, _ = _resolve(con, by, kind, identity, revision)
        phones = whatsapp_consents.consented_phones(con, "supplier", supplier, kind)
        if not phones:
            raise WhatsAppError("لا توجد موافقة واتساب سارية لهذا المستند")
        return Recipient(supplier, name, phones)


def prepare(con, by, kind, identity, revision, supplier_id, selected_phone):
    with nullcontext() if con.in_transaction else read_snapshot(con):
        config, supplier, name, number, table = _resolve(con, by, kind, identity, revision)
        if type(supplier_id) is not int or supplier != supplier_id:
            raise WhatsAppError("المستند لا يخص المورد المحدد")
        phone = whatsapp_consents.require_current(con, "supplier", supplier, kind, selected_phone)
        branding = shop.load(con)
        if not branding.name.strip():
            raise WhatsAppError("أكمل اسم المحل قبل إرسال المستند")
        values = {"اسم_المورد": name, "رقم_المستند": number, "اسم_المحل": branding.name,
                  "رقم_التواصل": branding.whatsapp or branding.phone}
        return Preview(kind, identity, revision, supplier, number, phone,
                       configured_message(config, kind, values), table, branding)
