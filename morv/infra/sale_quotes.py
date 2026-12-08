"""Persist commercial sale quote revisions and states without stock or accounting effects."""
from dataclasses import asdict, dataclass
from datetime import date
import hashlib
import json

from morv.core.money import MAX_MINOR
from morv.infra import sales
from morv.infra.db.connection import transaction
from morv.infra.users import audit, require


class QuoteError(ValueError):
    pass


@dataclass(frozen=True)
class QuoteLine:
    item_id: int
    qty: int
    unit_price: int
    line_discount: int = 0
    specifications: str = ""
    price_lot_id: int | None = None


@dataclass(frozen=True)
class SavedQuote:
    quote_id: int
    revision_id: int
    revision_no: int
    replayed: bool = False


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _integer(value, label, minimum=0):
    if type(value) is not int or not minimum <= value <= MAX_MINOR:
        raise QuoteError(f"{label}: عدد غير صالح")
    return value


def _text(value, label, maximum=2000):
    if not isinstance(value, str) or len(value) > maximum:
        raise QuoteError(f"{label}: نص غير صالح")
    return value.strip()


def _day(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError
        return parsed
    except (TypeError, ValueError):
        raise QuoteError("تاريخ عرض السعر غير صالح") from None


def _require_manage(con, by):
    require(con, by, "sales.quote.view", QuoteError)
    require(con, by, "sales.quote.manage", QuoteError)


def _storage_available(con):
    # Historical migration fixtures still use the quote API before migration 67.
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                       "AND name='sale_quote_storage_events'").fetchone() is not None


def _storage(con, quote_id):
    if not _storage_available(con):
        return 0, "active"
    return con.execute("SELECT id,location FROM sale_quote_storage_events WHERE quote_id=? "
                       "ORDER BY id DESC LIMIT 1", (quote_id,)).fetchone() or (0, "active")


def _require_active(con, quote_id):
    if _storage(con, quote_id)[1] != "active":
        raise QuoteError("استعد العرض قبل تعديله أو تغيير حالته")


def _has_activity(con, quote_id):
    # A draft can have a prior accepted revision or an external handoff intent.
    return bool(con.execute(
        "SELECT EXISTS (SELECT 1 FROM sale_quote_events e JOIN sale_quote_revisions r ON r.id=e.revision_id "
        "WHERE r.quote_id=?) OR EXISTS (SELECT 1 FROM audit_log a WHERE "
        "(a.action='whatsapp.contact.sale_quote' AND "
        "CASE WHEN json_valid(a.detail) THEN json_extract(a.detail,'$.document_id') END=?) OR "
        "(a.action='email.send.begin' AND a.entity='email.delivery' AND "
        "CASE WHEN json_valid(a.detail) THEN json_extract(a.detail,'$.kind') END='sale_quote' AND "
        "CASE WHEN json_valid(a.detail) THEN json_extract(a.detail,'$.reference') END "
        "GLOB printf('SQ-%06d-R*',?)))", (quote_id, quote_id, quote_id)).fetchone()[0])


def _calculation(con, by, lines, discount, basis):
    if not lines:
        raise QuoteError("أضف صنفًا واحدًا على الأقل")
    shaped = []
    for line in lines:
        if not isinstance(line, QuoteLine):
            raise QuoteError("سطر عرض غير صالح")
        _integer(line.item_id, "الصنف", 1)
        _integer(line.qty, "الكمية", 1)
        _integer(line.unit_price, "السعر", 1)
        _integer(line.line_discount, "الخصم")
        _text(line.specifications, "المواصفات")
        picks = None
        if line.price_lot_id is not None:
            _integer(line.price_lot_id, "دفعة مرجع السعر", 1)
            if not con.execute("SELECT 1 FROM stock_lots WHERE id=? AND item_id=?",
                               (line.price_lot_id, line.item_id)).fetchone():
                raise QuoteError("دفعة مرجع السعر لا تخص الصنف")
            # Pricing reference only; the sale will select and verify actual stock independently.
            picks = {line.price_lot_id: line.qty}
        shaped.append(sales.SaleLineIn(line.item_id, line.qty, line.unit_price, line.line_discount, picks))
    _integer(sum(ln.qty * ln.unit_price for ln in lines), "إجمالي العرض", 1)
    _integer(discount, "خصم العرض")
    try:
        sales._check_items(con, shaped)
        sales._check_pricing(con, by, shaped, discount)
        totals = sales.compute_sale_totals(con, shaped, discount, prices_tax_inclusive=basis)
    except sales.SaleError as error:
        raise QuoteError(str(error)) from error
    _integer(totals.total, "صافي العرض", 1)
    return totals


