"""Items, their attributes and item-card field setup (database layer)."""
import re
import sqlite3
from dataclasses import dataclass, field

from morv.core import brand_catalog, item_kinds, tax, tire_catalog, validate
from morv.core.money import MoneyError
from morv.core.text import norm_ar, scanner_fix, strip_marks
from morv.infra.db.connection import transaction
from morv.infra.users import audit, is_active_manager, require

KINDS = item_kinds.LABELS
MAX_MIN_QTY = 100000          # one limit for the engine, the item card and the reorder approval
FIXED_KEYS = {"name", "code", "barcode", "brand", "model", "price_retail", "price_wholesale", "price_super",
              "min_qty", "notes"}


LINE_TABLES = ("sale_lines", "purchase_lines", "sale_return_lines", "purchase_return_lines")


def has_name_snapshot(con: sqlite3.Connection, table: str) -> bool:
    """False on schemas before the item-name snapshot, which tests still use to seed old documents."""
    return table in LINE_TABLES and bool(con.execute(
        "SELECT 1 FROM pragma_table_info(?) WHERE name='item_name'", (table,)).fetchone())


def name_sql(con: sqlite3.Connection, table: str, line: str, item: str = "i") -> str:
    """SQL for a document line's name: its snapshot, else the live item name only when there is none."""
    return f"coalesce({line}.item_name, {item}.name)" if has_name_snapshot(con, table) else f"{item}.name"


def live_name(con: sqlite3.Connection, item_id: int) -> str:
    return con.execute("SELECT name FROM items WHERE id=?", (item_id,)).fetchone()[0]


def line_name(con: sqlite3.Connection, table: str, line_id: int) -> str:
    """Name a document line shows: its own snapshot, and only when it has none the live item name."""
    return con.execute(
        f"SELECT coalesce(l.item_name, i.name) FROM {table} l JOIN items i ON i.id = l.item_id WHERE l.id=?",
        (line_id,)).fetchone()[0]


class ItemError(ValueError):
    """Item data refused, with a message fit to show."""


@dataclass
class Field:
    kind: str
    key: str
    label: str
    example: str
    ftype: str
    options: list
    show: bool
    required: bool
    print: bool
    filter: bool
    builtin: bool
    sort_order: int


@dataclass
class Item:
    id: int | None
    kind: str
    code: str
    name: str
    barcode: str = ""
    brand: str = ""
    model: str = ""
    price_retail: int = 0
    price_wholesale: int = 0
    price_super: int = 0
    min_qty: int = 0
    notes: str = ""
    active: bool = True
    attrs: dict = field(default_factory=dict)
    # None means the caller did not submit VAT fields (legacy/hidden form).
    # A loaded item always has the stored treatment, or standard on pre-34 schemas.
    tax_treatment: str | None = None
    tax_rate: int | None = None


# ---------- Field setup ----------

def fields(con, kind: str) -> list[Field]:
    rows = con.execute(
        "SELECT kind, key, label, example, ftype, options, show, required, print, filter, builtin, sort_order "
        "FROM item_fields WHERE kind IN ('common', ?) ORDER BY CASE kind WHEN 'common' THEN 0 ELSE 1 END, sort_order",
        (kind,)).fetchall()
    result = [Field(r[0], r[1], r[2], r[3] or "", r[4], (r[5] or "").split("|") if r[5] else [],
                    bool(r[6]), bool(r[7]), bool(r[8]), bool(r[9]), bool(r[10]), r[11]) for r in rows]
    for f in result:
        if (f.kind, f.key) == ("tire", "cat"):
            f.options = list(tire_catalog.CATEGORIES)
    return result


