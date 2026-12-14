"""Persist explicit, recipient-and-number-bound WhatsApp grants and withdrawals."""
from dataclasses import dataclass

from morv.core.whatsapp import WhatsAppError, normalize_phone
from morv.core.whatsapp_policy import confirmed_phone
from morv.infra.db.connection import read_snapshot, transaction
from morv.infra.users import audit, require

_PARTIES = {
    "customer": ("customers", "mobile2", "customers.manage",
                 ("sale", "customer_statement", "installment_reminder", "customer_receipt", "installment_receipt",
                  "sale_return", "sale_quote", "installment_contract", "installment_original_schedule",
                  "installment_bundle", "installment_schedule", "customer_deposit",
                  "customer_operations", "customer_installment_statement", "customer_deposit_statement",
                  "customer_opening_balance")),
    "supplier": ("suppliers", "phone2", "suppliers.manage", ("supplier_statement", "supplier_rfq", "purchase_return", "purchase_request",
                  "supplier_offer", "supplier_award", "supplier_payment", "supplier_operations", "purchase_invoice",
                  "supplier_direct", "supplier_opening_balance")),
}


@dataclass(frozen=True)
class RecipientOptions:
    kind: str
    party_id: int
    name: str
    phones: tuple[str, ...]
    purposes: tuple[str, ...]
    created_at: str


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


def _recipient(kind, party_id):
    if type(kind) is not str or kind not in _PARTIES or type(party_id) is not int or party_id <= 0:
        raise WhatsAppError("هوية مستلم واتساب غير صالحة")
    return _PARTIES[kind]


def _party(kind, party_id, purpose):
    party = _recipient(kind, party_id)
    if type(purpose) is not str or purpose not in party[3]:
        raise WhatsAppError("غرض التواصل لا يخص هذا المستلم")
    return party


def _options(con, kind, party_id):
    table, alternate, _, purposes = _recipient(kind, party_id)
    row = con.execute(f"SELECT name,mobile,{alternate},active,created_at FROM {table} WHERE id=?",
                      (party_id,)).fetchone()
    if row is None or row[3] != 1:
        raise WhatsAppError("المستلم غير موجود أو موقوف")
    phones = []
    for stored in (row[1], row[2]):
        try:
            phone = normalize_phone(stored or "")
        except WhatsAppError:
            continue
        if phone not in phones:
            phones.append(phone)
    return RecipientOptions(kind, party_id, row[0], tuple(phones), purposes, row[4])


def recipient_options(con, by, kind, party_id) -> RecipientOptions:
    with read_snapshot(con):
        require(con, by, _recipient(kind, party_id)[2], WhatsAppError)
        return _options(con, kind, party_id)


def _check_recipient(con, kind, party_id, expected):
    if expected is not None and _options(con, kind, party_id) != expected:
        raise WhatsAppError("تغيرت بيانات المستلم؛ أعد تحميلها وأكد الموافقة من جديد")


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


def status(con, by, kind, party_id, purpose, selected, *,
           expected_recipient: RecipientOptions | None = None) -> Consent | None:
    with read_snapshot(con):
        require(con, by, _party(kind, party_id, purpose)[2], WhatsAppError)
        _check_recipient(con, kind, party_id, expected_recipient)
        phone = _phone(con, kind, party_id, purpose, selected)
        return _latest(con, kind, party_id, purpose, phone)


def _insert_grant(con, by, kind, party_id, purpose, phone):
    identity = con.execute(
        f"INSERT INTO whatsapp_consents({kind}_id,phone,purpose,granted_by) VALUES(?,?,?,?) RETURNING id",
        (party_id, phone, purpose, by.id)).fetchone()[0]
    audit(con, by, "whatsapp.consent.grant", kind, party_id, f"{purpose} · consent {identity}")


def _withdraw_grant(con, by, kind, party_id, purpose, identity):
    con.execute("UPDATE whatsapp_consents SET revoked_by=?, revoked_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'), "
                "reason='withdrawn' WHERE id=?", (by.id, identity))
    audit(con, by, "whatsapp.consent.revoke", kind, party_id, f"{purpose} · consent {identity}")


def grant(con, by, kind, party_id, purpose, selected, *, confirmed: bool, expected: Consent | None,
          expected_recipient: RecipientOptions | None = None) -> Consent:
    with transaction(con):
        require(con, by, _party(kind, party_id, purpose)[2], WhatsAppError)
        _check_recipient(con, kind, party_id, expected_recipient)
        if confirmed is not True:
            raise WhatsAppError("يجب تأكيد موافقة المستلم على هذا الرقم والغرض")
        phone = _phone(con, kind, party_id, purpose, selected)
        previous = _latest(con, kind, party_id, purpose, phone)
        if previous != expected:
            raise WhatsAppError("تغيرت الموافقة؛ أعد تحميل الحالة وأكدها من جديد")
        if previous is not None and previous.active:
            return previous
        _insert_grant(con, by, kind, party_id, purpose, phone)
        return _latest(con, kind, party_id, purpose, phone)


