"""Battery warranty records tied to a posted sale line; they never change an invoice, entry or stock."""
import sqlite3
from dataclasses import dataclass
from datetime import date

from morv.core.text import norm_ar
from morv.infra.db.connection import transaction
from morv.infra.users import audit, has_permission

SOURCES = ("manual", "item", "supplier")
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


class WarrantyError(ValueError):
    pass


@dataclass(frozen=True)
class Entry:
    serial: str
    start_date: str
    end_date: str
    terms: str = ""
    source: str = "manual"
    replaces_id: int | None = None


@dataclass(frozen=True)
class Found:
    id: int
    serial: str
    invoice: str
    sale_date: str
    customer: str
    mobile: str
    item: str
    start_date: str
    end_date: str
    terms: str
    source: str
    closed_return: str | None
    status: str          # active, expired or closed


def normalize_serial(text) -> str:
    serial = " ".join(str(text or "").translate(_DIGITS).split()).upper()
    if not 3 <= len(serial) <= 60:
        raise WarrantyError("الرقم التسلسلي بين 3 و60 حرفًا")
    return serial


def _day(value, label) -> str:
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise WarrantyError(f"{label} غير صالح") from None
    if parsed.isoformat() != value:
        raise WarrantyError(f"{label} غير صالح")
    return value


def _shape(entry: Entry) -> Entry:
    start, end = _day(entry.start_date, "بداية الضمان"), _day(entry.end_date, "نهاية الضمان")
    if end < start:
        raise WarrantyError("نهاية الضمان قبل بدايته")
    if entry.source not in SOURCES:
        raise WarrantyError("مصدر الضمان غير معروف")
    terms = (entry.terms or "").strip()
    if len(terms) > 1000:
        raise WarrantyError("شروط الضمان أطول من 1000 حرف")
    return Entry(normalize_serial(entry.serial), start, end, terms, entry.source, entry.replaces_id)


def check(con: sqlite3.Connection, entries) -> list[Entry]:
    """Validate entries before a sale posts: no repeated serial, none already under active warranty."""
    shaped = [_shape(e) for e in entries]
    seen = set()
    for e in shaped:
        if e.serial in seen:
            raise WarrantyError(f"الرقم التسلسلي {e.serial} مكرر في الفاتورة")
        seen.add(e.serial)
        if con.execute("SELECT 1 FROM battery_warranties WHERE serial=? AND closed_return_id IS NULL "
                       "AND end_date >= ?", (e.serial, e.start_date)).fetchone():
            raise WarrantyError(f"الرقم التسلسلي {e.serial} مسجّل بضمان فعال")
    return shaped


def default_months(con: sqlite3.Connection, item_id: int) -> int | None:
    """The item's recorded warranty months, for review only; None when nothing is recorded."""
    row = con.execute("SELECT value FROM item_attrs WHERE item_id=? AND field_key='war'", (item_id,)).fetchone()
    try:
        months = int(str(row[0]).translate(_DIGITS)) if row else 0
    except ValueError:
        return None
    return months if months > 0 else None


def add_months(day: str, months: int) -> str:
    """The same day-of-month `months` later, clamped to the month's last day."""
    start = date.fromisoformat(day)
    total = start.month - 1 + months
    year, month = start.year + total // 12, total % 12 + 1
    last = (date(year + (month == 12), month % 12 + 1, 1) - date.resolution).day
    return date(year, month, min(start.day, last)).isoformat()


def _allow(con: sqlite3.Connection, by) -> None:
    if by is None or not has_permission(con, by, "sales.post"):
        raise WarrantyError("لا تملك صلاحية تسجيل الضمان")


def record(con: sqlite3.Connection, by, *, sale_line_id: int, entries) -> list[int]:
    """Attach serial warranties to a posted battery sale line; fewer entries than units is fine."""
    _allow(con, by)
    with transaction(con):
        return _insert(con, by, sale_line_id, entries)


def record_sale(con: sqlite3.Connection, by, *, sale_id: int, per_line: dict[int, list]) -> list[int]:
    """Attach warranties to several lines (by line_no) of one posted sale; all of them or none."""
    _allow(con, by)
    with transaction(con):
        line_ids = dict(con.execute("SELECT line_no, id FROM sale_lines WHERE sale_id=?", (sale_id,)).fetchall())
        ids = []
        for line_no, entries in per_line.items():
            if line_no not in line_ids:
                raise WarrantyError("سطر الفاتورة غير موجود")
            ids += _insert(con, by, line_ids[line_no], entries)
        return ids


