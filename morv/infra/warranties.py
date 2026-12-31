"""Battery warranty records tied to a posted sale line; they never change an invoice, entry or stock."""
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from morv.core.text import norm_ar
from morv.infra import inventory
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
    warranty_no: str     # the shop's own unique number, generated when the sale is posted
    maker_serial: str    # the manufacturer's serial, only when the shop entered it
    status: str          # active, expired or closed


_INTERNAL_NO = re.compile(r"WR-?\d{4,}")      # the shape of generated numbers; a maker serial may not use it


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


def _optional_serial(text) -> str:
    """The manufacturer's serial is optional: blank stays blank, anything typed is normalised like before."""
    if not str(text or "").strip():
        return ""
    serial = normalize_serial(text)
    if _INTERNAL_NO.fullmatch(serial):
        raise WarrantyError(f"الصيغة {serial} محجوزة لأرقام الضمان الداخلية؛ أدخل الرقم التسلسلي المطبوع على البطارية")
    return serial


def _shape(entry: Entry) -> Entry:
    start, end = _day(entry.start_date, "بداية الضمان"), _day(entry.end_date, "نهاية الضمان")
    if end < start:
        raise WarrantyError("نهاية الضمان قبل بدايته")
    if entry.source not in SOURCES:
        raise WarrantyError("مصدر الضمان غير معروف")
    terms = (entry.terms or "").strip()
    if len(terms) > 1000:
        raise WarrantyError("شروط الضمان أطول من 1000 حرف")
    return Entry(_optional_serial(entry.serial), start, end, terms, entry.source, entry.replaces_id)


def check(con: sqlite3.Connection, entries) -> list[Entry]:
    """Validate entries before a sale posts: a typed maker serial is neither repeated nor under warranty."""
    shaped = [_shape(e) for e in entries]
    seen = set()
    for e in shaped:
        if not e.serial:
            continue                    # a unit without a maker serial is identified by its internal number
        if e.serial in seen:
            raise WarrantyError(f"الرقم التسلسلي {e.serial} مكرر في الفاتورة")
        seen.add(e.serial)
        same = "(serial=?1 OR maker_serial=?1 OR warranty_no=?1)" if numbered(con) else "serial=?1"
        if con.execute(f"SELECT 1 FROM battery_warranties WHERE {same} AND closed_return_id IS NULL "
                       "AND end_date >= ?2", (e.serial, e.start_date)).fetchone():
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


DURATION_UNITS = ("day", "month", "year")
MAX_DURATION = {"day": 36500, "month": 1200, "year": 100}      # the largest amount each unit accepts


def end_for(start: str, amount: int, unit: str) -> str:
    """Warranty end for a start date: days add exactly, months and years reuse add_months.

    A month or year keeps the start's day-of-month, clamped to the target month's last day
    (31 Jan + 1 month = 28/29 Feb; 29 Feb + 1 year = 28 Feb, + 4 years = 29 Feb). The end date
    itself is still covered, so 1 day from 1 Jan ends on 2 Jan, like the month rule.
    """
    if unit not in DURATION_UNITS or not 1 <= amount <= MAX_DURATION[unit]:
        raise ValueError("duration")
    if unit == "day":
        return (date.fromisoformat(start) + timedelta(days=amount)).isoformat()
    return add_months(start, amount * (12 if unit == "year" else 1))


