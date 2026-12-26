"""Persist non-posting RFQ revisions and supplier quote snapshots with replay and permission checks."""
from dataclasses import asdict, dataclass, replace
import hashlib
import json

from morv.core.rfq import (QuoteLine, QuoteTerms, RequestLine, RfqError, decode_line, decode_terms,
                           encode, integer, period, quote_line_payload, text)
from morv.core import item_kinds
from morv.infra.db.connection import transaction
from morv.infra.users import audit, has_permission


@dataclass(frozen=True)
class Saved:
    request_id: int | None
    revision_id: int
    revision_no: int
    replayed: bool = False
    offer_id: int | None = None


def _require(con, by, perm):
    if by is None or not has_permission(con, by, perm):
        raise RfqError("لا تملك صلاحية طلبات عروض الأسعار المطلوبة")


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _hash(*parts):
    return hashlib.sha256(_json(parts).encode()).hexdigest()


def _key(value):
    value = text(value, "مفتاح الطلب", required=True, maximum=200)
    if len(value) < 8:
        raise RfqError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    return value


def _replay(con, table, key, digest):
    row = con.execute(f"SELECT id, payload_hash FROM {table} WHERE request_key=?", (key,)).fetchone()
    if row and row[1] != digest:
        raise RfqError("مفتاح الطلب سبق استخدامه بمحتوى مختلف")
    return row[0] if row else None


def _items(con, ids):
    result = {}
    ids = sorted(set(ids))
    for start in range(0, len(ids), 500):
        subset = ids[start:start + 500]
        placeholders = ",".join("?" for _ in subset)
        for r in con.execute(f"SELECT id,kind,code,name,brand,model,active FROM items WHERE id IN ({placeholders})", subset):
            if not r[6] or r[1] not in item_kinds.STOCKED:
                raise RfqError("اختر أصنافًا مخزنية نشطة فقط")
            result[r[0]] = dict(zip(("id", "kind", "code", "name", "brand", "model"), r[:6], strict=True))
            result[r[0]]["attrs"] = {}
        for item_id, key, value in con.execute(
                f"SELECT item_id,field_key,value FROM item_attrs WHERE item_id IN ({placeholders})", subset):
            result[item_id]["attrs"][key] = value
    if set(result) != set(ids):
        raise RfqError("صنف غير موجود")
    return result


def _request_data(issued, expires, lines, supplier_ids, notes):
    period(issued, expires)
    if not lines or not supplier_ids:
        raise RfqError("اختر صنفًا وموردًا واحدًا على الأقل")
    for line in lines:
        line.validate()
    if len({ln.key for ln in lines}) != len(lines):
        raise RfqError("هوية سطر الطلب مكررة")
    for sid in supplier_ids:
        integer(sid, "المورد", 1)
    if len(set(supplier_ids)) != len(supplier_ids):
        raise RfqError("مورد مدعو مكرر")
    return text(notes, "ملاحظات الطلب")


