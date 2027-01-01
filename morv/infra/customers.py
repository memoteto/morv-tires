"""Customers and their vehicles (database layer)."""
import sqlite3
from dataclasses import dataclass, field

from morv.core import validate
from morv.core.text import norm_ar
from morv.core.email_policy import EmailError
from morv.infra import email_contacts, whatsapp_consents
from morv.infra.db.connection import transaction
from morv.infra.users import audit, is_active_manager, require

TYPES = {"individual": "فرد", "workshop": "ورشة / مركز صيانة", "company": "شركة / أسطول", "trader": "تاجر"}
LEVELS = {"retail": "قطاعي", "wholesale": "جملة", "super": "جملة الجملة"}
_CREDIT_TERMS = ("credit_limit", "credit_days", "price_level")
MAX_CREDIT_DAYS = 365


class CustomerError(ValueError):
    """Customer data refused, with a message fit to show."""


@dataclass
class Vehicle:
    make: str = ""
    model: str = ""
    year: int | None = None
    plate: str = ""
    tire_front: str = ""
    tire_rear: str = ""
    battery: str = ""
    odometer: int | None = None
    id: int | None = None

    @property
    def title(self) -> str:
        return " ".join(str(p) for p in (self.make, self.model, self.year) if p)


@dataclass
class Customer:
    id: int | None
    name: str
    mobile: str
    mobile2: str = ""
    national_id: str = ""
    customer_type: str = "individual"
    price_level: str = "retail"
    credit_limit: int = 0
    credit_days: int = 0
    address: str = ""
    work_place: str = ""
    tax_id: str = ""
    notes: str = ""
    whatsapp_ok: bool = False
    active: bool = True
    vehicles: list = field(default_factory=list)
    email: str | None = None
    email_ok: bool | None = None


def _rows(con, sql, params=()):
    con.row_factory = sqlite3.Row
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.row_factory = None


def _from_row(r) -> Customer:
    return Customer(r["id"], r["name"], r["mobile"], r["mobile2"] or "", r["national_id"] or "",
                    r["customer_type"], r["price_level"], r["credit_limit"], r["credit_days"],
                    r["address"] or "", r["work_place"] or "", r["tax_id"] or "", r["notes"] or "",
                    bool(r["whatsapp_ok"]), bool(r["active"]),
                    email=email_contacts.row_values(r)[0], email_ok=email_contacts.row_values(r)[1])


VEHICLE_YEARS = (1950, 2100)      # the same limits as the CHECK on customer_vehicles.year


def check_vehicle_year(year: int | None) -> None:
    if year is not None and not VEHICLE_YEARS[0] <= year <= VEHICLE_YEARS[1]:
        raise CustomerError(f"سنة المركبة بين {VEHICLE_YEARS[0]} و{VEHICLE_YEARS[1]}")


def _clean(c: Customer) -> Customer:
    c.name = (c.name or "").strip()
    if not c.name:
        raise CustomerError("اسم العميل مطلوب")
    try:
        c.mobile = validate.mobile(c.mobile)
        c.mobile2 = validate.mobile(c.mobile2, required=False)
        c.national_id = validate.national_id(c.national_id)
    except validate.ValidationError as e:
        raise CustomerError(str(e)) from e
    if c.customer_type not in TYPES or c.price_level not in LEVELS:
        raise CustomerError("نوع العميل أو فئة السعر غير معروفة")
    if c.credit_limit < 0 or c.credit_days < 0:
        raise CustomerError("حد الآجل ومدته لا يكونان سالبين")
    for vehicle in c.vehicles:
        check_vehicle_year(vehicle.year)
    return c


def _duplicate(con, mobile: str, excluding: int | None) -> str | None:
    r = con.execute("SELECT name FROM customers WHERE mobile=? AND id IS NOT ?", (mobile, excluding)).fetchone()
    return r[0] if r else None


def second_phone_clash(con, mobile2: str, excluding: int | None = None) -> list[str]:
    """Other customers using this number as mobile or second phone: a warning, never a refusal."""
    try:
        number = validate.mobile(mobile2, required=False)
    except validate.ValidationError:
        return []
    if not number:
        return []
    return [r[0] for r in con.execute(
        "SELECT name FROM customers WHERE (mobile=? OR mobile2=?) AND id IS NOT ? ORDER BY id",
        (number, number, excluding))]