def preview(con, by, lines, invoice_discount=0, *, prices_tax_inclusive=None):
    _require_manage(con, by)
    return _calculation(con, by, tuple(lines), invoice_discount, prices_tax_inclusive)


def _customer(con, customer_id, name):
    if customer_id is None:
        if not name:
            raise QuoteError("اكتب اسم العميل أو اختر عميلًا مسجلًا")
        return {"name": name}
    _integer(customer_id, "العميل", 1)
    row = con.execute("SELECT name,mobile,address,tax_id FROM customers WHERE id=? AND active=1",
                      (customer_id,)).fetchone()
    if row is None:
        raise QuoteError("العميل غير موجود أو موقوف")
    if name and name != row[0]:
        raise QuoteError("تغير اسم العميل؛ أعد اختياره")
    return dict(zip(("name", "mobile", "address", "tax_id"), row, strict=True))


def _snapshots(con, lines, totals):
    snapshots = []
    for line, amounts in zip(lines, totals.lines, strict=True):
        row = con.execute("SELECT kind,code,name,brand,model FROM items WHERE id=?",
                          (line.item_id,)).fetchone()
        item = dict(zip(("kind", "code", "name", "brand", "model"), row, strict=True))
        item["attrs"] = dict(con.execute("SELECT field_key,value FROM item_attrs WHERE item_id=?",
                                         (line.item_id,)))
        if line.price_lot_id is not None:
            ref, dot = con.execute("SELECT ref_no,dot FROM stock_lots WHERE id=?",
                                   (line.price_lot_id,)).fetchone()
            item["price_reference"] = {"ref": ref, "dot": dot}
        snapshots.append({"input": asdict(line), "item": item, "amounts": asdict(amounts)})
    return snapshots


def save_quote(con, by, *, request_key, issued, expires, lines, expected_totals,
               customer_id=None, customer_name="", invoice_discount=0, prices_tax_inclusive=None,
               notes="", quote_id=None, expected_revision=None, reason=""):
    _require_manage(con, by)
    key = _text(request_key, "مفتاح الطلب", 200)
    if len(key) < 8:
        raise QuoteError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    if _day(issued) > date.today() or _day(expires) < _day(issued):
        raise QuoteError("تحقق من تاريخ إصدار العرض وانتهاء صلاحيته")
    if quote_id is not None:
        _integer(quote_id, "العرض", 1)
        _integer(expected_revision, "الإصدار المتوقع", 1)
    elif expected_revision is not None:
        raise QuoteError("الإصدار المتوقع يحتاج عرضًا محفوظًا")
    name = _text(customer_name, "اسم العميل", 200)
    notes = _text(notes, "الملاحظات")
    reason = _text(reason, "سبب التعديل")
    if quote_id is not None and not reason:
        raise QuoteError("اكتب سبب تعديل العرض")
    lines = tuple(lines)
    if not isinstance(expected_totals, sales.SaleTotals) or any(not isinstance(ln, QuoteLine) for ln in lines):
        raise QuoteError("راجع إجمالي العرض قبل الحفظ")
    payload = (quote_id, expected_revision, issued, expires, customer_id, name,
               [asdict(ln) for ln in lines], invoice_discount, prices_tax_inclusive,
               notes, reason, asdict(expected_totals))
    digest = hashlib.sha256(_json(payload).encode()).hexdigest()
    with transaction(con):
        _require_manage(con, by)
        old = con.execute("SELECT quote_id,id,revision_no,payload_hash FROM sale_quote_revisions "
                          "WHERE request_key=?", (key,)).fetchone()
        if old:
            if old[3] != digest:
                raise QuoteError("مفتاح الطلب سبق استخدامه بمحتوى مختلف")
            return SavedQuote(*old[:3], replayed=True)
        if _day(expires) < date.today():
            raise QuoteError("لا تحفظ عرضًا جديدًا منتهي الصلاحية")
        totals = _calculation(con, by, lines, invoice_discount, prices_tax_inclusive)
        if totals != expected_totals:
            raise QuoteError("تغير حساب العرض؛ راجع الإجمالي قبل الحفظ")
        customer = _customer(con, customer_id, name)
        snapshots = _snapshots(con, lines, totals)
        if quote_id is None:
            quote_id = con.execute("INSERT INTO sale_quotes(user_id) VALUES(?)", (by.id,)).lastrowid
            revision = 1
        else:
            _require_active(con, quote_id)
            previous = con.execute("SELECT id,revision_no FROM sale_quote_revisions WHERE quote_id=? "
                                   "ORDER BY revision_no DESC LIMIT 1", (quote_id,)).fetchone()
            if previous is None or previous[0] != expected_revision:
                raise QuoteError("تغير إصدار العرض؛ أعد تحميله")
            if _recorded_state(con, previous[0]) == "cancelled":
                raise QuoteError("العرض ملغى؛ أنشئ عرضًا جديدًا")
            revision = previous[1] + 1
        amounts = dict(asdict(totals), invoice_discount=invoice_discount,
                       total=totals.total, tax_total=totals.tax_total)
        revision_id = con.execute(
            "INSERT INTO sale_quote_revisions(quote_id,revision_no,request_key,payload_hash,issued,expires,"
            "customer_id,customer_snapshot,lines_snapshot,totals_snapshot,total,notes,reason,user_id) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (quote_id, revision, key, digest, issued, expires, customer_id, _json(customer),
             _json(snapshots), _json(amounts), totals.total, notes, reason, by.id)).lastrowid
        audit(con, by, "sale.quote.save", "sale_quote", quote_id, _json({"revision": revision, "reason": reason}))
        return SavedQuote(quote_id, revision_id, revision)