def duration_of(start: str, end: str) -> tuple[int, str] | None:
    """The (amount, unit) that end_for turns into this exact end, preferring years, then months; else None."""
    try:
        for months in range(1, MAX_DURATION["month"] + 1):
            if add_months(start, months) == end:
                return (months // 12, "year") if months % 12 == 0 else (months, "month")
        days = (date.fromisoformat(end) - date.fromisoformat(start)).days
    except ValueError:
        return None
    return (days, "day") if 0 < days <= MAX_DURATION["day"] else None


def _allow(con: sqlite3.Connection, by) -> None:
    if by is None or not has_permission(con, by, "sales.post"):
        raise WarrantyError("لا تملك صلاحية تسجيل الضمان")


def record(con: sqlite3.Connection, by, *, sale_line_id: int, entries, record_key: str | None = None) -> list[int]:
    """Attach warranties to a posted battery sale line; fewer entries than units is fine.

    With a record_key, repeating the same call returns the rows it already made instead of recording again."""
    _allow(con, by)
    with transaction(con):
        return _insert(con, by, sale_line_id, entries, record_key)


def record_sale(con: sqlite3.Connection, by, *, sale_id: int, per_line: dict[int, list],
                record_key: str | None = None) -> list[int]:
    """Attach warranties to several lines (by line_no) of one posted sale; all of them or none."""
    _allow(con, by)
    with transaction(con):
        line_ids = dict(con.execute("SELECT line_no, id FROM sale_lines WHERE sale_id=?", (sale_id,)).fetchall())
        ids = []
        for line_no, entries in per_line.items():
            if line_no not in line_ids:
                raise WarrantyError("صنف الفاتورة غير موجود")
            ids += _insert(con, by, line_ids[line_no], entries, record_key)
        return ids


def net_qty(con: sqlite3.Connection, sale_line_id: int) -> int:
    """Units of a sale line still with the customer: sold (as corrected) minus every posted return of that line."""
    # Pre-0087 schemas (seeded by older tests) have no quantity_corrections table; l.qty is then the only figure.
    sold = ("(SELECT effective_qty FROM sale_line_quantities WHERE sale_line_id = l.id)"
            if inventory.has_table(con, "quantity_corrections") else "l.qty")
    return con.execute(
        f"SELECT {sold} - coalesce((SELECT sum(r.qty) FROM sale_return_lines r WHERE r.sale_line_id = l.id), 0) "
        "FROM sale_lines l WHERE l.id=?", (sale_line_id,)).fetchone()[0]


def _check_replacement(con: sqlite3.Connection, replaced_id: int, sale_line_id: int) -> None:
    """A replacement continues one returned warranty of the same customer, once."""
    row = con.execute("SELECT w.closed_return_id, s.customer_id FROM battery_warranties w "
                      "JOIN sale_lines l ON l.id = w.sale_line_id JOIN sales s ON s.id = l.sale_id WHERE w.id=?",
                      (replaced_id,)).fetchone()
    if not row:
        raise WarrantyError("الضمان المستبدَل غير موجود")
    if row[0] is None:
        raise WarrantyError("الضمان المستبدَل غير مغلق بمرتجع")
    if con.execute("SELECT 1 FROM battery_warranties WHERE replaces_id=?", (replaced_id,)).fetchone():
        raise WarrantyError("الضمان المستبدَل سبق استبداله")
    customer = con.execute("SELECT s.customer_id FROM sale_lines l JOIN sales s ON s.id = l.sale_id WHERE l.id=?",
                           (sale_line_id,)).fetchone()[0]
    if customer is None or customer != row[1]:
        raise WarrantyError("الضمان المستبدَل لعميل آخر")


def _next_number(con: sqlite3.Connection) -> tuple[int, str]:
    """The next row id (rows are never deleted) and its internal number; call inside a transaction."""
    new_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM battery_warranties").fetchone()[0]
    counter = new_id
    while con.execute("SELECT 1 FROM battery_warranties WHERE warranty_no=?1 OR serial=?1 OR maker_serial=?1",
                      (f"WR-{counter:06d}",)).fetchone():
        counter += 1                    # an older record already uses this text as its serial; never reuse it
    return new_id, f"WR-{counter:06d}"


def _insert(con: sqlite3.Connection, by, sale_line_id: int, entries, record_key: str | None = None) -> list[int]:
    line = con.execute("SELECT l.qty, s.sale_date, i.kind FROM sale_lines l JOIN sales s ON s.id=l.sale_id "
                       "JOIN items i ON i.id=l.item_id WHERE l.id=?", (sale_line_id,)).fetchone()
    if not line:
        raise WarrantyError("صنف الفاتورة غير موجود")
    if line[2] != "battery":
        raise WarrantyError("الضمان للبطاريات فقط")
    shaped = [_shape(e) for e in entries]
    ids: list[int | None] = [None] * len(shaped)
    if record_key:                              # a retry finds its own earlier rows and adds nothing twice
        for slot in range(len(shaped)):
            row = con.execute("SELECT id FROM battery_warranties WHERE record_key=? AND sale_line_id=? AND unit_no=?",
                              (record_key, sale_line_id, slot + 1)).fetchone()
            ids[slot] = row[0] if row else None
    fresh = [(slot, e) for slot, e in enumerate(shaped) if ids[slot] is None]
    check(con, [e for _slot, e in fresh])
    for _slot, e in fresh:
        if e.serial and con.execute("SELECT 1 FROM battery_warranties WHERE sale_line_id=? AND serial=? "
                                    "AND closed_return_id IS NOT NULL", (sale_line_id, e.serial)).fetchone():
            raise WarrantyError(f"الرقم التسلسلي {e.serial} سبق إرجاعه من هذا الصنف")
    open_now = con.execute("SELECT count(*) FROM battery_warranties WHERE sale_line_id=? AND closed_return_id IS NULL",
                           (sale_line_id,)).fetchone()[0]
    if open_now + len(fresh) > net_qty(con, sale_line_id):
        raise WarrantyError("عدد وحدات الضمان أكبر من الكمية الصافية بعد المرتجعات")
    for slot, e in fresh:
        if e.start_date < line[1]:
            raise WarrantyError("بداية الضمان قبل تاريخ الفاتورة")
        if e.replaces_id is not None:
            _check_replacement(con, e.replaces_id, sale_line_id)
        new_id, number = _next_number(con)
        con.execute(
            "INSERT INTO battery_warranties (id, sale_line_id, serial, start_date, end_date, terms, source, "
            "replaces_id, user_id, warranty_no, maker_serial, record_key, unit_no) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (new_id, sale_line_id, e.serial or number, e.start_date, e.end_date, e.terms, e.source, e.replaces_id,
             by.id, number, e.serial or None, record_key, slot + 1 if record_key else None))
        audit(con, by, "warranty.record", "battery_warranties", new_id, number)
        ids[slot] = new_id
    return ids