def tyre_catalog(con) -> dict[str, dict[str, int]]:
    result: dict[str, dict[str, int]] = {size: {} for size in tire_catalog.SIZES}
    rows = con.execute(
        "SELECT s.value, c.value, count(*) FROM items i "
        "JOIN item_attrs s ON s.item_id=i.id AND s.field_key='size' "
        "LEFT JOIN item_attrs c ON c.item_id=i.id AND c.field_key='cat' "
        "WHERE i.kind='tire' GROUP BY s.value, c.value").fetchall()
    for raw, category, count in rows:
        try:
            size = validate.tire_size(raw)["size"]
        except validate.ValidationError:
            continue
        counts = result.setdefault(size, {})
        if category in tire_catalog.CATEGORIES:
            counts[category] = counts.get(category, 0) + count
    return result


# Shared fields that mean nothing for a service: no stock, no brand
SERVICE_HIDDEN = ("brand", "model", "min_qty", "origin", "brand_country", "loc", "war", "cond")


def visible_fields(con, kind: str) -> list[Field]:
    out = [f for f in fields(con, kind) if f.show]
    if kind == "service":
        out = [f for f in out if f.key not in SERVICE_HIDDEN]
    return out


def set_field(con, by, kind: str, key: str, *, show=None, required=None, print_=None, filter_=None) -> None:
    require(con, by, "items.manage", ItemError)
    r = con.execute("SELECT builtin, show FROM item_fields WHERE kind=? AND key=?", (kind, key)).fetchone()
    if not r:
        raise ItemError("حقل غير معروف")
    if r[0] and (show is False or required is False):
        raise ItemError("هذا الحقل أساسي يعتمد عليه البرنامج ولا يمكن إخفاؤه")
    sets, params = [], []
    for col, val in (("show", show), ("required", required), ("print", print_), ("filter", filter_)):
        if val is not None:
            sets.append(f"{col}=?")
            params.append(int(val))
    if required:
        sets.append("show=1")              # Required implies visible
    if show is False:
        sets.append("required=0")          # Hidden cannot be required
    if sets:
        with transaction(con):
            con.execute(f"UPDATE item_fields SET {', '.join(sets)} WHERE kind=? AND key=?", (*params, kind, key))
            audit(con, by, "items.fields", "item_field", f"{kind}.{key}", ", ".join(sets))


def add_custom_field(con, by, kind: str, label: str, ftype: str, options: list | None = None) -> str:
    require(con, by, "items.manage", ItemError)
    if kind not in ("common", *KINDS) or ftype not in ("text", "num", "sel", "bool"):
        raise ItemError("نوع الحقل غير معروف")
    label = (label or "").strip()
    if not label:
        raise ItemError("اسم الحقل مطلوب")
    if ftype == "sel" and not options:
        raise ItemError("قائمة الاختيارات مطلوبة")
    n = con.execute("SELECT count(*) FROM item_fields WHERE key LIKE 'custom_%'").fetchone()[0] + 1
    key = f"custom_{n}"
    order = con.execute("SELECT COALESCE(max(sort_order),0)+1 FROM item_fields WHERE kind=?", (kind,)).fetchone()[0]
    with transaction(con):
        con.execute("INSERT INTO item_fields (kind, key, label, example, ftype, options, show, required, sort_order) "
                    "VALUES (?,?,?,?,?,?,1,0,?)",
                    (kind, key, label, "", ftype, "|".join(o.strip() for o in options) if options else None, order))
        audit(con, by, "items.fields.add", "item_field", f"{kind}.{key}", label)
    return key


# ---------- Items ----------

_PLAIN_NUMBER = re.compile(r"[+-]?(\d{1,15}(\.\d{0,15})?|\.\d{1,15})")   # keeps every plain decimal float() took; no nan, inf or exponent
_GROUPED_NUMBER = re.compile(r"[+-]?[1-9]\d{0,2}(,\d{3})+(\.\d*)?")      # a comma only separates thousands