def get_quote(con, by, quote_id, *, revision_id=None):
    require(con, by, "sales.quote.view", QuoteError)
    _integer(quote_id, "العرض", 1)
    if revision_id is not None:
        _integer(revision_id, "الإصدار", 1)
    row = con.execute("SELECT id,revision_no,issued,expires,customer_id,customer_snapshot,lines_snapshot,"
                      "totals_snapshot,notes,reason FROM sale_quote_revisions WHERE quote_id=? "
                      "AND (? IS NULL OR id=?) ORDER BY revision_no DESC LIMIT 1",
                      (quote_id, revision_id, revision_id)).fetchone()
    if row is None:
        raise QuoteError("إصدار العرض غير موجود")
    state = _recorded_state(con, row[0])
    expired = row[3] < date.today().isoformat()
    storage_event_id, location = _storage(con, quote_id)
    return dict(quote_id=quote_id, number=f"SQ-{quote_id:06d}", revision_id=row[0], revision_no=row[1],
                issued=row[2], expires=row[3], customer_id=row[4], customer=json.loads(row[5]),
                lines=json.loads(row[6]), totals=json.loads(row[7]), notes=row[8], reason=row[9],
                expired=expired, recorded_state=state, state=_effective_state(state, expired),
                location=location, storage_event_id=storage_event_id)


def list_quotes(con, by, *, query="", state="all", location="active", limit=300, offset=0):
    require(con, by, "sales.quote.view", QuoteError)
    query = _text(query, "البحث", 200).lower()
    _integer(limit, "عدد العروض", 1)
    _integer(offset, "موضع الصفحة")
    if state not in ("all", "draft", "sent", "accepted", "rejected", "cancelled", "expired"):
        raise QuoteError("حالة العرض غير معروفة")
    if location not in ("active", "archive", "trash"):
        raise QuoteError("موضع العرض غير معروف")
    storage = ("coalesce((SELECT se.location FROM sale_quote_storage_events se "
               "WHERE se.quote_id=q.quote_id ORDER BY se.id DESC LIMIT 1),'active')"
               if _storage_available(con) else "'active'")
    return con.execute(
        "WITH latest AS (SELECT q.*, " + storage + " AS location, "
        "coalesce((SELECT e.state FROM sale_quote_events e "
        "WHERE e.revision_id=q.id ORDER BY e.id DESC LIMIT 1),'draft') AS recorded_state "
        "FROM sale_quote_revisions q WHERE q.revision_no=(SELECT max(r.revision_no) "
        "FROM sale_quote_revisions r WHERE r.quote_id=q.quote_id)), "
        "statuses AS (SELECT *,CASE WHEN expires<? AND recorded_state IN ('draft','sent','accepted') "
        "THEN 'expired' ELSE recorded_state END AS effective_state FROM latest) "
        "SELECT q.quote_id,printf('SQ-%06d',q.quote_id),json_extract(q.customer_snapshot,'$.name'),"
        "q.issued,q.expires,q.total,q.id,q.revision_no,q.effective_state FROM statuses q "
        "WHERE q.location=? AND (?='all' OR q.effective_state=?) "
        "AND (instr(lower(printf('SQ-%06d',q.quote_id)),?)>0 "
        "OR instr(lower(json_extract(q.customer_snapshot,'$.name')),?)>0) "
        "ORDER BY q.quote_id DESC LIMIT ? OFFSET ?",
        (date.today().isoformat(), location, state, state, query, query, min(limit, 300), offset)).fetchall()