def numbered(con: sqlite3.Connection) -> bool:
    """False on schemas older than 0085, which have no internal warranty numbers yet."""
    return any(r[1] == "warranty_no" for r in con.execute("PRAGMA table_info(battery_warranties)"))


def available(con: sqlite3.Connection) -> bool:
    """Historical migration fixtures still post returns on schemas older than 0083."""
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='battery_warranties'").fetchone() is not None


def settle_return(con: sqlite3.Connection, by, *, return_id: int, chosen, unnumbered=None) -> None:
    """Close warranties for a return inside its transaction; nothing is closed by assumption.

    A full return closes every open warranty of the line. A partial return of a line with open warranties must
    account for each returned unit: a chosen serial, or a unit the user confirms has no recorded serial."""
    if not available(con):
        return
    ids = sorted(set(chosen))
    unnumbered = dict(unnumbered or {})
    lines = {line: int(qty) for line, qty in con.execute(
        "SELECT sale_line_id, sum(qty) FROM sale_return_lines WHERE return_id=? GROUP BY sale_line_id", (return_id,))}
    if any(line not in lines or type(n) is not int or not 0 <= n <= lines[line] for line, n in unnumbered.items()):
        raise WarrantyError("عدد الوحدات بلا رقم مسجّل غير صالح")
    per_line: dict[int, int] = {}
    for wid in ids:
        row = con.execute("SELECT sale_line_id, closed_return_id FROM battery_warranties WHERE id=?", (wid,)).fetchone()
        if not row:
            raise WarrantyError("الضمان غير موجود")
        if row[0] not in lines:
            raise WarrantyError("الضمان لا يخص صنفًا في هذا المرتجع")
        if row[1] is not None:
            raise WarrantyError("الضمان مغلق بمرتجع")
        per_line[row[0]] = per_line.get(row[0], 0) + 1

    def close(wid):
        con.execute("UPDATE battery_warranties SET closed_return_id=? WHERE id=? AND closed_return_id IS NULL",
                    (return_id, wid))
        audit(con, by, "warranty.close", "battery_warranties", wid, str(return_id))

    for line_id, back in lines.items():
        open_before = con.execute("SELECT count(*) FROM battery_warranties WHERE sale_line_id=? "
                                  "AND closed_return_id IS NULL", (line_id,)).fetchone()[0]
        held_after = net_qty(con, line_id)
        if open_before and held_after:
            plain = unnumbered.get(line_id, 0)
            if per_line.get(line_id, 0) + plain != back:
                raise WarrantyError("حدّد الأرقام التسلسلية المرتجعة أو أكّد أن الوحدات بلا أرقام مسجلة")
            if plain > held_after + back - open_before:
                raise WarrantyError("عدد الوحدات بلا رقم أكبر من الوحدات التي بلا ضمان مسجّل")
        elif per_line.get(line_id) or unnumbered.get(line_id):
            if not open_before:
                raise WarrantyError("لا ضمان مفتوح على هذا الصنف")
    for wid in ids:
        close(wid)
    for line_id in lines:
        if not net_qty(con, line_id):
            for (wid,) in con.execute("SELECT id FROM battery_warranties WHERE sale_line_id=? "
                                      "AND closed_return_id IS NULL ORDER BY id", (line_id,)).fetchall():
                close(wid)


