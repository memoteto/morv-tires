"""Authorized supplier documents, using the same external projection as email."""
from contextlib import nullcontext
from dataclasses import dataclass

from morv.core.email_policy import EmailError
from morv.core.whatsapp import WhatsAppError
from morv.core.whatsapp_policy import configured_message, require_enabled
from morv.infra import email_documents, shop, whatsapp, whatsapp_consents
from morv.infra.db.connection import read_snapshot
from morv.infra.reports import Table

_KINDS = {"purchase_invoice": ("purchases.post", email_documents._purchase),
          "supplier_payment": ("treasury.manage", email_documents._payment)}


@dataclass(frozen=True)
class Recipient:
    party_id: int
    name: str
    phones: tuple[str, ...]


@dataclass(frozen=True)
class Preview:
    kind: str
    document_id: int
    party_id: int
    number: str
    document: Table
    phone: str
    shop: shop.Shop
    message: str


def _context(con, by, kind, document_id):
    if type(kind) is not str or kind not in _KINDS or type(document_id) is not int or document_id <= 0:
        raise WhatsAppError("هوية المستند غير صالحة")
    permission, load = _KINDS[kind]
    whatsapp.require_communication(con, by, permission)
    config = whatsapp.load(con)
    require_enabled(config, kind)
    try:
        party_id, number, document = load(con, document_id)
    except (EmailError, LookupError, ValueError) as error:
        raise WhatsAppError(str(error)) from error
    row = con.execute("SELECT name FROM suppliers WHERE id=? AND active=1", (party_id,)).fetchone()
    if row is None:
        raise WhatsAppError("المورد غير موجود أو موقوف")
    return config, party_id, row[0], number, document


def recipient(con, by, kind, document_id):
    with read_snapshot(con):
        _, party_id, name, _, _ = _context(con, by, kind, document_id)
        phones = whatsapp_consents.consented_phones(con, "supplier", party_id, kind)
        if not phones:
            raise WhatsAppError("لا توجد موافقة واتساب سارية لهذا المستند")
        return Recipient(party_id, name, phones)


def prepare(con, by, kind, document_id, party_id, selected):
    with nullcontext() if con.in_transaction else read_snapshot(con):
        config, owner, name, number, document = _context(con, by, kind, document_id)
        if type(party_id) is not int or owner != party_id:
            raise WhatsAppError("المستند لا يخص المورد المحدد")
        phone = whatsapp_consents.require_current(con, "supplier", owner, kind, selected)
        identity = shop.load(con)
        values = {"اسم_المورد": name, "رقم_المستند": number,
                  "اسم_المحل": identity.name, "رقم_التواصل": identity.whatsapp or identity.phone}
        return Preview(kind, document_id, owner, number, document, phone, identity,
                       configured_message(config, kind, values))