def _save_vehicles(con, customer_id: int, vehicles: list) -> None:
    con.execute("DELETE FROM customer_vehicles WHERE customer_id=?", (customer_id,))
    for v in vehicles:
        if not any((v.make, v.model, v.plate)):
            continue
        plate = (v.plate or "").strip()
        con.execute(
            "INSERT INTO customer_vehicles (customer_id, make, model, year, plate, plate_norm, tire_front, tire_rear, battery, odometer) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (customer_id, v.make.strip() or None, v.model.strip() or None, v.year, plate or None,
             norm_ar(plate).replace(" ", "") or None, v.tire_front.strip().upper() or None,
             v.tire_rear.strip().upper() or None, v.battery.strip() or None, v.odometer))


def _guard_credit_terms(con, by, c: Customer, stored: Customer | None = None) -> None:
    """Only an active manager changes credit terms; others keep the stored or default ones."""
    if is_active_manager(con, by):
        return
    base = stored or Customer(None, "", "")
    if any(getattr(c, name) != getattr(base, name) for name in _CREDIT_TERMS):
        raise CustomerError("تحديد حد الآجل ومدته وفئة السعر من صلاحية المدير فقط")


def _check_credit_days(c: Customer, stored: Customer | None = None) -> None:
    """Refuse days above the ceiling unless they equal the stored value (older cards may exceed it)."""
    if c.credit_days > MAX_CREDIT_DAYS and c.credit_days != (stored.credit_days if stored else 0):
        raise CustomerError(f"مدة السداد لا تزيد على {MAX_CREDIT_DAYS} يومًا")


def _terms_detail(old: Customer, new: Customer) -> str:
    """Audit text for the credit terms that differ between two cards; the limit stays last."""
    detail = ""
    if old.price_level != new.price_level:
        detail += f" · فئة السعر {LEVELS[old.price_level]} → {LEVELS[new.price_level]}"
    if old.credit_days != new.credit_days:
        detail += f" · مدة السداد {old.credit_days} → {new.credit_days}"
    if old.credit_limit != new.credit_limit:
        detail += f" · حد الآجل {old.credit_limit} → {new.credit_limit}"
    return detail


def create(con, by, c: Customer, *, whatsapp_consent=None) -> Customer:
    require(con, by, "customers.manage", CustomerError)
    if type(whatsapp_consent) is bool:
        c.whatsapp_ok = whatsapp_consent
    _clean(c)
    _guard_credit_terms(con, by, c)
    _check_credit_days(c)
    dup = _duplicate(con, c.mobile, None)
    if dup:
        raise CustomerError(f"يوجد عميل مسجّل بنفس الرقم: {dup}")
    with transaction(con):
        cur = con.execute(
            "INSERT INTO customers (name, name_norm, mobile, mobile2, national_id, customer_type, price_level, credit_limit, "
            "credit_days, address, work_place, tax_id, notes, whatsapp_ok) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (c.name, norm_ar(c.name), c.mobile, c.mobile2 or None, c.national_id or None, c.customer_type, c.price_level,
             c.credit_limit, c.credit_days, c.address.strip() or None, c.work_place.strip() or None,
             c.tax_id.strip() or None, c.notes.strip() or None, int(c.whatsapp_ok)))
        c.id = cur.lastrowid
        _save_vehicles(con, c.id, c.vehicles)
        try:
            email_contacts.apply(con, by, "customer", c.id, c.email, c.email_ok, creating=True)
        except EmailError as e:
            raise CustomerError(str(e)) from e
        audit(con, by, "customer.create", "customer", c.id,
              f"{c.name} · {c.mobile}" + _terms_detail(Customer(None, "", ""), c))
        whatsapp_consents.apply_card(con, by, "customer", c.id, whatsapp_consent)
    return get(con, c.id)