def revoke(con, by, kind, party_id, purpose, selected, *, expected: Consent,
           expected_recipient: RecipientOptions | None = None) -> Consent:
    with transaction(con):
        require(con, by, _party(kind, party_id, purpose)[2], WhatsAppError)
        _check_recipient(con, kind, party_id, expected_recipient)
        phone = _phone(con, kind, party_id, purpose, selected)
        previous = _latest(con, kind, party_id, purpose, phone)
        if previous is None or previous != expected or not previous.active:
            raise WhatsAppError("لا توجد موافقة سارية مطابقة؛ أعد تحميل الحالة")
        _withdraw_grant(con, by, kind, party_id, purpose, previous.id)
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


def consented_phones(con, kind, party_id, purpose) -> tuple[str, ...]:
    """For an authorized document snapshot only; never grants document access."""
    if not con.in_transaction:
        raise WhatsAppError("تحقق من الموافقة داخل لقطة المستند")
    _party(kind, party_id, purpose)
    return tuple(phone for phone in _options(con, kind, party_id).phones
                 if (grant := _latest(con, kind, party_id, purpose, phone)) is not None and grant.active)


@dataclass(frozen=True)
class CardConsent:
    recipient: tuple
    grants: tuple
    targets: tuple
    last_id: int

    @property
    def checked(self) -> bool:
        return bool(self.targets) and set(self.targets) == {(phone, purpose) for _, phone, purpose in self.grants}

    @property
    def partial(self) -> bool:
        return bool(self.grants) and not self.checked


def _card_state(con, kind, party_id):
    table, alternate, _, purposes = _recipient(kind, party_id)
    legacy = "whatsapp_ok" if kind == "customer" else "0"
    row = con.execute(f"SELECT name,mobile,{alternate},active,created_at,{legacy} "
                      f"FROM {table} WHERE id=?", (party_id,)).fetchone()
    if row is None:
        raise WhatsAppError("المستلم غير موجود")
    phones = []
    if row[3] == 1:
        for stored in (row[1], row[2]):
            try:
                phone = normalize_phone(stored or "")
            except WhatsAppError:
                continue
            if phone not in phones:
                phones.append(phone)
    grants = tuple(con.execute(f"SELECT id,phone,purpose FROM whatsapp_consents WHERE {kind}_id=? "
                               "AND revoked_at IS NULL ORDER BY id", (party_id,)).fetchall())
    last_id = con.execute(f"SELECT coalesce(max(id),0) FROM whatsapp_consents WHERE {kind}_id=?",
                          (party_id,)).fetchone()[0]
    return CardConsent(tuple(row), grants, tuple((phone, purpose) for phone in phones for purpose in purposes), last_id)


def card_state(con, by, kind, party_id) -> CardConsent:
    with read_snapshot(con):
        require(con, by, _recipient(kind, party_id)[2], WhatsAppError)
        return _card_state(con, kind, party_id)


def check_card(con, by, kind, party_id, expected):
    """Check the original card snapshot before updating recipient fields in the same transaction."""
    if not con.in_transaction:
        raise WhatsAppError("احفظ الموافقة مع بيانات المستلم")
    require(con, by, _recipient(kind, party_id)[2], WhatsAppError)
    if expected is not None and _card_state(con, kind, party_id) != expected:
        raise WhatsAppError("تغيرت بيانات المستلم أو موافقته؛ أعد فتح البطاقة")


def apply_card(con, by, kind, party_id, allowed):
    """Apply only an explicit checkbox change within the party's existing write transaction."""
    if allowed is None:
        return
    if type(allowed) is not bool or not con.in_transaction:
        raise WhatsAppError("اختيار موافقة واتساب غير صالح")
    require(con, by, _recipient(kind, party_id)[2], WhatsAppError)
    state = _card_state(con, kind, party_id)
    if allowed and not state.targets:
        raise WhatsAppError("لا يوجد رقم واتساب صالح لمستلم نشط")
    if allowed:
        existing = {(phone, purpose) for _, phone, purpose in state.grants}
        for phone, purpose in state.targets:
            if (phone, purpose) in existing:
                continue
            _insert_grant(con, by, kind, party_id, purpose, phone)
    else:
        for identity, _, purpose in state.grants:
            _withdraw_grant(con, by, kind, party_id, purpose, identity)