def _clean(con, it: Item, previous_category: str = "") -> Item:
    if it.kind not in KINDS:
        raise ItemError("نوع الصنف غير معروف")
    it.name = (it.name or "").strip()
    it.code = validate.to_latin(strip_marks(it.code).strip()).upper()
    it.barcode = scanner_fix(it.barcode)
    it.brand = (it.brand or "").strip()
    it.model = (it.model or "").strip()
    if not it.name:
        raise ItemError("اسم الصنف مطلوب")
    if not it.code:
        raise ItemError("الكود الداخلي مطلوب")
    if it.price_retail <= 0:
        raise ItemError("سعر القطاعي مطلوب وأكبر من صفر")
    # Lower tiers inherit the tier above when left empty, as in the design
    it.price_wholesale = it.price_wholesale or it.price_retail
    it.price_super = it.price_super or it.price_wholesale
    if min(it.price_retail, it.price_wholesale, it.price_super) <= 0:
        raise ItemError("الأسعار أكبر من صفر")
    if type(it.min_qty) is not int or not 0 <= it.min_qty <= MAX_MIN_QTY:
        raise ItemError(f"حد الطلب عدد صحيح من 0 إلى {MAX_MIN_QTY}")
    if it.barcode and len(it.barcode) < 4:
        raise ItemError("الباركود 4 خانات على الأقل")
    clean_attrs = {}
    for f in visible_fields(con, it.kind):
        if f.key in FIXED_KEYS:
            continue
        raw = it.attrs.get(f.key, "")
        val = str(raw).strip() if raw is not None else ""
        if f.ftype == "size" and val:
            try:
                val = validate.tire_size(val)["size"]
            except validate.ValidationError as e:
                raise ItemError(str(e)) from e
        if f.ftype == "num" and val:
            val = validate.to_latin(val)
            if "," in val:
                if not _GROUPED_NUMBER.fullmatch(val):      # 62,5 is a decimal comma: never read it as 625
                    raise ItemError(f"«{f.label}» يجب أن يكون رقمًا؛ اكتب الكسر بنقطة (62.5) واستعمل الفاصلة للآلاف فقط")
                val = val.replace(",", "")
            if not _PLAIN_NUMBER.fullmatch(val):
                raise ItemError(f"«{f.label}» يجب أن يكون رقمًا")
            if val.startswith("-") and not f.key.startswith("custom_"):
                raise ItemError(f"«{f.label}» لا يكون سالبًا")
        if f.ftype == "sel" and val and val not in f.options:
            legacy = ((f.kind, f.key) == ("tire", "cat") and val == previous_category
                      and val in tire_catalog.LEGACY_CATEGORIES)
            if not legacy:
                raise ItemError(f"قيمة «{f.label}» ليست من الاختيارات")
        if f.ftype == "bool":
            val = "1" if val in ("1", "true", "True", "نعم") else ""
        if f.required and not val:
            raise ItemError(f"«{f.label}» مطلوب")
        if val:
            clean_attrs[f.key] = val
    if it.kind != "service":
        brand_field = next((f for f in fields(con, it.kind) if f.key == "brand"), None)
        if brand_field and brand_field.required and not it.brand:
            raise ItemError("الماركة مطلوبة")
    it.attrs = clean_attrs
    return it


def _save_attrs(con, item_id: int, attrs: dict, shown=None) -> None:
    """Replace the attributes of the shown fields; a field hidden by settings keeps its stored value."""
    if shown is None:
        con.execute("DELETE FROM item_attrs WHERE item_id=?", (item_id,))
    else:
        con.executemany("DELETE FROM item_attrs WHERE item_id=? AND field_key=?", [(item_id, k) for k in shown])
    con.executemany("INSERT INTO item_attrs (item_id, field_key, value) VALUES (?,?,?)",
                    [(item_id, k, v) for k, v in attrs.items()])


