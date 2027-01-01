"""Authorize and refresh shared financial documents for manual WhatsApp handoff."""
from contextlib import nullcontext
from dataclasses import dataclass

from morv.core.whatsapp import WhatsAppError
from morv.core.whatsapp_policy import configured_message, require_enabled
from morv.infra import internal_documents, internal_recipients, shared_documents, shop, whatsapp, whatsapp_consents
from morv.infra.db.connection import read_snapshot


@dataclass(frozen=True)
class Recipient:
    party_id: int
    name: str
    phones: tuple[str, ...]


@dataclass(frozen=True)
class Preview:
    kind: str
    identity: int
    party_id: int
    number: str
    document: object
    phone: str
    shop: shop.Shop
    message: str
    account_scope: shared_documents.AccountScope | None = None
    report_scope: internal_documents.ReportScope | None = None
    recipient_version: str = ""


def _authorized(con, by, kind, identity, *, account_scope=None, check_only=False):
    if type(kind) is not str or kind not in shared_documents.KINDS:
        raise WhatsAppError("نوع المستند غير مدعوم")
    party_kind, permission, _ = shared_documents.KINDS[kind]
    whatsapp.require_communication(con, by, permission)
    config = whatsapp.load(con)
    require_enabled(config, kind)
    try:
        if check_only and kind in shared_documents.ACCOUNT_MODES:
            party_id, number = shared_documents.account_context(con, by, kind, identity, account_scope)
            document = None
        else:
            party_id, number, document = shared_documents.resolve(con, kind, identity, by=by,
                                                                  account_scope=account_scope)
    except (ValueError, LookupError) as error:
        raise WhatsAppError(str(error)) from error
    table = "customers" if party_kind == "customer" else "suppliers"
    row = con.execute(f"SELECT name FROM {table} WHERE id=? AND active=1", (party_id,)).fetchone()
    if row is None:
        raise WhatsAppError("المستلم غير موجود أو موقوف")
    return config, party_kind, party_id, row[0], number, document


def _internal(con, by, kind, identity, report_scope):
    try:
        approved, phone = internal_recipients.current(con, by, "whatsapp")
        config = whatsapp.load(con)
        require_enabled(config, "internal_document")
        number, document = internal_documents.resolve(con, by, kind, identity, report_scope)
        return approved, phone, config, number, document
    except (ValueError, LookupError) as error:
        raise WhatsAppError(str(error)) from error


def recipient(con, by, kind, identity, *, account_scope=None, report_scope=None):
    with nullcontext() if con.in_transaction else read_snapshot(con):
        if kind in internal_documents.KINDS:
            if account_scope is not None:
                raise WhatsAppError("نطاق الحساب لا يخص المستند الداخلي")
            approved, phone, _, _, _ = _internal(con, by, kind, identity, report_scope)
            return Recipient(1, approved.name, (phone,))
        if report_scope is not None:
            raise WhatsAppError("نطاق التقرير لا يخص المستند")
        _, party_kind, party_id, name, _, _ = _authorized(con, by, kind, identity,
                                                          account_scope=account_scope, check_only=True)
        phones = whatsapp_consents.consented_phones(con, party_kind, party_id, kind)
        if not phones:
            raise WhatsAppError("لا توجد موافقة واتساب سارية لهذا المستند")
        return Recipient(party_id, name, phones)


def prepare(con, by, kind, identity, party_id, selected, *, account_scope=None, report_scope=None):
    with nullcontext() if con.in_transaction else read_snapshot(con):
        if kind in internal_documents.KINDS:
            if account_scope is not None or type(party_id) is not int or party_id != 1:
                raise WhatsAppError("مرجع المستلم الداخلي غير صالح")
            approved, phone, config, number, document = _internal(con, by, kind, identity, report_scope)
            if selected != phone:
                raise WhatsAppError("تغير رقم المستلم الداخلي؛ أعد فتح المعاينة")
            branding = shop.load(con)
            if not branding.name.strip():
                raise WhatsAppError("أكمل اسم المحل قبل إرسال المستند")
            values = {"اسم_المستلم": approved.name, "رقم_المستند": number,
                      "اسم_المحل": branding.name, "رقم_التواصل": branding.whatsapp or branding.phone}
            return Preview(kind, identity, 1, number, document, phone, branding,
                           configured_message(config, "internal_document", values),
                           report_scope=report_scope, recipient_version=approved.version)
        if report_scope is not None:
            raise WhatsAppError("نطاق التقرير لا يخص المستند")
        config, party_kind, owner, name, number, document = _authorized(
            con, by, kind, identity, account_scope=account_scope)
        if type(party_id) is not int or party_id != owner:
            raise WhatsAppError("المستند لا يخص المستلم المحدد")
        phone = whatsapp_consents.require_current(con, party_kind, owner, kind, selected)
        branding = shop.load(con)
        if not branding.name.strip():
            raise WhatsAppError("أكمل اسم المحل قبل إرسال المستند")
        values = {"اسم_العميل" if party_kind == "customer" else "اسم_المورد": name,
                  "رقم_المستند": number, "اسم_المحل": branding.name,
                  "رقم_التواصل": branding.whatsapp or branding.phone}
        return Preview(kind, identity, owner, number, document, phone, branding,
                       configured_message(config, kind, values), account_scope)

def supplier_payments_available(con, by, supplier_id):
    with read_snapshot(con):
        whatsapp.require_communication(con, by, "treasury.manage")
        require_enabled(whatsapp.load(con), "supplier_payment")
        if not whatsapp_consents.consented_phones(con, "supplier", supplier_id, "supplier_payment"):
            return False
        return bool(con.execute(
            "SELECT 1 FROM treasury_movements m WHERE m.supplier_id=? AND m.kind='supplier_payment' "
            "AND NOT EXISTS(SELECT 1 FROM treasury_movements r WHERE r.reverses_id=m.id) LIMIT 1",
            (supplier_id,)).fetchone())