def _recorded_state(con, revision_id):
    row = con.execute("SELECT state FROM sale_quote_events WHERE revision_id=? ORDER BY id DESC LIMIT 1",
                      (revision_id,)).fetchone()
    return row[0] if row else "draft"


def _effective_state(state, expired):
    return "expired" if expired and state in ("draft", "sent", "accepted") else state


_TRANSITIONS = {
    "draft": ("sent", "accepted", "rejected", "cancelled"),
    "sent": ("accepted", "rejected", "cancelled"),
    "accepted": ("cancelled",), "rejected": ("cancelled",), "expired": ("cancelled",),
    "cancelled": (),
}


def allowed_states(state):
    return _TRANSITIONS[state]


def set_state(con, by, *, quote_id, expected_revision, request_key, state, reason="", expected_state=None):
    _require_manage(con, by)
    if state not in ("sent", "accepted", "rejected", "cancelled"):
        raise QuoteError("حالة العرض غير معروفة")
    if state == "cancelled":
        require(con, by, "sales.quote.cancel", QuoteError)
    _integer(quote_id, "العرض", 1)
    _integer(expected_revision, "الإصدار المتوقع", 1)
    key = _text(request_key, "مفتاح الطلب", 200)
    reason = _text(reason, "سبب تغيير الحالة")
    if len(key) < 8 or not reason:
        raise QuoteError("مفتاح الطلب وسبب تغيير الحالة مطلوبان")
    with transaction(con):
        _require_manage(con, by)
        if state == "cancelled":
            require(con, by, "sales.quote.cancel", QuoteError)
        old = con.execute("SELECT e.id,r.quote_id,e.revision_id,e.state,e.reason FROM sale_quote_events e "
                          "JOIN sale_quote_revisions r ON r.id=e.revision_id WHERE e.request_key=?",
                          (key,)).fetchone()
        if old:
            if old[1:] != (quote_id, expected_revision, state, reason):
                raise QuoteError("مفتاح الطلب سبق استخدامه بمحتوى مختلف")
            return old[0]
        _require_active(con, quote_id)
        row = con.execute("SELECT id,expires FROM sale_quote_revisions WHERE quote_id=? "
                          "ORDER BY revision_no DESC LIMIT 1", (quote_id,)).fetchone()
        if row is None or row[0] != expected_revision:
            raise QuoteError("تغير إصدار العرض؛ أعد تحميله")
        current = _recorded_state(con, row[0])
        effective = _effective_state(current, row[1] < date.today().isoformat())
        if expected_state is not None and effective != expected_state:
            raise QuoteError("تغيرت حالة العرض؛ أعد تحميله")
        if state != "cancelled" and row[1] < date.today().isoformat():
            raise QuoteError("العرض منتهي الصلاحية؛ أنشئ إصدارًا جديدًا")
        if state not in allowed_states(effective):
            raise QuoteError("لا يمكن تغيير حالة العرض بهذه الطريقة")
        event_id = con.execute("INSERT INTO sale_quote_events(revision_id,request_key,state,reason,user_id) "
                               "VALUES(?,?,?,?,?)", (row[0], key, state, reason, by.id)).lastrowid
        audit(con, by, "sale.quote." + state, "sale_quote", quote_id,
              _json({"revision_id": row[0], "reason": reason}))
        return event_id


_STORAGE_PERMISSIONS = {"archive": "sales.quote.archive", "trash": "sales.quote.delete",
                        "active": "sales.quote.restore"}