def _unique_errors(con, it: Item, old: Item | None = None) -> None:
    """A code/barcode twin is refused only for a value set now, so a legacy twin never blocks other edits."""
    r = con.execute("SELECT name FROM items WHERE code=? COLLATE NOCASE AND id IS NOT ?", (it.code, it.id)).fetchone()
    if r:
        raise ItemError(f"الكود مستخدم للصنف: {r[0]}")
    if it.barcode:
        r = con.execute("SELECT name FROM items WHERE barcode=? AND id IS NOT ?", (it.barcode, it.id)).fetchone()
        if r:
            raise ItemError(f"الباركود مسجّل للصنف: {r[0]}")
    # A scan looks up barcode and code together, so neither may equal the other field of another item
    r = con.execute("SELECT name FROM items WHERE barcode=? AND id IS NOT ?", (it.code, it.id)).fetchone()
    if r and (old is None or it.code != old.code):
        raise ItemError(f"الكود مطابق لباركود الصنف: {r[0]}")
    if it.barcode and (old is None or it.barcode != old.barcode):
        r = con.execute("SELECT name FROM items WHERE code=? COLLATE NOCASE AND id IS NOT ?",
                        (it.barcode, it.id)).fetchone()
        if r:
            raise ItemError(f"الباركود مطابق لكود الصنف: {r[0]}")


def _vat_change(con, by, it: Item, previous: tuple) -> tuple | None:
    """Return explicit, authorized changes only; omission preserves the old pair."""
    if it.tax_treatment is None:
        if it.tax_rate is not None:
            raise ItemError("حدد المعاملة الضريبية قبل النسبة الخاصة")
        return None
    desired = (it.tax_treatment, it.tax_rate)
    if desired == previous:
        # Includes old records with a redundant rate on a non-standard treatment.
        return None
    if by is None or not is_active_manager(con, by):
        raise ItemError("تعديل المعاملة الضريبية من صلاحية المدير فقط")
    try:
        tax.resolve_rate(it.tax_treatment, it.tax_rate, 0)
    except MoneyError as e:
        raise ItemError(str(e)) from e
    if it.tax_treatment != "standard" and it.tax_rate is not None:
        raise ItemError("النسبة الخاصة للصنف الخاضع للضريبة فقط")
    if it.tax_rate is not None and it.tax_rate > 2**63 - 1:
        raise ItemError("النسبة الخاصة أكبر من الحد المسموح")
    return desired


def create(con, by, it: Item) -> Item:
    require(con, by, "items.manage", ItemError)
    _clean(con, it)
    _unique_errors(con, it)
    with transaction(con):
        vat = _vat_change(con, by, it, ("standard", None))
        cur = con.execute(
            "INSERT INTO items (kind, code, barcode, name, name_norm, brand, model, price_retail, price_wholesale, price_super, "
            "min_qty, notes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (it.kind, it.code, it.barcode or None, it.name, norm_ar(it.name), it.brand or None, it.model or None,
             it.price_retail, it.price_wholesale, it.price_super, it.min_qty, it.notes.strip() or None))
        it.id = cur.lastrowid
        _save_attrs(con, it.id, it.attrs)
        detail = f"{it.code} · {it.name}"
        if vat is not None:
            con.execute("UPDATE items SET tax_treatment=?, tax_rate=? WHERE id=?", (*vat, it.id))
            detail += f" · ضريبة المخرجات: {vat[0]}/{vat[1]}"
        audit(con, by, "item.create", "item", it.id, detail)
    return get(con, it.id)


