"""Suppliers (database layer): unique mobile, deactivate instead of delete."""
import sqlite3
from dataclasses import dataclass, field

from morv.core import validate
from morv.core.text import norm_ar
from morv.core.email_policy import EmailError
from morv.infra import email_contacts, whatsapp_consents
from morv.infra.db.connection import transaction
from morv.infra.users import audit, require


SUPPLIES = {"tires": "إطارات", "batteries": "بطاريات", "both": "إطارات وبطاريات", "other": "أخرى"}
PAY_METHODS = {"cash": "نقدي", "transfer": "تحويل بنكي", "wallet": "InstaPay / محفظة"}
VAT_STATUSES = {"unknown": "غير محدد", "unregistered": "غير مسجل", "registered": "مسجل"}


class SupplierError(ValueError):
    """Supplier data refused, with a message fit to show."""


@dataclass
class Supplier:
    id: int | None
    name: str
    mobile: str
    phone2: str = ""
    contact_person: str = ""
    address: str = ""
    tax_id: str = ""
    notes: str = ""
    active: bool = True
    payment_days: int = 0
    credit_limit: int = 0
    supplies: str = "both"
    pay_method: str = "cash"
    commercial_reg: str = ""
    bank_info: str = ""
    vat_status: str = "unknown"
    vat_prices_inclusive: bool = False
    email: str | None = None
    email_ok: bool | None = None
    vat_deductible: bool | None = field(default=None, kw_only=True)

    @property
    def vat_mode(self) -> str:
        if self.vat_status == "registered":
            return "inclusive" if self.vat_prices_inclusive else "exclusive"
        return "none" if self.vat_status == "unregistered" else "unknown"


def _clean(s: Supplier) -> Supplier:
    s.name = (s.name or "").strip()
    if not s.name:
        raise SupplierError("اسم المورد مطلوب")
    try:
        s.mobile = validate.mobile(s.mobile)
        s.phone2 = validate.mobile(s.phone2, required=False)
    except validate.ValidationError as e:
        raise SupplierError(str(e)) from e
    if s.supplies not in SUPPLIES or s.pay_method not in PAY_METHODS:
        raise SupplierError("قيمة غير معروفة في «يورّد لنا» أو طريقة السداد")
    if s.vat_status not in VAT_STATUSES or type(s.vat_prices_inclusive) is not bool:
        raise SupplierError("حالة التسجيل أو طريقة أسعار الضريبة غير صحيحة")
    if s.vat_deductible is not None and (type(s.vat_deductible) is not bool or s.vat_status != "registered"):
        raise SupplierError("حدد قابلية خصم افتراضية لمورد مسجل ضريبيًا فقط")
    if s.payment_days < 0 or s.credit_limit < 0:
        raise SupplierError("مدة السداد وحد الائتمان لا يكونان سالبين")
    return s


def _duplicate(con, mobile: str, excluding: int | None) -> str | None:
    r = con.execute("SELECT name FROM suppliers WHERE mobile=? AND id IS NOT ?", (mobile, excluding)).fetchone()
    return r[0] if r else None


def create(con, by, s: Supplier, *, whatsapp_consent=None) -> Supplier:
    require(con, by, "suppliers.manage", SupplierError)
    _clean(s)
    dup = _duplicate(con, s.mobile, None)
    if dup:
        raise SupplierError(f"يوجد مورد مسجّل بنفس الرقم: {dup}")
    with transaction(con):
        cur = con.execute(
            "INSERT INTO suppliers (name, name_norm, mobile, phone2, contact_person, address, tax_id, notes, payment_days, "
            "credit_limit, supplies, pay_method, commercial_reg, bank_info, vat_status, vat_prices_inclusive, vat_deductible) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (s.name, norm_ar(s.name), s.mobile, s.phone2 or None, s.contact_person.strip() or None,
             s.address.strip() or None, s.tax_id.strip() or None, s.notes.strip() or None, s.payment_days,
             s.credit_limit, s.supplies, s.pay_method, s.commercial_reg.strip() or None, s.bank_info.strip() or None,
             s.vat_status, int(s.vat_prices_inclusive), s.vat_deductible))
        s.id = cur.lastrowid
        try:
            email_contacts.apply(con, by, "supplier", s.id, s.email, s.email_ok, creating=True)
        except EmailError as e:
            raise SupplierError(str(e)) from e
        audit(con, by, "supplier.create", "supplier", s.id, f"{s.name} · {s.mobile}")
        whatsapp_consents.apply_card(con, by, "supplier", s.id, whatsapp_consent)
    return get(con, s.id)


