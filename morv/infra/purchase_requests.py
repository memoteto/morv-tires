"""Persist simple purchase needs as sealed, nonfinancial document revisions."""
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date
import hashlib
import json

from morv.core.text import norm_ar
from morv.infra import inventory_report, users
from morv.infra.db.connection import read_snapshot, transaction
from morv.infra import item_kind_sql

VIEW = "purchases.requests.view"
MANAGE = "purchases.requests.manage"
MAX_QTY = 2147483647


class RequestError(ValueError):
    pass


@dataclass(frozen=True)
class Line:
    item_id: int
    code: str
    name: str
    qty: int


@dataclass(frozen=True)
class Request:
    id: int
    revision_id: int
    revision_no: int
    day: str
    supplier_id: int | None
    supplier_name: str
    notes: str
    lines: tuple[Line, ...]

    @property
    def number(self):
        return f"PR-{self.id:06d}"


def _id(value):
    if type(value) is not int or value <= 0:
        raise RequestError("هوية السجل غير صالحة")
    return value


def _text(value, maximum):
    if not isinstance(value, str) or len(value) > maximum:
        raise RequestError("النص المدخل غير صالح أو طويل جدًا")
    return value.strip()


def _day(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value or parsed > date.today():
            raise ValueError
    except (ValueError, TypeError):
        raise RequestError("تاريخ طلب الشراء غير صالح") from None
    return value


def needs(con, by, item_id=None):
    users.require(con, by, VIEW, RequestError)
    if item_id is not None:
        _id(item_id)
    return inventory_report.reorder_items(con, item_id)


@dataclass(frozen=True)
class OpenNeed:
    """An earlier request that already lists the item; whether it was ever carried out is not recorded."""
    number: str
    day: str
    qty: int
    supplier: str


def earlier_requests(con, by, item_ids, exclude_request_id=None) -> dict:
    """Item id -> earlier requests listing it, newest first; only each request's last sealed revision counts.

    The result is a warning only: it never reduces a need and never blocks saving.
    """
    users.require(con, by, VIEW, RequestError)
    wanted = {_id(i) for i in item_ids}
    if not wanted:
        return {}
    marks = ",".join("?" * len(wanted))
    rows = con.execute(
        f"SELECT l.item_id, r.request_id, r.request_date, l.qty, r.supplier_name "
        f"FROM purchase_request_lines l JOIN purchase_request_revisions r ON r.id = l.revision_id "
        f"WHERE r.sealed = 1 AND l.item_id IN ({marks}) AND r.revision_no = ("
        f"SELECT max(v.revision_no) FROM purchase_request_revisions v WHERE v.request_id = r.request_id AND v.sealed = 1) "
        f"AND r.request_id IS NOT ? ORDER BY r.request_date DESC, r.request_id DESC",
        (*sorted(wanted), exclude_request_id)).fetchall()
    found: dict = {}
    for item_id, request_id, day, qty, supplier in rows:
        found.setdefault(item_id, []).append(OpenNeed(f"PR-{request_id:06d}", day, qty, supplier))
    return found


def _current(con, request_id):
    return con.execute(
        "SELECT id,revision_no,request_date,supplier_id,supplier_name,notes FROM purchase_request_revisions "
        "WHERE request_id=? AND sealed=1 ORDER BY revision_no DESC LIMIT 1", (request_id,)).fetchone()


def _get(con, request_id):
    row = _current(con, request_id)
    if row is None:
        raise RequestError("طلب الشراء غير موجود")
    lines = tuple(Line(*line) for line in con.execute(
        "SELECT item_id,item_code,item_name,qty FROM purchase_request_lines WHERE revision_id=? ORDER BY line_no",
        (row[0],)))
    return Request(request_id, *row, lines)


def get(con, by, request_id):
    _id(request_id)
    with nullcontext() if con.in_transaction else read_snapshot(con):
        users.require(con, by, VIEW, RequestError)
        return _get(con, request_id)


def save(con, by, *, request_key, day, lines, supplier_id=None, supplier_name="", notes="",
         request_id=None, expected_revision=None):
    key = _text(request_key, 200)
    if len(key) < 8:
        raise RequestError("مفتاح الحفظ غير صالح")
    _day(day)
    name, notes = _text(supplier_name, 200), _text(notes, 2000)
    if supplier_id is not None:
        _id(supplier_id)
    if request_id is not None:
        _id(request_id)
        _id(expected_revision)
    elif expected_revision is not None:
        raise RequestError("إصدار الطلب غير صالح")
    entries = tuple(lines)
    seen = set()
    if not entries:
        raise RequestError("حدد صنفًا واحدًا على الأقل")
    for item_id, qty in entries:
        _id(item_id)
        if item_id in seen or type(qty) is not int or not 1 <= qty <= MAX_QTY:
            raise RequestError("الصنف مكرر أو الكمية المطلوبة غير صالحة")
        seen.add(item_id)
    digest = hashlib.sha256(json.dumps(
        (request_id, expected_revision, day, supplier_id, name, notes, entries),
        ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    with transaction(con):
        users.require(con, by, VIEW, RequestError)
        users.require(con, by, MANAGE, RequestError)
        old = con.execute("SELECT request_id,payload_hash FROM purchase_request_revisions WHERE request_key=?",
                          (key,)).fetchone()
        if old is not None:
            if old[1] != digest:
                raise RequestError("مفتاح الحفظ سبق استخدامه بمحتوى مختلف")
            return old[0]
        if supplier_id is not None:
            supplier = con.execute("SELECT name FROM suppliers WHERE id=? AND active=1", (supplier_id,)).fetchone()
            if supplier is None or (name and name != supplier[0]):
                raise RequestError("تغير المورد أو لم يعد نشطًا؛ أعد اختياره")
            name = supplier[0]
        snapshots = []
        for item_id, qty in entries:
            item = con.execute(f"SELECT code,name FROM items WHERE id=? AND active=1 AND kind IN {item_kind_sql.in_list()}",
                               (item_id,)).fetchone()
            if item is None:
                raise RequestError("اختر أصنافًا مخزنية نشطة فقط")
            snapshots.append((item_id, *item, qty))
        if request_id is None:
            request_id = con.execute("INSERT INTO purchase_requests(user_id) VALUES(?)", (by.id,)).lastrowid
            version = 1
        else:
            previous = _current(con, request_id)
            if previous is None or previous[0] != expected_revision:
                raise RequestError("تغير الطلب؛ أعد فتحه قبل الحفظ")
            version = previous[1] + 1
        revision = con.execute(
            "INSERT INTO purchase_request_revisions(request_id,revision_no,request_key,payload_hash,"
            "request_date,supplier_id,supplier_name,notes,user_id) VALUES(?,?,?,?,?,?,?,?,?)",
            (request_id, version, key, digest, day, supplier_id, name, notes, by.id)).lastrowid
        con.executemany(
            "INSERT INTO purchase_request_lines(revision_id,line_no,item_id,item_code,item_name,qty) VALUES(?,?,?,?,?,?)",
            ((revision, i, *line) for i, line in enumerate(snapshots, 1)))
        con.execute("UPDATE purchase_request_revisions SET sealed=1 WHERE id=?", (revision,))
        users.audit(con, by, "purchase.request.save", "purchase_request", request_id, f"PR-{request_id:06d}")
        return request_id


def list_requests(con, by, query="", offset=0, limit=300):
    users.require(con, by, VIEW, RequestError)
    q = "%" + query.strip() + "%"
    return con.execute(
        "SELECT r.request_id,printf('PR-%06d',r.request_id),r.request_date,r.supplier_name,"
        "(SELECT count(*) FROM purchase_request_lines l WHERE l.revision_id=r.id) "
        "FROM purchase_request_revisions r WHERE r.sealed=1 AND r.revision_no=("
        "SELECT max(v.revision_no) FROM purchase_request_revisions v WHERE v.request_id=r.request_id AND v.sealed=1) "
        "AND (printf('PR-%06d',r.request_id) LIKE ? OR r.supplier_name LIKE ? OR r.request_date LIKE ?) "
        "ORDER BY r.request_id DESC LIMIT ? OFFSET ?", (q, q, q, limit, offset)).fetchall()


def recipients(con, request):
    if request.supplier_id is not None:
        return con.execute("SELECT id,name FROM suppliers WHERE active=1 AND id=?", (request.supplier_id,)).fetchall()
    if request.supplier_name:
        return con.execute("SELECT id,name FROM suppliers WHERE active=1 AND name_norm=? ORDER BY id",
                           (norm_ar(request.supplier_name),)).fetchall()
    return con.execute("SELECT id,name FROM suppliers WHERE active=1 ORDER BY name_norm,id").fetchall()


def recipient_name(con, request, supplier_id):
    _id(supplier_id)
    for identity, name in recipients(con, request):
        if identity == supplier_id:
            return name
    raise RequestError("المستلم لا يطابق المورد المحدد أو لم يعد نشطًا")