def closing_matches(con: sqlite3.Connection, return_id: int, given) -> bool:
    """A retried return must name the serials it closed; a full return may leave the closing implicit."""
    if not available(con):
        return True
    closed = {r[0] for r in con.execute("SELECT id FROM battery_warranties WHERE closed_return_id=?", (return_id,))}
    given = set(given)
    if given == closed:
        return True
    lines = [r[0] for r in con.execute("SELECT DISTINCT w.sale_line_id FROM battery_warranties w "
                                       "WHERE w.closed_return_id=?", (return_id,))]
    return given < closed and all(net_qty(con, line) == 0 for line in lines)


def open_for_lines(con: sqlite3.Connection, line_ids) -> list[tuple]:
    """Unclosed warranties (id, line, warranty_no, maker_serial) on sale lines, for a return to choose."""
    ids = list(line_ids)
    if not ids:
        return []
    columns = "warranty_no, coalesce(maker_serial, '')" if numbered(con) else "serial, serial"
    return con.execute(f"SELECT id, sale_line_id, {columns} FROM battery_warranties WHERE closed_return_id IS NULL "
                       f"AND sale_line_id IN ({','.join('?' * len(ids))}) ORDER BY id", ids).fetchall()


def status(end_date: str, closed, today: str) -> str:
    return "closed" if closed else ("active" if end_date >= today else "expired")


_FOUND = ("SELECT w.id, w.serial, s.number, s.sale_date, coalesce(c.name, ''), coalesce(c.mobile, ''), i.name, "
          "w.start_date, w.end_date, w.terms, w.source, r.number, w.warranty_no, coalesce(w.maker_serial, '') "
          "FROM battery_warranties w "
          "JOIN sale_lines l ON l.id=w.sale_line_id JOIN sales s ON s.id=l.sale_id JOIN items i ON i.id=l.item_id "
          "LEFT JOIN customers c ON c.id=s.customer_id LEFT JOIN sale_returns r ON r.id=w.closed_return_id ")


def search(con: sqlite3.Connection, query: str, *, today: str | None = None, limit: int = 100) -> list[Found]:
    """Find by warranty number, maker serial, invoice number, or customer mobile/name; newest first."""
    today = today or date.today().isoformat()
    q = (query or "").translate(_DIGITS).strip()
    if not q:
        return []
    like = f"%{norm_ar(q)}%"
    rows = con.execute(
        _FOUND + "WHERE w.serial LIKE ? ESCAPE '\\' OR w.warranty_no LIKE ? ESCAPE '\\' "
        "OR upper(s.number) LIKE ? ESCAPE '\\' OR c.mobile LIKE ? ESCAPE '\\' "
        "OR c.name_norm LIKE ? ORDER BY w.id DESC LIMIT ?",
        (_pat(q.upper()), _pat(q.upper()), _pat(q.upper()), _pat(q), like, limit)).fetchall()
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
    """Battery lines of one invoice: units still held after corrections, returns and open serial warranties."""
    # qty is the corrected (effective) quantity, same figure net_qty uses, so a correction on the line is
    # reflected here too, not just l.qty as originally recorded.
    sold = ("(SELECT effective_qty FROM sale_line_quantities WHERE sale_line_id = l.id)"
            if inventory.has_table(con, "quantity_corrections") else "l.qty")
    rows = con.execute(
        f"SELECT l.line_no, l.item_id, i.name, {sold} - coalesce((SELECT sum(r.qty) FROM sale_return_lines r "
        "WHERE r.sale_line_id = l.id), 0), (SELECT count(*) FROM battery_warranties w "
        "WHERE w.sale_line_id=l.id AND w.closed_return_id IS NULL), s.number, s.sale_date, s.customer_id "
        "FROM sale_lines l "
        "JOIN sales s ON s.id=l.sale_id JOIN items i ON i.id=l.item_id "
        "WHERE l.sale_id=? AND i.kind='battery' ORDER BY l.line_no", (sale_id,)).fetchall()
    return [BatteryLine(*r) for r in rows]


def _pat(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