def net_qty(con: sqlite3.Connection, sale_line_id: int) -> int:
    """Units of a sale line still with the customer: sold minus every posted return of that line."""
    return con.execute(
        "SELECT l.qty - coalesce((SELECT sum(r.qty) FROM sale_return_lines r WHERE r.sale_line_id = l.id), 0) "
        "FROM sale_lines l WHERE l.id=?", (sale_line_id,)).fetchone()[0]


def _insert(con: sqlite3.Connection, by, sale_line_id: int, entries) -> list[int]:
    line = con.execute("SELECT l.qty, s.sale_date, i.kind FROM sale_lines l JOIN sales s ON s.id=l.sale_id "
                       "JOIN items i ON i.id=l.item_id WHERE l.id=?", (sale_line_id,)).fetchone()
    if not line:
        raise WarrantyError("سطر الفاتورة غير موجود")
    if line[2] != "battery":
        raise WarrantyError("الضمان بالرقم التسلسلي للبطاريات فقط")
    shaped = check(con, entries)
    for e in shaped:
        if con.execute("SELECT 1 FROM battery_warranties WHERE sale_line_id=? AND serial=? "
                       "AND closed_return_id IS NOT NULL", (sale_line_id, e.serial)).fetchone():
            raise WarrantyError(f"الرقم التسلسلي {e.serial} سبق إرجاعه من هذا السطر")
    open_now = con.execute("SELECT count(*) FROM battery_warranties WHERE sale_line_id=? AND closed_return_id IS NULL",
                           (sale_line_id,)).fetchone()[0]
    if open_now + len(shaped) > net_qty(con, sale_line_id):
        raise WarrantyError("عدد الأرقام التسلسلية أكبر من الكمية الصافية بعد المرتجعات")
    ids = []
    for e in shaped:
        if e.start_date < line[1]:
            raise WarrantyError("بداية الضمان قبل تاريخ الفاتورة")
        if e.replaces_id is not None and not con.execute(
                "SELECT 1 FROM battery_warranties WHERE id=?", (e.replaces_id,)).fetchone():
            raise WarrantyError("الضمان المستبدَل غير موجود")
        new = con.execute(
            "INSERT INTO battery_warranties (sale_line_id, serial, start_date, end_date, terms, source, "
            "replaces_id, user_id) VALUES (?,?,?,?,?,?,?,?)",
            (sale_line_id, e.serial, e.start_date, e.end_date, e.terms, e.source, e.replaces_id, by.id)).lastrowid
        audit(con, by, "warranty.record", "battery_warranties", new, e.serial)
        ids.append(new)
    return ids


def settle_return(con: sqlite3.Connection, by, *, return_id: int, chosen) -> None:
    """Close warranties for a return inside its transaction: chosen units, all of a fully returned line.

    A partial return that leaves more open serials than units still held must name the returned serials."""
    ids = sorted(set(chosen))
    lines = dict(con.execute("SELECT sale_line_id, sum(qty) FROM sale_return_lines WHERE return_id=? "
                             "GROUP BY sale_line_id", (return_id,)))
    per_line: dict[int, int] = {}
    for wid in ids:
        row = con.execute("SELECT sale_line_id, closed_return_id FROM battery_warranties WHERE id=?", (wid,)).fetchone()
        if not row:
            raise WarrantyError("الضمان غير موجود")
        if row[0] not in lines:
            raise WarrantyError("الضمان لا يخص سطرًا في هذا المرتجع")
        if row[1] is not None and row[1] != return_id:
            raise WarrantyError("الضمان مغلق بمرتجع آخر")
        per_line[row[0]] = per_line.get(row[0], 0) + 1
    for line_id, n in per_line.items():
        if n > lines[line_id]:
            raise WarrantyError("عدد الضمانات المغلقة أكبر من كمية المرتجع")

    def close(wid):
        con.execute("UPDATE battery_warranties SET closed_return_id=? WHERE id=? AND closed_return_id IS NULL",
                    (return_id, wid))
        audit(con, by, "warranty.close", "battery_warranties", wid, str(return_id))

    for wid in ids:
        close(wid)
    for line_id in lines:
        left = [r[0] for r in con.execute("SELECT id FROM battery_warranties WHERE sale_line_id=? "
                                          "AND closed_return_id IS NULL ORDER BY id", (line_id,))]
        held = net_qty(con, line_id)
        if left and held == 0:
            for wid in left:
                close(wid)
        elif len(left) > held:
            raise WarrantyError("حدّد الأرقام التسلسلية للوحدات المرتجعة؛ لا يمكن تحديدها بيقين")


