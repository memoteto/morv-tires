"""Persist explicit, recipient-and-number-bound WhatsApp grants and withdrawals."""
from dataclasses import dataclass

from morv.core.whatsapp import WhatsAppError
from morv.core.whatsapp_policy import confirmed_phone
from morv.infra.db.connection import read_snapshot, transaction
from morv.infra.users import audit, require

_PARTIES = {
    "customer": ("customers", "mobile2", "customers.manage",
                 ("sale", "customer_statement", "installment_reminder")),
    "supplier": ("suppliers", "phone2", "suppliers.manage", ("supplier_statement",)),
}


@dataclass(frozen=True)
class Consent:
    id: int
    granted_by: int
    granted_at: str
    revoked_by: int | None
    revoked_at: str | None
    reason: str | None

    @property
    def active(self) -> bool:
        return self.revoked_at is None


def _party(kind, party_id, purpose):
    if type(kind) is not str or kind not in _PARTIES or type(party_id) is not int or party_id <= 0:
        raise WhatsAppError("هوية مستلم واتساب غير صالحة")
    party = _PARTIES[kind]
    if type(purpose) is not str or purpose not in party[3]:
        raise WhatsAppError("غرض التواصل لا يخص هذا المستلم")
    return party


def _phone(con, kind, party_id, purpose, selected):
    table, alternate, _, _ = _party(kind, party_id, purpose)
    if not isinstance(selected, str):
        raise WhatsAppError("رقم واتساب غير صالح")
    row = con.execute(f"SELECT active,mobile,{alternate} FROM {table} WHERE id=?", (party_id,)).fetchone()
    if row is None or row[0] != 1:
        raise WhatsAppError("المستلم غير موجود أو موقوف")
    return confirmed_phone(row[1], row[2] or "", selected)


def _latest(con, kind, party_id, purpose, phone):
    row = con.execute(
        f"SELECT id,granted_by,granted_at,revoked_by,revoked_at,reason FROM whatsapp_consents "
        f"WHERE {kind}_id=? AND phone=? AND purpose=? ORDER BY id DESC LIMIT 1",
        (party_id, phone, purpose)).fetchone()
    return Consent(*row) if row else None


def status(con, by, kind, party_id, purpose, selected) -> Consent | None:
    with read_snapshot(con):
        require(con, by, _party(kind, party_id, purpose)[2], WhatsAppError)
        phone = _phone(con, kind, party_id, purpose, selected)
        return _latest(con, kind, party_id, purpose, phone)


def grant(con, by, kind, party_id, purpose, selected, *, confirmed: bool, expected: Consent | None) -> Consent:
    with transaction(con):
        require(con, by, _party(kind, party_id, purpose)[2], WhatsAppError)
        if confirmed is not True:
            raise WhatsAppError("يجب تأكيد موافقة المستلم على هذا الرقم والغرض")
        phone = _phone(con, kind, party_id, purpose, selected)
        previous = _latest(con, kind, party_id, purpose, phone)
        if previous != expected:
            raise WhatsAppError("تغيرت الموافقة؛ أعد تحميل الحالة وأكدها من جديد")
        if previous is not None and previous.active:
            return previous
        result = con.execute(
            f"INSERT INTO whatsapp_consents({kind}_id,phone,purpose,granted_by) VALUES(?,?,?,?) RETURNING id",
            (party_id, phone, purpose, by.id)).fetchone()[0]
        audit(con, by, "whatsapp.consent.grant", kind, party_id, f"{purpose} · consent {result}")
        return _latest(con, kind, party_id, purpose, phone)


def revoke(con, by, kind, party_id, purpose, selected, *, expected: Consent) -> Consent:
    with transaction(con):
        require(con, by, _party(kind, party_id, purpose)[2], WhatsAppError)
        phone = _phone(con, kind, party_id, purpose, selected)
        previous = _latest(con, kind, party_id, purpose, phone)
        if previous is None or previous != expected or not previous.active:
            raise WhatsAppError("لا توجد موافقة سارية مطابقة؛ أعد تحميل الحالة")
        con.execute("UPDATE whatsapp_consents SET revoked_by=?, revoked_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'), "
                    "reason='withdrawn' WHERE id=?", (by.id, previous.id))
        audit(con, by, "whatsapp.consent.revoke", kind, party_id, f"{purpose} · consent {previous.id}")
        return _latest(con, kind, party_id, purpose, phone)


def require_current(con, kind, party_id, purpose, selected) -> str:
    """Call inside the authorized document's read snapshot; consent is not document authorization."""
    if not con.in_transaction:
        raise WhatsAppError("تحقق من الموافقة داخل لقطة المستند")
    phone = _phone(con, kind, party_id, purpose, selected)
    current = _latest(con, kind, party_id, purpose, phone)
    if current is None or not current.active:
        raise WhatsAppError("لا توجد موافقة واتساب سارية لهذا الرقم والغرض")
    return phone