def update(con, by, c: Customer, *, whatsapp_consent=None, expected_consent=None, expected_email=None,
           email_confirmed=False) -> Customer:
    require(con, by, "customers.manage", CustomerError)
    if type(whatsapp_consent) is bool:
        c.whatsapp_ok = whatsapp_consent
    _clean(c)
    old = get(con, c.id)
    _guard_credit_terms(con, by, c, old)
    _check_credit_days(c, old)
    dup = _duplicate(con, c.mobile, c.id)
    if dup:
        raise CustomerError(f"يوجد عميل مسجّل بنفس الرقم: {dup}")
    with transaction(con):
        if whatsapp_consent is not None and expected_consent is None:
            raise CustomerError("أعد فتح البطاقة قبل تغيير موافقة واتساب")
        if expected_consent is not None:
            whatsapp_consents.check_card(con, by, "customer", c.id, expected_consent)
        con.execute(
            "UPDATE customers SET name=?, name_norm=?, mobile=?, mobile2=?, national_id=?, customer_type=?, price_level=?, "
            "credit_limit=?, credit_days=?, address=?, work_place=?, tax_id=?, notes=?, whatsapp_ok=?, "
            "updated_at=strftime('%Y-%m-%d %H:%M:%S','now','localtime') WHERE id=?",
            (c.name, norm_ar(c.name), c.mobile, c.mobile2 or None, c.national_id or None, c.customer_type, c.price_level,
             c.credit_limit, c.credit_days, c.address.strip() or None, c.work_place.strip() or None,
             c.tax_id.strip() or None, c.notes.strip() or None, int(c.whatsapp_ok), c.id))
        _save_vehicles(con, c.id, c.vehicles)
        detail = f"{c.name}"
        if old.mobile != c.mobile:
            detail += f" · الموبايل {old.mobile} → {c.mobile}"
        if old.national_id != c.national_id:
            detail += " · تغيير الرقم القومي"
        detail += _terms_detail(old, c)
        try:
            email_contacts.apply(con, by, "customer", c.id, c.email, c.email_ok,
                                 expected=expected_email, confirmed=email_confirmed)
        except EmailError as e:
            raise CustomerError(str(e)) from e
        audit(con, by, "customer.update", "customer", c.id, detail)
        whatsapp_consents.apply_card(con, by, "customer", c.id, whatsapp_consent)
    return get(con, c.id)


def set_active(con, by, customer_id: int, active: bool) -> None:
    require(con, by, "customers.manage", CustomerError)
    with transaction(con):
        con.execute("UPDATE customers SET active=? WHERE id=?", (int(active), customer_id))
        audit(con, by, "customer.activate" if active else "customer.deactivate", "customer", customer_id)


def has_documents(con, customer_id: int) -> bool:
    return False


def delete(con, by, customer_id: int) -> None:
    require(con, by, "customers.manage", CustomerError)
    if has_documents(con, customer_id):
        raise CustomerError("للعميل مستندات مسجّلة؛ أوقفه بدل حذفه")
    c = get(con, customer_id)
    with transaction(con):
        con.execute("DELETE FROM customers WHERE id=?", (customer_id,))
        audit(con, by, "customer.delete", "customer", customer_id, f"{c.name} · {c.mobile}")


def get(con, customer_id: int) -> Customer:
    rows = _rows(con, "SELECT * FROM customers WHERE id=?", (customer_id,))
    if not rows:
        raise CustomerError("العميل غير موجود")
    c = _from_row(rows[0])
    c.vehicles = [Vehicle(v["make"] or "", v["model"] or "", v["year"], v["plate"] or "", v["tire_front"] or "",
                          v["tire_rear"] or "", v["battery"] or "", v["odometer"], v["id"])
                  for v in _rows(con, "SELECT * FROM customer_vehicles WHERE customer_id=? ORDER BY id", (customer_id,))]
    return c


_PARTY_ROW_SQL = (
    "SELECT c.id, c.name, c.mobile, c.price_level, c.customer_type, "
    "(SELECT make || ' ' || COALESCE(model,'') FROM customer_vehicles v "
    "WHERE v.customer_id=c.id ORDER BY v.id LIMIT 1), c.active FROM customers c"
)


def get_search_row(con, customer_id: int) -> tuple | None:
    """Read the selected party by identity, including an inactive customer."""
    return con.execute(_PARTY_ROW_SQL + " WHERE c.id=?", (customer_id,)).fetchone()


def search(con, query: str = "", level: str | None = None, include_inactive: bool = False,
           limit: int = 300, offset: int = 0, *, only_inactive: bool = False) -> list[tuple]:
    q = (query or "").strip()
    where, params = [], []
    if only_inactive:
        where.append("c.active=0")
    elif not include_inactive:
        where.append("c.active=1")
    if level:
        where.append("c.price_level=?")
        params.append(level)
    if q:
        nq = f"%{norm_ar(q)}%"
        digits = "".join(ch for ch in validate.to_latin(q) if ch.isdigit())
        where.append("(c.name_norm LIKE ? OR (? <> '' AND (c.mobile LIKE ? OR c.mobile2 LIKE ?)) OR EXISTS "
                     "(SELECT 1 FROM customer_vehicles v WHERE v.customer_id=c.id AND v.plate_norm LIKE ?))")
        params += [nq, digits, f"%{digits}%", f"%{digits}%", f"%{norm_ar(q).replace(' ', '')}%"]
    sql = (_PARTY_ROW_SQL + (" WHERE " + " AND ".join(where) if where else "") +
           " ORDER BY c.name_norm LIMIT ? OFFSET ?")
    return con.execute(sql, (*params, limit, offset)).fetchall()


def count(con) -> int:
    return con.execute("SELECT count(*) FROM customers WHERE active=1").fetchone()[0]