def update(con, by, s: Supplier, *, whatsapp_consent=None, expected_consent=None, expected_email=None,
           email_confirmed=False) -> Supplier:
    require(con, by, "suppliers.manage", SupplierError)
    _clean(s)
    old = get(con, s.id)
    dup = _duplicate(con, s.mobile, s.id)
    if dup:
        raise SupplierError(f"يوجد مورد مسجّل بنفس الرقم: {dup}")
    with transaction(con):
        if whatsapp_consent is not None and expected_consent is None:
            raise SupplierError("أعد فتح البطاقة قبل تغيير موافقة واتساب")
        if expected_consent is not None:
            whatsapp_consents.check_card(con, by, "supplier", s.id, expected_consent)
        con.execute(
            "UPDATE suppliers SET name=?, name_norm=?, mobile=?, phone2=?, contact_person=?, address=?, tax_id=?, notes=?, "
            "payment_days=?, credit_limit=?, supplies=?, pay_method=?, commercial_reg=?, bank_info=?, "
            "vat_status=?, vat_prices_inclusive=?, vat_deductible=?, "
            "updated_at=strftime('%Y-%m-%d %H:%M:%S','now','localtime') WHERE id=?",
            (s.name, norm_ar(s.name), s.mobile, s.phone2 or None, s.contact_person.strip() or None,
             s.address.strip() or None, s.tax_id.strip() or None, s.notes.strip() or None, s.payment_days,
             s.credit_limit, s.supplies, s.pay_method, s.commercial_reg.strip() or None, s.bank_info.strip() or None,
             s.vat_status, int(s.vat_prices_inclusive), s.vat_deductible, s.id))
        try:
            email_contacts.apply(con, by, "supplier", s.id, s.email, s.email_ok,
                                 expected=expected_email, confirmed=email_confirmed)
        except EmailError as e:
            raise SupplierError(str(e)) from e
        detail = s.name
        if old.payment_days != s.payment_days:
            detail += f" · مدة السداد {old.payment_days} → {s.payment_days}"
        if old.bank_info != s.bank_info.strip():
            detail += " · تغيير بيانات التحويل"
        # The credit limit stays the last part: the audit screen formats it as money from there
        if old.credit_limit != s.credit_limit:
            detail += f" · حد الائتمان {old.credit_limit} → {s.credit_limit}"
        audit(con, by, "supplier.update", "supplier", s.id, detail)
        whatsapp_consents.apply_card(con, by, "supplier", s.id, whatsapp_consent)
    return get(con, s.id)


def set_active(con, by, supplier_id: int, active: bool) -> None:
    require(con, by, "suppliers.manage", SupplierError)
    with transaction(con):
        con.execute("UPDATE suppliers SET active=? WHERE id=?", (int(active), supplier_id))
        audit(con, by, "supplier.activate" if active else "supplier.deactivate", "supplier", supplier_id)


def has_documents(con, supplier_id: int) -> bool:
    if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='purchase_request_revisions'").fetchone():
        if con.execute("SELECT 1 FROM purchase_request_revisions WHERE supplier_id=? LIMIT 1", (supplier_id,)).fetchone():
            return True
    return con.execute(
        "SELECT EXISTS(SELECT 1 FROM purchase_invoices WHERE supplier_id=?) "
        "OR EXISTS(SELECT 1 FROM supplier_payment_events WHERE supplier_id=?) "
        "OR EXISTS(SELECT 1 FROM rfq_invites WHERE supplier_id=?)", (supplier_id,) * 3).fetchone()[0] == 1


def delete(con, by, supplier_id: int) -> None:
    require(con, by, "suppliers.manage", SupplierError)
    if has_documents(con, supplier_id):
        raise SupplierError("للمورد مستندات مسجّلة؛ أوقفه بدل حذفه")
    s = get(con, supplier_id)
    with transaction(con):
        con.execute("DELETE FROM suppliers WHERE id=?", (supplier_id,))
        audit(con, by, "supplier.delete", "supplier", supplier_id, f"{s.name} · {s.mobile}")


def get(con, supplier_id: int) -> Supplier:
    con.row_factory = sqlite3.Row
    r = con.execute("SELECT * FROM suppliers WHERE id=?", (supplier_id,)).fetchone()
    con.row_factory = None
    if not r:
        raise SupplierError("المورد غير موجود")
    return Supplier(r["id"], r["name"], r["mobile"], r["phone2"] or "", r["contact_person"] or "",
                    r["address"] or "", r["tax_id"] or "", r["notes"] or "", bool(r["active"]),
                    r["payment_days"], r["credit_limit"], r["supplies"], r["pay_method"],
                    r["commercial_reg"] or "", r["bank_info"] or "", r["vat_status"], bool(r["vat_prices_inclusive"]),
                    *email_contacts.row_values(r),
                    vat_deductible=None if r["vat_deductible"] is None else bool(r["vat_deductible"]))


def search(con, query: str = "", include_inactive: bool = False, limit: int = 300, offset: int = 0,
           *, only_inactive: bool = False) -> list[tuple]:
    q = (query or "").strip()
    where, params = [], []
    if only_inactive:
        where.append("active=0")
    elif not include_inactive:
        where.append("active=1")
    if q:
        digits = "".join(ch for ch in validate.to_latin(q) if ch.isdigit())
        where.append("(name_norm LIKE ? OR (? <> '' AND mobile LIKE ?))")
        params += [f"%{norm_ar(q)}%", digits, f"%{digits}%"]
    sql = ("SELECT id, name, mobile, contact_person, active, payment_days, supplies, address FROM suppliers" +
           (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY name_norm LIMIT ? OFFSET ?")
    return con.execute(sql, (*params, limit, offset)).fetchall()


def count(con) -> int:
    return con.execute("SELECT count(*) FROM suppliers WHERE active=1").fetchone()[0]