def update(con, by, it: Item, *, loaded_min: int | None = None) -> Item:
    """Update an item. `loaded_min` is the reorder minimum the editing screen was opened with.

    A screen that did not change the minimum never writes its old copy over a minimum approved meanwhile;
    one that did change it is refused when the stored minimum is no longer the one it started from.
    """
    require(con, by, "items.manage", ItemError)
    with transaction(con):
        # Kind and legacy category must be read under the same write lock as the update.
        old = get(con, it.id)
        if loaded_min is not None and old.min_qty != loaded_min:
            if it.min_qty == loaded_min:
                it.min_qty = old.min_qty
            else:
                raise ItemError(f"تغيّر حد الطلب من {loaded_min} إلى {old.min_qty} من جلسة أخرى؛ "
                                "أعد فتح بطاقة الصنف قبل تعديله")
        vat = _vat_change(con, by, it, (old.tax_treatment, old.tax_rate))
        _clean(con, it, old.attrs.get("cat", "") if old.kind == "tire" else "")
        _unique_errors(con, it, old)
        if old.kind != it.kind and has_documents(con, it.id):
            raise ItemError("لا يمكن تغيير نوع صنف له حركات؛ أنشئ صنفًا جديدًا")
        if ((old.price_retail, old.price_wholesale, old.price_super) != (it.price_retail, it.price_wholesale, it.price_super)):
            require(con, by, "items.prices", ItemError)
        con.execute(
            "UPDATE items SET kind=?, code=?, barcode=?, name=?, name_norm=?, brand=?, model=?, price_retail=?, price_wholesale=?, "
            "price_super=?, min_qty=?, notes=?, updated_at=strftime('%Y-%m-%d %H:%M:%S','now','localtime') WHERE id=?",
            (it.kind, it.code, it.barcode or None, it.name, norm_ar(it.name), it.brand or None, it.model or None,
             it.price_retail, it.price_wholesale, it.price_super, it.min_qty, it.notes.strip() or None, it.id))
        _save_attrs(con, it.id, it.attrs, None if old.kind != it.kind else
                    [f.key for f in visible_fields(con, it.kind) if f.key not in FIXED_KEYS])
        detail = f"{it.code}"
        if (old.price_retail, old.price_wholesale, old.price_super) != (it.price_retail, it.price_wholesale, it.price_super):
            detail += (f" · الأسعار {old.price_retail}/{old.price_wholesale}/{old.price_super} → "
                       f"{it.price_retail}/{it.price_wholesale}/{it.price_super}")
        if old.min_qty != it.min_qty:
            detail += f" · حد الطلب {old.min_qty} → {it.min_qty}"
        if vat is not None:
            con.execute("UPDATE items SET tax_treatment=?, tax_rate=? WHERE id=?", (*vat, it.id))
            detail += f" · ضريبة المخرجات: {old.tax_treatment}/{old.tax_rate} → {vat[0]}/{vat[1]}"
        audit(con, by, "item.update", "item", it.id, detail)
    return get(con, it.id)


def set_active(con, by, item_id: int, active: bool) -> None:
    require(con, by, "items.manage", ItemError)
    with transaction(con):
        con.execute("UPDATE items SET active=? WHERE id=?", (int(active), item_id))
        audit(con, by, "item.activate" if active else "item.deactivate", "item", item_id)


def has_documents(con, item_id: int) -> bool:
    if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='purchase_request_lines'").fetchone():
        if con.execute("SELECT 1 FROM purchase_request_lines WHERE item_id=? LIMIT 1", (item_id,)).fetchone():
            return True
    return con.execute("SELECT EXISTS(SELECT 1 FROM purchase_lines WHERE item_id=?) "
                       "OR EXISTS(SELECT 1 FROM stock_lots WHERE item_id=?) "
                       "OR EXISTS(SELECT 1 FROM sale_lines WHERE item_id=?) "
                       "OR EXISTS(SELECT 1 FROM rfq_lines WHERE item_id=?) "
                       "OR EXISTS(SELECT 1 FROM supplier_quote_lines WHERE offered_item_id=?)", (item_id,) * 5).fetchone()[0] == 1


def delete(con, by, item_id: int) -> None:
    require(con, by, "items.manage", ItemError)
    if has_documents(con, item_id):
        raise ItemError("للصنف حركات مسجّلة؛ أوقفه بدل حذفه")
    it = get(con, item_id)
    with transaction(con):
        con.execute("DELETE FROM item_reorder_settings WHERE item_id=?", (item_id,))   # its own supply override
        con.execute("DELETE FROM items WHERE id=?", (item_id,))
        audit(con, by, "item.delete", "item", item_id, f"{it.code} · {it.name}")