def _require_storage(con, by, location):
    _require_manage(con, by)
    require(con, by, _STORAGE_PERMISSIONS[location], QuoteError)


def storage_actions(con, by, quote_id):
    quote = get_quote(con, by, quote_id)
    if quote["location"] != "active":
        return ("active",)
    if quote["state"] in ("rejected", "expired", "cancelled"):
        return ("archive",)
    if quote["state"] == "draft" and not _has_activity(con, quote_id):
        return ("trash",)
    return ()


def move_quote(con, by, *, quote_id, expected_revision, expected_state, expected_storage_event,
               request_key, location, reason):
    if location not in _STORAGE_PERMISSIONS:
        raise QuoteError("موضع العرض غير معروف")
    _require_storage(con, by, location)
    _integer(quote_id, "العرض", 1)
    _integer(expected_revision, "الإصدار المتوقع", 1)
    _integer(expected_storage_event, "حدث نقل العرض المتوقع")
    if expected_state not in _TRANSITIONS:
        raise QuoteError("حالة العرض غير معروفة")
    key = _text(request_key, "مفتاح الطلب", 200)
    reason = _text(reason, "سبب نقل العرض")
    if len(key) < 8 or not reason:
        raise QuoteError("مفتاح الطلب وسبب نقل العرض مطلوبان")
    digest = hashlib.sha256(_json((by.id, quote_id, expected_revision, expected_state,
                                   expected_storage_event, location, reason)).encode()).hexdigest()
    with transaction(con):
        _require_storage(con, by, location)
        old = con.execute("SELECT id,payload_hash FROM sale_quote_storage_events WHERE request_key=?",
                          (key,)).fetchone()
        if old:
            if old[1] != digest:
                raise QuoteError("مفتاح الطلب سبق استخدامه بمحتوى مختلف")
            return old[0]
        quote = get_quote(con, by, quote_id)
        if (quote["revision_id"], quote["state"], quote["storage_event_id"]) != (
                expected_revision, expected_state, expected_storage_event):
            raise QuoteError("تغير العرض؛ أعد تحميله")
        if location not in storage_actions(con, by, quote_id):
            raise QuoteError("لا يمكن نقل العرض بهذه الطريقة؛ راجع حالته وسجل تداوله")
        event = con.execute(
            "INSERT INTO sale_quote_storage_events(quote_id,revision_id,previous_event_id,previous_location,"
            "location,expected_state,request_key,payload_hash,reason,user_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (quote_id, expected_revision, expected_storage_event, quote["location"], location,
             expected_state, key, digest, reason, by.id)).lastrowid
        audit(con, by, "sale.quote.archive" if location == "archive" else
              "sale.quote.trash" if location == "trash" else "sale.quote.restore", "sale_quote", quote_id,
              _json({"revision_id": expected_revision, "reason": reason, "storage_event_id": event}))
        return event


def storage_history(con, by, quote_id):
    require(con, by, "sales.quote.view", QuoteError)
    _integer(quote_id, "العرض", 1)
    return con.execute("SELECT id,revision_id,previous_location,location,reason,user_id,created_at "
                       "FROM sale_quote_storage_events WHERE quote_id=? ORDER BY id", (quote_id,)).fetchall()


def history(con, by, quote_id):
    require(con, by, "sales.quote.view", QuoteError)
    _integer(quote_id, "العرض", 1)
    return con.execute(
        "SELECT r.id,r.revision_no,r.issued,r.expires,r.total,r.reason,"
        "coalesce((SELECT e.state FROM sale_quote_events e WHERE e.revision_id=r.id "
        "ORDER BY e.id DESC LIMIT 1),'draft') FROM sale_quote_revisions r "
        "WHERE r.quote_id=? ORDER BY r.revision_no DESC", (quote_id,)).fetchall()


def state_history(con, by, quote_id, revision_id):
    require(con, by, "sales.quote.view", QuoteError)
    _integer(quote_id, "العرض", 1)
    _integer(revision_id, "الإصدار", 1)
    return con.execute("SELECT e.state,e.reason,e.user_id,e.created_at FROM sale_quote_events e "
                       "JOIN sale_quote_revisions r ON r.id=e.revision_id "
                       "WHERE r.quote_id=? AND r.id=? ORDER BY e.id",
                       (quote_id, revision_id)).fetchall()