def open_for_lines(con: sqlite3.Connection, line_ids) -> list[tuple]:
    """Unclosed warranties (id, sale_line_id, serial) on sale lines, for choosing what a return takes back."""
    ids = list(line_ids)
    if not ids:
        return []
    return con.execute("SELECT id, sale_line_id, serial FROM battery_warranties WHERE closed_return_id IS NULL "
                       f"AND sale_line_id IN ({','.join('?' * len(ids))}) ORDER BY id", ids).fetchall()


def status(end_date: str, closed, today: str) -> str:
    return "closed" if closed else ("active" if end_date >= today else "expired")


_FOUND = ("SELECT w.id, w.serial, s.number, s.sale_date, coalesce(c.name, ''), coalesce(c.mobile, ''), i.name, "
          "w.start_date, w.end_date, w.terms, w.source, r.number FROM battery_warranties w "
          "JOIN sale_lines l ON l.id=w.sale_line_id JOIN sales s ON s.id=l.sale_id JOIN items i ON i.id=l.item_id "
          "LEFT JOIN customers c ON c.id=s.customer_id LEFT JOIN sale_returns r ON r.id=w.closed_return_id ")


def search(con: sqlite3.Connection, query: str, *, today: str | None = None, limit: int = 100) -> list[Found]:
    """Find by invoice number, serial, or customer mobile/name; newest first."""
    today = today or date.today().isoformat()
    q = (query or "").translate(_DIGITS).strip()
    if not q:
        return []
    like = f"%{norm_ar(q)}%"
    rows = con.execute(
        _FOUND + "WHERE w.serial LIKE ? ESCAPE '\\' OR upper(s.number) LIKE ? ESCAPE '\\' OR c.mobile LIKE ? ESCAPE '\\' "
        "OR c.name_norm LIKE ? ORDER BY w.id DESC LIMIT ?",
        (_pat(q.upper()), _pat(q.upper()), _pat(q), like, limit)).fetchall()
    return [Found(*r, status(r[8], r[11], today)) for r in rows]


def for_sale(con: sqlite3.Connection, sale_id: int, *, today: str | None = None) -> list[Found]:
    """Every warranty on one invoice, in line order."""
    today = today or date.today().isoformat()
    rows = con.execute(
        _FOUND + "WHERE s.id=? ORDER BY l.line_no, w.id", (sale_id,)).fetchall()
    return [Found(*r, status(r[8], r[11], today)) for r in rows]


def closed_for_customer(con: sqlite3.Connection, customer_id: int, *, today: str | None = None) -> list[Found]:
    """A customer's warranties closed by a return and not yet replaced, for linking a replacement."""
    today = today or date.today().isoformat()
    rows = con.execute(
        _FOUND + "WHERE s.customer_id=? AND w.closed_return_id IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM battery_warranties x WHERE x.replaces_id=w.id) ORDER BY w.id DESC", (customer_id,)).fetchall()
    return [Found(*r, status(r[8], r[11], today)) for r in rows]


@dataclass(frozen=True)
class BatteryLine:
    line_no: int
    item_id: int
    item: str
    qty: int
    held: int
    number: str
    sale_date: str
    customer_id: int | None


def battery_lines(con: sqlite3.Connection, sale_id: int) -> list[BatteryLine]:
    """Battery lines of one invoice: units still held after returns and open serial warranties."""
    rows = con.execute(
        "SELECT l.line_no, l.item_id, i.name, l.qty - coalesce((SELECT sum(r.qty) FROM sale_return_lines r "
        "WHERE r.sale_line_id = l.id), 0), (SELECT count(*) FROM battery_warranties w "
        "WHERE w.sale_line_id=l.id AND w.closed_return_id IS NULL), s.number, s.sale_date, s.customer_id "
        "FROM sale_lines l "
        "JOIN sales s ON s.id=l.sale_id JOIN items i ON i.id=l.item_id "
        "WHERE l.sale_id=? AND i.kind='battery' ORDER BY l.line_no", (sale_id,)).fetchall()
    return [BatteryLine(*r) for r in rows]


def _pat(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