def _append_request(con, by, request_id, number, key, digest, issued, expires, lines, supplier_ids,
                    notes, reason, state, snapshots):
    revision_id = con.execute(
        "INSERT INTO rfq_revisions(request_id,revision_no,request_key,payload_hash,request_date,expires_on,"
        "notes,reason,state,user_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (request_id, number, key, digest, issued, expires, notes, reason, state, by.id)).lastrowid
    for line in lines:
        if line.minimum_year is not None and not item_kinds.BY_KEY[snapshots[line.item_id]["kind"]].allows_dot:
            raise RfqError("سنة التصنيع الدنيا لا تنطبق على هذا النوع")
    for index, line in enumerate(lines, 1):
        con.execute("INSERT INTO rfq_lines(revision_id,line_no,line_key,item_id,qty,minimum_year,notes,item_snapshot) "
                    "VALUES(?,?,?,?,?,?,?,?)", (revision_id, index, line.key, line.item_id, line.qty,
                                               line.minimum_year, line.notes, _json(snapshots[line.item_id])))
    for sid in sorted(supplier_ids):
        con.execute("INSERT INTO rfq_invites VALUES(?,?)", (revision_id, sid))
    con.execute("UPDATE rfq_revisions SET sealed=1 WHERE id=?", (revision_id,))
    con.execute("UPDATE rfq_requests SET current_revision_id=? WHERE id=?", (revision_id, request_id))
    audit(con, by, f"rfq.{state}", "rfq_request", request_id, _json(dict(revision=number, reason=reason)))
    return Saved(request_id, revision_id, number)


def save_request(con, by, *, request_key, issued, expires, lines: tuple[RequestLine, ...],
                 supplier_ids: tuple[int, ...], notes="", request_id=None, expected_revision=None, reason=""):
    _require(con, by, "purchases.rfq.manage")
    key = _key(request_key)
    notes = _request_data(issued, expires, lines, supplier_ids, notes)
    reason = text(reason, "سبب التعديل")
    if request_id is not None:
        integer(request_id, "الطلب", 1)
        integer(expected_revision, "الإصدار المتوقع", 1)
        if len(reason) < 3:
            raise RfqError("اكتب سبب تعديل الطلب")
    digest = _hash(request_id, expected_revision, issued, expires, [asdict(x) for x in lines],
                   sorted(supplier_ids), notes, reason)
    with transaction(con):
        old = _replay(con, "rfq_revisions", key, digest)
        if old:
            row = con.execute("SELECT request_id,revision_no FROM rfq_revisions WHERE id=?", (old,)).fetchone()
            return Saved(row[0], old, row[1], True)
        snapshots = _items(con, [ln.item_id for ln in lines])
        for sid in supplier_ids:
            if con.execute("SELECT active FROM suppliers WHERE id=?", (sid,)).fetchone() != (1,):
                raise RfqError("مورد غير موجود أو موقوف")
        if request_id is None:
            request_id = con.execute("SELECT coalesce(max(id),0)+1 FROM rfq_requests").fetchone()[0]
            con.execute("INSERT INTO rfq_requests(id,number,request_key,payload_hash,user_id) VALUES(?,?,?,?,?)",
                        (request_id, f"RFQ-{request_id:06d}", key, digest, by.id))
            number = 1
        else:
            previous = _current(con, request_id)
            if previous[0] != expected_revision or previous[2] != "open":
                raise RfqError("تغير إصدار الطلب أو ألغي؛ أعد تحميله")
            _no_effective_award(con, request_id)
            number = previous[1] + 1
        return _append_request(con, by, request_id, number, key, digest, issued, expires,
                               lines, supplier_ids, notes, reason, "open", snapshots)


def _current(con, request_id):
    row = con.execute("SELECT r.id,r.revision_no,r.state FROM rfq_requests q JOIN rfq_revisions r "
                      "ON r.id=q.current_revision_id WHERE q.id=?", (request_id,)).fetchone()
    if row is None:
        raise RfqError("الطلب غير موجود")
    return row


def _no_effective_award(con, request_id):
    if con.execute("SELECT 1 FROM rfq_award_balances WHERE request_id=? AND qty>cancelled+received", (request_id,)).fetchone():
        raise RfqError("يوجد اعتماد ساري لهذا الطلب؛ ألغه قبل التعديل أو الإلغاء")


def get_request(con, by, request_id, *, revision_id=None):
    _require(con, by, "purchases.rfq.view")
    integer(request_id, "الطلب", 1)
    if revision_id is not None:
        integer(revision_id, "إصدار الطلب", 1)
    revision_id = _current(con, request_id)[0] if revision_id is None else revision_id
    row = con.execute("SELECT id,revision_no,request_date,expires_on,notes,reason,state,"
                      "(SELECT number FROM rfq_requests WHERE id=rfq_revisions.request_id) FROM rfq_revisions "
                      "WHERE id=? AND request_id=? AND sealed=1", (revision_id, request_id)).fetchone()
    if row is None:
        raise RfqError("إصدار الطلب غير موجود")
    lines = [dict(id=r[0], key=r[1], item_id=r[2], qty=r[3], minimum_year=r[4], notes=r[5],
                  item_snapshot=json.loads(r[6])) for r in con.execute(
        "SELECT id,line_key,item_id,qty,minimum_year,notes,item_snapshot FROM rfq_lines "
        "WHERE revision_id=? ORDER BY line_no", (revision_id,))]
    return dict(request_id=request_id, number=row[7], revision_id=row[0], revision_no=row[1], issued=row[2],
                expires=row[3], notes=row[4], reason=row[5], state=row[6], lines=lines,
                supplier_ids=[r[0] for r in con.execute(
                    "SELECT supplier_id FROM rfq_invites WHERE revision_id=? ORDER BY supplier_id", (revision_id,))])


def cancel_request(con, by, *, request_id, expected_revision, request_key, reason):
    _require(con, by, "purchases.rfq.cancel")
    integer(request_id, "الطلب", 1)
    integer(expected_revision, "الإصدار المتوقع", 1)
    key = _key(request_key)
    reason = text(reason, "سبب الإلغاء", required=True)
    if len(reason) < 3:
        raise RfqError("اكتب سبب الإلغاء")
    digest = _hash("cancel", request_id, expected_revision, reason)
    with transaction(con):
        old = _replay(con, "rfq_revisions", key, digest)
        if old:
            row = con.execute("SELECT revision_no FROM rfq_revisions WHERE id=?", (old,)).fetchone()
            return Saved(request_id, old, row[0], True)
        previous = _current(con, request_id)
        if previous[0] != expected_revision or previous[2] != "open":
            raise RfqError("تغير إصدار الطلب أو ألغي")
        _no_effective_award(con, request_id)
        # Cancellation copies the saved snapshot, even when a master record was later deactivated.
        row = con.execute("SELECT request_date,expires_on,notes FROM rfq_revisions WHERE id=?", (previous[0],)).fetchone()
        raw = con.execute("SELECT line_key,item_id,qty,minimum_year,notes,item_snapshot FROM rfq_lines "
                          "WHERE revision_id=? ORDER BY line_no", (previous[0],)).fetchall()
        lines = tuple(RequestLine(*r[:5]) for r in raw)
        snapshots = {r[1]: json.loads(r[5]) for r in raw}
        suppliers = [r[0] for r in con.execute("SELECT supplier_id FROM rfq_invites WHERE revision_id=?", (previous[0],))]
        return _append_request(con, by, request_id, previous[1] + 1, key, digest, *row[:2], lines,
                               suppliers, row[2], reason, "cancelled", snapshots)


class QuoteRevisionReasonRequired(RfqError):
    pass


def _incoming_revision_requires_reason(con, offer_id, previous_id):
    return con.execute(
        "SELECT 1 FROM supplier_quote_revisions q WHERE q.id=? AND (q.state='withdrawn' OR EXISTS("
        "SELECT 1 FROM supplier_quote_revisions h JOIN supplier_quote_lines l ON l.quote_revision_id=h.id "
        "JOIN rfq_award_lines a ON a.quote_line_id=l.id JOIN rfq_awards w ON w.id=a.award_id "
        "WHERE h.quote_id=? AND w.sealed=1))", (previous_id, offer_id)).fetchone() is not None


def save_quote(con, by, *, request_key, rfq_revision_id, supplier_id, reference, issued, expires,
               terms: QuoteTerms, lines: tuple[QuoteLine, ...], expected_quote=None, reason="",
               offer_id=None, independence_reference=None, availability_updates=()):
    _require(con, by, "purchases.rfq.quotes")
    key = _key(request_key)
    if rfq_revision_id is not None:
        integer(rfq_revision_id, "إصدار الطلب", 1)
    if offer_id is not None:
        integer(offer_id, "هوية العرض", 1)
    integer(supplier_id, "المورد", 1)
    if expected_quote is not None:
        integer(expected_quote, "إصدار العرض المتوقع", 1)
    period(issued, expires)
    terms.validate()
    reference = text(reference, "رقم عرض المورد", maximum=200)
    reason = text(reason, "سبب إصدار العرض")
    if not lines:
        raise RfqError("العرض بلا أسطر")
    for line in lines:
        line.validate()
    if rfq_revision_id is not None and any(not line.quantity_known for line in lines):
        raise RfqError("الكمية غير المحددة تخص عروض الموردين المستقلة فقط")
    integer(sum(sum(q * p for q, p in ln.parts(ln.available_qty)) for ln in lines
                if ln.unit_price is not None and ln.available_qty), "قيمة أسطر العرض")
    if len({(ln.request_line_id, ln.lot_key) for ln in lines}) != len(lines):
        raise RfqError("دفعة عرض مكررة")
    digest = _hash(rfq_revision_id, supplier_id, reference, issued, expires, asdict(terms),
                   [quote_line_payload(x) for x in lines], expected_quote, reason)
    if rfq_revision_id is None:
        digest = _hash('incoming', supplier_id, reference, issued, expires, asdict(terms),
                       [quote_line_payload(x) for x in lines], expected_quote, reason, offer_id, independence_reference)
        if any(ln.request_line_id is not None or ln.offered_item_id is None for ln in lines):
            raise RfqError('العرض المستقل يحتاج أصنافًا فعلية دون أسطر طلب مصطنع')
    elif offer_id is not None or independence_reference is not None:
        raise RfqError('استخدم مسار هوية العرض المستقل دون تغيير ربط الطلب')
    availability_updates = tuple(sorted((integer(lot, 'دفعة العرض', 1), tuple(token),
                                         integer(qty, 'الكمية المؤكدة'))
                                        for lot, token, qty in availability_updates))
    if availability_updates:
        if rfq_revision_id is not None or expected_quote is None or offer_id is None:
            raise RfqError('تأكيد الكميات المدمج يتطلب تعديل عرض مستقل محفوظ')
        if len({lot for lot, _, _ in availability_updates}) != len(availability_updates):
            raise RfqError('تأكيد كمية مكرر للدفعة')
        digest = _hash(digest, availability_updates)
    with transaction(con):
        old = _replay(con, "supplier_quote_revisions", key, digest)
        if old:
            return _quote_saved(con, old, True)
        if rfq_revision_id is None:
            from morv.infra import rfq_identity
            if not rfq_identity.enabled(con):
                raise RfqError('العروض المستقلة تحتاج ترقية هوية العروض')
            if con.execute('SELECT 1 FROM suppliers WHERE id=? AND active=1', (supplier_id,)).fetchone() is None:
                raise RfqError('اختر موردًا نشطًا')
            if offer_id is not None and con.execute('SELECT 1 FROM supplier_quotes WHERE id=? AND supplier_id=?',
                                                   (offer_id,supplier_id)).fetchone() is None:
                raise RfqError('هوية العرض لا تخص المورد')
            previous = con.execute('SELECT id,revision_no,rfq_revision_id FROM supplier_quote_revisions WHERE quote_id=? '
                                   'AND sealed=1 ORDER BY revision_no DESC LIMIT 1',
                                   (offer_id,)).fetchone() if offer_id is not None else None
            if previous and previous[2] is not None:
                raise RfqError('لا يتغير ربط عرض الطلب ضمن مسار العرض المستقل')
        else:
            header = con.execute("SELECT q.id,r.state FROM rfq_requests q JOIN rfq_revisions r ON r.id=q.current_revision_id "
                                 "WHERE r.id=?", (rfq_revision_id,)).fetchone()
            if not header or header[1] != "open":
                raise RfqError("العرض يجب أن يرتبط بإصدار الطلب الحالي المفتوح")
            if con.execute("SELECT 1 FROM rfq_invites i JOIN suppliers s ON s.id=i.supplier_id "
                           "WHERE i.revision_id=? AND i.supplier_id=? AND s.active=1",
                           (rfq_revision_id, supplier_id)).fetchone() is None:
                raise RfqError("المورد غير مدعو أو موقوف")
            previous = con.execute("SELECT id,revision_no FROM supplier_quote_revisions WHERE rfq_revision_id=? "
                                   "AND supplier_id=? AND sealed=1 ORDER BY revision_no DESC LIMIT 1",
                                   (rfq_revision_id, supplier_id)).fetchone()
        if (previous[0] if previous else None) != expected_quote:
            raise RfqError("تغير إصدار العرض؛ أعد تحميله")
        if previous and len(reason) < 3:
            if rfq_revision_id is not None:
                raise RfqError("اكتب سبب تعديل العرض")
            if _incoming_revision_requires_reason(con, offer_id, previous[0]):
                raise QuoteRevisionReasonRequired("اكتب سبب تعديل العرض المرتبط باعتماد سابق أو إعادة إصدار عرض مسحوب")
        requests = dict(con.execute("SELECT id,item_id FROM rfq_lines WHERE revision_id=?", (rfq_revision_id,)))
        if rfq_revision_id is not None and any(ln.request_line_id not in requests for ln in lines):
            raise RfqError("سطر العرض لا ينتمي لإصدار الطلب")
        snapshots = _items(con, [ln.offered_item_id or requests[ln.request_line_id] for ln in lines])
        for ln in lines:
            kind = snapshots[ln.offered_item_id or requests[ln.request_line_id]]["kind"]
            if ln.dot and not item_kinds.BY_KEY[kind].allows_dot:
                raise RfqError("لا يُسجَّل DOT لهذا النوع")
        from morv.infra import rfq_identity
        identity = rfq_identity.enabled(con)
        commercial, lots = rfq_identity.prepare(con, by, rfq_revision_id, supplier_id, lines, requests,
            existing_quote=offer_id, independence_reference=independence_reference) if identity else (None, [])
        if identity and rfq_revision_id is None:
            rfq_identity.require_quantity_confirmations(con, commercial, lines, lots, availability_updates)
        quote_id = con.execute(
            "INSERT INTO supplier_quote_revisions(rfq_revision_id,supplier_id,revision_no,previous_id,request_key,"
            f"payload_hash,supplier_reference,issued_on,expires_on,terms_json,reason,state,user_id{',quote_id' if identity else ''}) "
            f"VALUES(?,?,?,?,?,?,?,?,?,?,?,'offered',?{',?' if identity else ''})", (rfq_revision_id, supplier_id,
             previous[1] + 1 if previous else 1, expected_quote, key, digest, reference, issued, expires,
             encode(terms), reason, by.id, *((commercial,) if identity else ()))).lastrowid
        for no, line in enumerate(lines, 1):
            item_id = line.offered_item_id or requests[line.request_line_id]
            if rfq_revision_id is not None and line.conformity == "match" and item_id != requests[line.request_line_id]:
                raise RfqError("الصنف البديل لا يسجل كمطابق دون تعديل الطلب")
            line = replace(line, offered_item_id=item_id)
            con.execute("INSERT INTO supplier_quote_lines(quote_revision_id,rfq_revision_id,request_line_id,line_no,"
                        f"lot_key,offered_item_id,available_qty,unit_price,data_json,item_snapshot{',lot_id' if identity else ''}) VALUES(?,?,?,?,?,?,?,?,?,?{',?' if identity else ''})",
                        (quote_id, rfq_revision_id, line.request_line_id, no, line.lot_key, item_id,
                         line.available_qty, line.unit_price, encode(line), _json(snapshots[item_id]), *((lots[no-1],) if identity else ())))
        con.execute("UPDATE supplier_quote_revisions SET sealed=1 WHERE id=?", (quote_id,))
        if availability_updates:
            rfq_identity.confirm_revision_quantities(con, by, previous=expected_quote, revision=quote_id,
                updates=availability_updates, request_key=key)
        audit(con, by, "rfq.quote.save", "supplier_quote", quote_id, _json(dict(previous=expected_quote, reason=reason)))
        return _quote_saved(con, quote_id)


def _quote_saved(con, quote_id, replayed=False):
    from morv.infra import rfq_identity
    identity = rfq_identity.enabled(con)
    row = con.execute("SELECT r.request_id,q.revision_no" + (",q.quote_id" if identity else "") +
                      " FROM supplier_quote_revisions q LEFT JOIN rfq_revisions r ON r.id=q.rfq_revision_id WHERE q.id=?",
                      (quote_id,)).fetchone()
    return Saved(row[0], quote_id, row[1], replayed, row[2] if identity else None)


def get_quote(con, by, quote_id):
    _require(con, by, "purchases.rfq.view")
    integer(quote_id, "إصدار العرض", 1)
    row = con.execute("SELECT rfq_revision_id,supplier_id,revision_no,previous_id,supplier_reference,issued_on,"
                      "expires_on,terms_json,reason,state FROM supplier_quote_revisions WHERE id=? AND sealed=1",
                      (quote_id,)).fetchone()
    if row is None:
        raise RfqError("عرض المورد غير موجود")
    return dict(id=quote_id, rfq_revision_id=row[0], supplier_id=row[1], revision_no=row[2], previous_id=row[3],
                reference=row[4], issued=row[5], expires=row[6], terms=decode_terms(row[7]), reason=row[8],
                state=row[9], lines=tuple(decode_line(r[0]) for r in con.execute(
                    "SELECT data_json FROM supplier_quote_lines WHERE quote_revision_id=? ORDER BY line_no", (quote_id,))))


def withdraw_quote(con, by, *, quote_id, request_key, reason):
    _require(con, by, "purchases.rfq.quotes")
    integer(quote_id, "إصدار العرض", 1)
    key = _key(request_key)
    reason = text(reason, "سبب سحب العرض", required=True)
    if len(reason) < 3:
        raise RfqError("اكتب سبب سحب العرض")
    digest = _hash("withdraw", quote_id, reason)
    with transaction(con):
        old = _replay(con, "supplier_quote_revisions", key, digest)
        if old:
            return _quote_saved(con, old, True)
        row = con.execute("SELECT rfq_revision_id,supplier_id,revision_no,supplier_reference,issued_on,expires_on,"
                          "terms_json,state FROM supplier_quote_revisions WHERE id=? AND sealed=1", (quote_id,)).fetchone()
        if not row or row[7] != "offered":
            raise RfqError("العرض غير موجود أو مسحوب")
        from morv.infra import rfq_identity
        if rfq_identity.enabled(con):
            latest = con.execute('SELECT max(revision_no) FROM supplier_quote_revisions WHERE quote_id='
                '(SELECT quote_id FROM supplier_quote_revisions WHERE id=?) AND sealed=1', (quote_id,)).fetchone()[0]
        else:
            latest = con.execute("SELECT max(revision_no) FROM supplier_quote_revisions WHERE rfq_revision_id=? "
                                 "AND supplier_id=? AND sealed=1", row[:2]).fetchone()[0]
        if latest != row[2]:
            raise RfqError("تغير إصدار العرض؛ لا تسحب إصدارًا قديمًا")
        from morv.infra import rfq_identity
        identity = rfq_identity.enabled(con)
        commercial = con.execute('SELECT quote_id FROM supplier_quote_revisions WHERE id=?', (quote_id,)).fetchone()[0] if identity else None
        new_id = con.execute("INSERT INTO supplier_quote_revisions(rfq_revision_id,supplier_id,revision_no,previous_id,"
                             f"request_key,payload_hash,supplier_reference,issued_on,expires_on,terms_json,reason,state,user_id{',quote_id' if identity else ''}) "
                             f"VALUES(?,?,?,?,?,?,?,?,?,?,?,'withdrawn',?{',?' if identity else ''})",
                             (row[0], row[1], row[2] + 1, quote_id, key, digest, *row[3:7], reason, by.id, *((commercial,) if identity else ()))).lastrowid
        con.execute("UPDATE supplier_quote_revisions SET sealed=1 WHERE id=?", (new_id,))
        audit(con, by, "rfq.quote.withdraw", "supplier_quote", new_id, reason)
        return _quote_saved(con, new_id)


def list_requests(con, by, *, query="", state="open", limit=100, offset=0):
    _require(con, by, "purchases.rfq.view")
    query = text(query, "بحث الطلبات", maximum=200)
    integer(limit, "عدد النتائج", 1, 500)
    integer(offset, "بداية النتائج")
    if state not in ("open", "cancelled", "all"):
        raise RfqError("حالة طلب غير معروفة")
    return con.execute(
        "SELECT q.id,q.number,r.id,r.revision_no,r.request_date,r.expires_on,r.state,"
        "(SELECT count(*) FROM rfq_lines l WHERE l.revision_id=r.id),"
        "(SELECT count(*) FROM rfq_invites i WHERE i.revision_id=r.id) "
        "FROM rfq_requests q JOIN rfq_revisions r ON r.id=q.current_revision_id "
        "WHERE r.sealed=1 AND (?='all' OR r.state=?) "
        "AND (instr(q.number,?)>0 OR instr(r.notes,?)>0) ORDER BY q.id DESC LIMIT ? OFFSET ?",
        (state, state, query, query, limit, offset)).fetchall()


def list_quotes(con, by, rfq_revision_id):
    _require(con, by, "purchases.rfq.view")
    integer(rfq_revision_id, "إصدار الطلب", 1)
    return con.execute(
        "SELECT q.id,q.supplier_id,s.name,q.revision_no,q.supplier_reference,q.issued_on,"
        "q.expires_on,q.state FROM supplier_quote_revisions q JOIN suppliers s ON s.id=q.supplier_id "
        "WHERE q.rfq_revision_id=? AND q.sealed=1 AND NOT EXISTS("
        "SELECT 1 FROM supplier_quote_revisions n WHERE n.rfq_revision_id=q.rfq_revision_id "
        "AND n.supplier_id=q.supplier_id AND n.sealed=1 AND n.revision_no>q.revision_no) "
        "ORDER BY s.name,q.supplier_id", (rfq_revision_id,)).fetchall()


def request_history(con, by, request_id):
    _require(con, by, "purchases.rfq.view")
    integer(request_id, "الطلب", 1)
    return con.execute(
        "SELECT r.id,r.revision_no,r.request_date,r.state,r.reason,u.display_name,r.created_at "
        "FROM rfq_revisions r JOIN users u ON u.id=r.user_id "
        "WHERE r.request_id=? AND r.sealed=1 ORDER BY r.revision_no DESC", (request_id,)).fetchall()


def quote_history(con, by, request_id, *, limit=300, offset=0):
    _require(con, by, "purchases.rfq.view")
    integer(request_id, "الطلب", 1)
    integer(limit, "عدد الإصدارات", 1, 500)
    integer(offset, "بداية النتائج")
    rows = con.execute(
        "SELECT q.id,s.name,r.revision_no,q.revision_no,q.issued_on,q.expires_on,q.state,q.reason,q.terms_json "
        "FROM supplier_quote_revisions q JOIN rfq_revisions r ON r.id=q.rfq_revision_id "
        "JOIN suppliers s ON s.id=q.supplier_id WHERE r.request_id=? AND q.sealed=1 "
        "ORDER BY q.id DESC LIMIT ? OFFSET ?", (request_id, limit, offset)).fetchall()
    grouped = {row[0]: [] for row in rows}
    if rows:
        placeholders = ','.join('?' for _ in rows)
        for quote_id, name, data in con.execute(
                "SELECT quote_revision_id,json_extract(item_snapshot,'$.name'),data_json "
                f"FROM supplier_quote_lines WHERE quote_revision_id IN ({placeholders}) ORDER BY line_no",
                tuple(grouped)):
            grouped[quote_id].append((name,decode_line(data)))
    return [row[:8]+(decode_terms(row[8]),tuple(grouped[row[0]])) for row in rows]


def invited_responses(con, by, revision_id):
    _require(con, by, "purchases.rfq.view")
    integer(revision_id, "إصدار الطلب", 1)
    return con.execute(
        "SELECT s.id,s.name,q.id,q.state FROM rfq_invites i JOIN suppliers s ON s.id=i.supplier_id "
        "LEFT JOIN supplier_quote_revisions q ON q.rfq_revision_id=i.revision_id AND q.supplier_id=i.supplier_id "
        "AND q.sealed=1 AND q.revision_no=(SELECT max(n.revision_no) FROM supplier_quote_revisions n "
        "WHERE n.rfq_revision_id=i.revision_id AND n.supplier_id=i.supplier_id AND n.sealed=1) "
        "WHERE i.revision_id=? ORDER BY s.name,s.id", (revision_id,)).fetchall()