def get(con, item_id: int) -> Item:
    con.row_factory = sqlite3.Row
    r = con.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
    con.row_factory = None
    if not r:
        raise ItemError("الصنف غير موجود")
    attrs = dict(con.execute("SELECT field_key, value FROM item_attrs WHERE item_id=?", (item_id,)).fetchall())
    return Item(r["id"], r["kind"], r["code"], r["name"], r["barcode"] or "", r["brand"] or "", r["model"] or "",
                r["price_retail"], r["price_wholesale"], r["price_super"], r["min_qty"], r["notes"] or "",
                bool(r["active"]), attrs,
                r["tax_treatment"] if "tax_treatment" in r.keys() else "standard",
                r["tax_rate"] if "tax_rate" in r.keys() else None)


def by_barcode(con, code: str, *, unique: bool = False) -> Item | None:
    c = scanner_fix(code)
    rows = con.execute(
        "SELECT id FROM items WHERE active=1 AND (barcode=? OR code=? COLLATE NOCASE)",
        (c, c),
    ).fetchmany(2 if unique else 1)
    return get(con, rows[0][0]) if len(rows) == 1 else None


def brand_choices(con, kind: str, *, active_only: bool = False) -> list[str]:
    """Saved brands of a kind first, then listed brands not already saved under another spelling."""
    chosen, seen = [], set()
    saved = con.execute("SELECT DISTINCT brand FROM items WHERE kind=? AND brand IS NOT NULL AND trim(brand)<>'' "
                        "AND (?=0 OR active=1) ORDER BY brand COLLATE NOCASE", (kind, active_only))
    for (brand,) in saved:
        if (key := norm_ar(brand)) not in seen:
            seen.add(key)
            chosen.append(brand)
            seen.add(norm_ar(brand_catalog.listed_name(brand)))
    chosen += [b for b in brand_catalog.names(kind) if norm_ar(b) not in seen]
    return chosen


def country_choices(con) -> list[str]:
    """Countries to suggest: the listed ones plus any already typed on an item, once each."""
    typed = con.execute("SELECT DISTINCT value FROM item_attrs WHERE field_key IN ('origin','brand_country') "
                        "AND trim(value)<>''")
    chosen = {norm_ar(c): c for c in brand_catalog.countries()}
    for (country,) in typed:
        chosen.setdefault(norm_ar(country), country.strip())
    return sorted(chosen.values(), key=norm_ar)


def brand_history(con, kind: str, brand: str) -> tuple[str, list[str]]:
    """Saved countries of a brand: its own if all agree, manufacturing ones by use."""
    rows = con.execute(
        "SELECT a.field_key, a.value, count(*) FROM items i JOIN item_attrs a ON a.item_id = i.id "
        "WHERE i.kind=? AND i.brand=? COLLATE NOCASE AND a.field_key IN ('brand_country','origin') "
        "AND trim(a.value)<>'' GROUP BY a.field_key, a.value ORDER BY count(*) DESC, a.value",
        (kind, (brand or "").strip())).fetchall()
    countries = [value for key, value, _n in rows if key == "brand_country"]
    return (countries[0] if len(countries) == 1 else ""), [value for key, value, _n in rows if key == "origin"]


def next_seq(con, kind: str) -> int:
    return con.execute("SELECT count(*)+1 FROM items WHERE kind=?", (kind,)).fetchone()[0]


