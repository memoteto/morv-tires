"""Prepare current purchase request messages with independent supplier consent."""
from contextlib import nullcontext
from dataclasses import dataclass

from morv.core.whatsapp import WhatsAppError
from morv.core.whatsapp_policy import configured_message, require_enabled
from morv.infra import purchase_requests, shop, whatsapp, whatsapp_consents
from morv.infra.db.connection import read_snapshot


@dataclass(frozen=True)
class Recipient:
    supplier_id: int
    name: str
    phones: tuple[str, ...]


@dataclass(frozen=True)
class Preview:
    request: purchase_requests.Request
    supplier_id: int
    shop: shop.Shop
    phone: str
    message: str


def _request(con, by, request_id, revision_id):
    whatsapp.require_communication(con, by, purchase_requests.VIEW)
    try:
        request = purchase_requests.get(con, by, request_id)
    except purchase_requests.RequestError as error:
        raise WhatsAppError(str(error)) from error
    if request.revision_id != revision_id:
        raise WhatsAppError("تغير إصدار الطلب؛ أعد فتحه")
    return request


def recipients(con, by, request_id, revision_id):
    with nullcontext() if con.in_transaction else read_snapshot(con):
        require_enabled(whatsapp.load(con), "purchase_request")
        request = _request(con, by, request_id, revision_id)
        result = []
        for identity, name in purchase_requests.recipients(con, request):
            phones = whatsapp_consents.consented_phones(con, "supplier", identity, "purchase_request")
            if phones:
                result.append(Recipient(identity, name, phones))
        if not result:
            raise WhatsAppError("لا يوجد مورد مسجل لديه موافقة واتساب سارية لطلبات الشراء")
        return tuple(result)


def prepare(con, by, request_id, revision_id, supplier_id, selected_phone):
    with nullcontext() if con.in_transaction else read_snapshot(con):
        config = whatsapp.load(con)
        require_enabled(config, "purchase_request")
        request = _request(con, by, request_id, revision_id)
        try:
            name = purchase_requests.recipient_name(con, request, supplier_id)
        except purchase_requests.RequestError as error:
            raise WhatsAppError(str(error)) from error
        phone = whatsapp_consents.require_current(con, "supplier", supplier_id, "purchase_request", selected_phone)
        identity = shop.load(con)
        if not identity.name.strip():
            raise WhatsAppError("أكمل اسم المحل قبل إرسال المستند")
        lines = [f"{i}. {line.name} — الكمية: {line.qty}" for i, line in enumerate(request.lines, 1)]
        if request.notes:
            lines.append("ملاحظات: " + request.notes)
        values = {"اسم_المورد": name, "رقم_الطلب": request.number, "تاريخ_الطلب": request.day,
                  "الأصناف": "\n".join(lines), "اسم_المحل": identity.name,
                  "رقم_التواصل": identity.whatsapp or identity.phone}
        return Preview(request, supplier_id, identity, phone, configured_message(config, "purchase_request", values))
