"""Read-only, number-bound installment document preparation for manual WhatsApp handoff."""
from contextlib import nullcontext
from dataclasses import dataclass

from morv.core.whatsapp import WhatsAppError
from morv.core.whatsapp_policy import INSTALLMENT_DOCUMENT_LABELS, configured_message, require_enabled
from morv.infra import installment_view, shop, whatsapp, whatsapp_consents
from morv.infra.db.connection import read_snapshot


@dataclass(frozen=True)
class Recipient:
    customer_id: int
    name: str
    phones: tuple[str, ...]


@dataclass(frozen=True)
class Preview:
    kind: str
    contract_id: int
    customer_id: int
    document: installment_view.ContractView | installment_view.CollectionView
    phone: str
    shop: shop.Shop
    message: str


def _context(con, by, kind, contract_id):
    if type(kind) is not str or kind not in INSTALLMENT_DOCUMENT_LABELS:
        raise WhatsAppError("نوع مستند التقسيط غير صالح")
    if type(contract_id) is not int or contract_id <= 0:
        raise WhatsAppError("هوية العقد غير صالحة")
    whatsapp.require_communication(con, by, "installments.manage")
    config = whatsapp.load(con)
    require_enabled(config, kind)
    row = con.execute(
        "SELECT k.customer_id FROM installment_contracts k JOIN customers c ON c.id=k.customer_id "
        "WHERE k.id=? AND c.active=1", (contract_id,)).fetchone()
    if row is None:
        raise WhatsAppError("العقد غير موجود أو العميل موقوف")
    load = installment_view.collection_view if kind == "installment_schedule" else installment_view.get_contract
    return config, row[0], load(con, contract_id)


def recipient(con, by, kind, contract_id):
    with read_snapshot(con):
        _, customer_id, document = _context(con, by, kind, contract_id)
        phones = whatsapp_consents.consented_phones(con, "customer", customer_id, kind)
        if not phones:
            raise WhatsAppError("لا توجد موافقة واتساب سارية لهذا المستند")
        return Recipient(customer_id, document.customer_name, phones)


def prepare(con, by, kind, contract_id, customer_id, selected_phone):
    with nullcontext() if con.in_transaction else read_snapshot(con):
        config, owner, document = _context(con, by, kind, contract_id)
        if type(customer_id) is not int or customer_id != owner:
            raise WhatsAppError("العقد لا يخص العميل المحدد")
        phone = whatsapp_consents.require_current(con, "customer", owner, kind, selected_phone)
        identity = shop.load(con)
        # Keep identity/guarantor details in the reviewed PDF, never in the chat URL or audit record.
        values = {"اسم_العميل": document.customer_name, "رقم_العقد": document.number,
                  "اسم_المحل": identity.name, "رقم_التواصل": identity.whatsapp or identity.phone}
        return Preview(kind, contract_id, owner, document, phone, identity,
                       configured_message(config, kind, values))