def search(con, query: str = "", kind: str | None = None, include_inactive: bool = False,
           limit: int = 300, offset: int = 0, *, only_inactive: bool = False) -> list[tuple]:
    q = (query or "").strip()
    where, params = [], []
    if only_inactive:
        where.append("i.active=0")
    elif not include_inactive:
        where.append("i.active=1")
    if kind:
        where.append("i.kind=?")
        params.append(kind)
    if q:
        lat = validate.to_latin(q).upper().replace(" ", "")
        where.append("(i.name_norm LIKE ? OR i.code LIKE ? OR i.barcode LIKE ? OR EXISTS "
                     "(SELECT 1 FROM item_attrs a WHERE a.item_id=i.id AND a.field_key IN ('size','ah') AND a.value LIKE ?))")
        params += [f"%{norm_ar(q)}%", f"%{lat}%", f"%{lat}%", f"%{lat}%"]
    sql = ("SELECT i.id, i.kind, i.code, i.name, "
           "COALESCE((SELECT value FROM item_attrs a WHERE a.item_id=i.id AND a.field_key='size'), "
           "(SELECT value || ' أمبير' FROM item_attrs a WHERE a.item_id=i.id AND a.field_key='ah'), ''), "
           "i.price_retail, i.price_wholesale, i.price_super, i.min_qty, i.active FROM items i" +
           (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY i.kind, i.name_norm LIMIT ? OFFSET ?")
    return con.execute(sql, (*params, limit, offset)).fetchall()


def rows_by_id(con, ids) -> list[tuple]:
    """Search-result rows (the shape of `search`) for the given item ids, in the given order."""
    rows = {}
    for item_id in dict.fromkeys(ids):
        found = search_row(con, item_id)
        if found is not None:
            rows[item_id] = found
    return list(rows.values())


def search_row(con, item_id: int):
    return con.execute(
        "SELECT i.id, i.kind, i.code, i.name, "
        "COALESCE((SELECT value FROM item_attrs a WHERE a.item_id=i.id AND a.field_key='size'), "
        "(SELECT value || ' أمبير' FROM item_attrs a WHERE a.item_id=i.id AND a.field_key='ah'), ''), "
        "i.price_retail, i.price_wholesale, i.price_super, i.min_qty, i.active FROM items i "
        "WHERE i.id=? AND i.active=1", (item_id,)).fetchone()


def with_marking(con, kind: str, *, size: str | None = None, ah: int | None = None) -> list[Item]:
    """Active items of a kind whose stored size (or ampere-hour) equals the marking, however it was typed.

    Legacy cards may hold "235/65 r16" or Arabic digits, which a text search for the clean marking misses,
    so the stored value is normalised here exactly as the card validator would.
    """
    field = "size" if size is not None else "ah"
    found = []
    for item_id, raw in con.execute(
            "SELECT i.id, a.value FROM items i JOIN item_attrs a ON a.item_id=i.id AND a.field_key=? "
            "WHERE i.active=1 AND i.kind=? ORDER BY i.name_norm, i.id", (field, kind)).fetchall():
        if field == "size":
            try:
                same = validate.tire_size(raw)["size"] == size
            except validate.ValidationError:
                same = False
        else:
            same = validate.same_amp_hours(raw, ah)
        if same:
            found.append(get(con, item_id))
    return found


def with_identity(con, *values: str) -> list[Item]:
    """Active items whose code or barcode is one of the values (scanner spelling and case ignored)."""
    wanted = [scanner_fix(v) for v in values if v]
    found = []
    for code in wanted:
        for (item_id,) in con.execute("SELECT id FROM items WHERE active=1 AND (barcode=? OR code=? COLLATE NOCASE) "
                                      "ORDER BY id", (code, code)):
            if item_id not in {i.id for i in found}:
                found.append(get(con, item_id))
    return found


def identities(con) -> dict:
    """Every active card's code and barcode in scanner spelling, mapped to its ("code"|"barcode", kind)."""
    found = {}
    for code, barcode, kind in con.execute("SELECT code, barcode, kind FROM items WHERE active=1"):
        for name, value in (("barcode", barcode), ("code", code)):
            if value:
                found[scanner_fix(value)] = (name, kind)
    return found


def count(con) -> int:
    return con.execute("SELECT count(*) FROM items WHERE active=1").fetchone()[0]
