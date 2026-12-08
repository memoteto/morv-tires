"""Load RFQ comparison inputs and persist approved plans and their additive cancellations."""
from dataclasses import dataclass
from datetime import date
import json

from morv.core.rfq import RfqError, decode_line, decode_terms, integer, text
from morv.core.rfq_compare import Need, Offer, Pick, build_plan, compare_offers, search
from morv.infra.db.connection import transaction
from morv.infra.rfq import _current, _hash, _json, _key, _replay, _require
from morv.infra.rfq_pricing import price_basket
from morv.infra.users import audit

METHODS = ("best_complete", "suggestion", "manual")


@dataclass(frozen=True)
class AwardSaved:
    award_id: int
    award_no: int
    replayed: bool = False


def load_inputs(con, by, request_id):
    """Current needs plus the latest sealed offer of each invited supplier, with quote line ids."""
    _require(con, by, "purchases.rfq.view")
    integer(request_id, "الطلب", 1)
    revision_id, revision_no, state = _current(con, request_id)
    needs = tuple(Need(*r) for r in con.execute(
        "SELECT id,item_id,qty,minimum_year FROM rfq_lines WHERE revision_id=? ORDER BY line_no", (revision_id,)))
    offers = []
    for q in con.execute(
            "SELECT q.id,q.supplier_id,s.name,q.expires_on,q.terms_json,q.state FROM supplier_quote_revisions q "
            "JOIN suppliers s ON s.id=q.supplier_id WHERE q.rfq_revision_id=? AND q.sealed=1 AND q.revision_no="
            "(SELECT max(n.revision_no) FROM supplier_quote_revisions n WHERE n.rfq_revision_id=q.rfq_revision_id "
            "AND n.supplier_id=q.supplier_id AND n.sealed=1) ORDER BY s.name,q.supplier_id", (revision_id,)).fetchall():
        rows = con.execute("SELECT id,data_json FROM supplier_quote_lines WHERE quote_revision_id=? ORDER BY line_no",
                           (q[0],)).fetchall()
        offers.append(Offer(q[0], q[1], q[2], decode_terms(q[4]), tuple(decode_line(r[1]) for r in rows),
                            tuple(r[0] for r in rows), q[5], q[3]))
    return dict(request_id=request_id, revision_id=revision_id, revision_no=revision_no, state=state,
                needs=needs, offers=tuple(offers), last_award_id=_last_award(con, request_id))


def _last_award(con, request_id):
    row = con.execute("SELECT max(id) FROM rfq_awards WHERE request_id=? AND sealed=1", (request_id,)).fetchone()
    return row[0]


def _effective(con, request_id):
    row = con.execute("SELECT award_id FROM rfq_award_balances WHERE request_id=? AND qty>cancelled+received",
                      (request_id,)).fetchone()
    return row[0] if row else None


def _basket_snapshot(offers, plan):
    return [dict(quote_id=offers[i].quote_id, supplier_id=offers[i].supplier_id, economic=b.economic,
                 payable=b.payable, tax=b.tax, deductible_tax=b.deductible_tax,
                 invoice_discount=b.invoice_discount, freight=b.freight, gross=b.gross,
                 discounts=b.discounts, before_tax=b.before_tax) for i, b in plan.baskets]


def _search_note(method, needs, offers, plan, today, *, require_proof=False):
    if method == "manual":
        return dict(method=method)
    if method == "best_complete":
        compared = compare_offers(needs, offers, price_basket, today)
        if require_proof and any(not r.proven for r in compared):
            raise RfqError('لم تثبت أفضلية العرض الكامل؛ راجع الاختيار يدويًا مع سبب')
        ranked = [r for r in compared if r.plan and r.plan.complete]
        if not ranked or not plan.complete or len({i for i, _ in plan.baskets}) != 1 \
                or plan.economic != ranked[0].plan.economic:
            raise RfqError("الخطة المختارة ليست أفضل عرض كامل حاليًا؛ أعد المقارنة")
        return dict(method=method, offers=[[offers[r.offer_index].quote_id, r.plan.economic] for r in ranked])
    found = search(needs, offers, price_basket, today)
    if not plan.complete:
        raise RfqError("الاقتراح المحدود يشترط تغطية كل الكميات")
    return dict(method=method, proven=found.proven, examined=found.examined, stopped=found.stopped,
                best_economic=found.plan.economic if found.plan else None)


def approve(con, by, *, request_id, expected_revision, expected_award, request_key, method, picks,
            reason="", today=None, expected_quotes=None):
    """Approve a plan priced here from stored quotes; picks are (quote_line_id, qty) pairs."""
    _require(con, by, "purchases.rfq.approve")
    integer(request_id, "الطلب", 1)
    integer(expected_revision, "الإصدار المتوقع", 1)
    if expected_award is not None:
        integer(expected_award, "الاعتماد المتوقع", 1)
    key = _key(request_key)
    if method not in METHODS:
        raise RfqError("طريقة اعتماد غير معروفة")
    reason = text(reason, "سبب الاعتماد")
    picks = tuple((integer(a, "سطر العرض", 1), integer(b, "الكمية", 1)) for a, b in picks)
    digest = _hash("approve", request_id, expected_revision, expected_award, method, sorted(picks), reason)
    today = today or date.today().isoformat()
    with transaction(con):
        old = _replay(con, "rfq_awards", key, digest)
        if old:
            return AwardSaved(old, con.execute("SELECT award_no FROM rfq_awards WHERE id=?", (old,)).fetchone()[0], True)
        data = load_inputs(con, by, request_id)
        if data["revision_id"] != expected_revision or data["state"] != "open":
            raise RfqError("تغير إصدار الطلب أو ألغي؛ أعد المقارنة")
        if data["last_award_id"] != expected_award:
            raise RfqError("تغير اعتماد الطلب؛ أعد تحميله")
        if _effective(con, request_id):
            raise RfqError("يوجد اعتماد ساري لهذا الطلب؛ ألغه أولًا")
        offers = data["offers"]
        where = {lid: (oi, li) for oi, o in enumerate(offers) for li, lid in enumerate(o.line_ids)}
        chosen = []
        for lid, qty in picks:
            if lid not in where:
                raise RfqError("سطر العرض ليس من أحدث عروض الموردين؛ أعد المقارنة")
            chosen.append(Pick(*where[lid], qty))
        plan = build_plan(data["needs"], offers, chosen, price_basket, today)
        note = _search_note(method, data["needs"], offers, plan, today)
        if (method == "manual" or not plan.complete or plan.warnings) and len(reason) < 3:
            raise RfqError("اكتب سبب الاعتماد: اختيار يدوي أو نقص أو تنبيهات")
        from morv.infra import rfq_identity
        identity = rfq_identity.enabled(con)
        if expected_quotes is not None and sorted(expected_quotes) != sorted(o.quote_id for o in offers):
            raise RfqError('تغيرت عروض الموردين؛ أعد المقارنة')
        cycle, matches = rfq_identity.context(con, request_id, expected_revision, offers) if identity else (None, {})
        number = con.execute("SELECT coalesce(max(award_no),0)+1 FROM rfq_awards WHERE request_id=?",
                             (request_id,)).fetchone()[0]
        return _store_plan(con, by, request_id=request_id, expected_revision=expected_revision,
            number=number, expected_award=expected_award, key=key, digest=digest, method=method,
            plan=plan, note=note, reason=reason, offers=offers, cycle=cycle, matches=matches)


def _store_plan(con, by, *, request_id, expected_revision, number, expected_award, key, digest,
                method, plan, note, reason, offers, cycle=None, matches=None):
    if not con.in_transaction:
        raise RfqError('حفظ الاعتماد يتطلب معاملة واحدة')
    identity = cycle is not None
    award_id = con.execute(
        "INSERT INTO rfq_awards(request_id,rfq_revision_id,award_no,previous_award_id,request_key,payload_hash,"
        f"method,economic,payable,baskets_json,search_json,warnings_json,reason,user_id{',cycle_id' if identity else ''}) "
        f"VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?{',?' if identity else ''})",
        (request_id, expected_revision, number, expected_award, key, digest, method, plan.economic,
         plan.payable, _json(_basket_snapshot(offers, plan)), _json(note), _json(list(plan.warnings)),
         reason, by.id, *((cycle,) if identity else ()))).lastrowid
    position = 0
    for _, basket in plan.baskets:
        for pick, values in zip(plan.picks[position:position + len(basket.line_values)], basket.line_values,
                                strict=True):
            con.execute("INSERT INTO rfq_award_lines(award_id,quote_line_id,qty,cost,payable,invoice_share,"
                        f"freight_share{',need_id' if identity else ''}) VALUES(?,?,?,?,?,?,?{',?' if identity else ''})",
                        (award_id, offers[pick.offer_index].line_ids[pick.line_index], pick.qty, *values,
                         *((matches[offers[pick.offer_index].line_ids[pick.line_index]],) if identity else ())))
        position += len(basket.line_values)
    con.execute("UPDATE rfq_awards SET sealed=1 WHERE id=?", (award_id,))
    audit(con, by, "rfq.award", "rfq_award", award_id, _json(dict(request=request_id, method=method,
          economic=plan.economic, shortfalls=len(plan.shortfalls))))
    return AwardSaved(award_id, number)


def cancel_award(con, by, *, award_id, request_key, reason, lines=None):
    """Cancel remaining quantities (all by default) without touching the stored approval."""
    _require(con, by, "purchases.rfq.cancel")
    integer(award_id, "الاعتماد", 1)
    key = _key(request_key)
    reason = text(reason, "سبب إلغاء الاعتماد", required=True)
    if len(reason) < 3:
        raise RfqError("اكتب سبب إلغاء الاعتماد")
    wanted = None if lines is None else tuple((integer(a, "سطر الاعتماد", 1), integer(b, "الكمية", 1)) for a, b in lines)
    digest = _hash("cancel-award", award_id, sorted(wanted) if wanted is not None else None, reason)
    with transaction(con):
        old = _replay(con, "rfq_award_cancellations", key, digest)
        if old:
            return AwardSaved(award_id, con.execute("SELECT award_no FROM rfq_awards WHERE id=?",
                                                    (award_id,)).fetchone()[0], True)
        award = con.execute("SELECT award_no FROM rfq_awards WHERE id=? AND sealed=1", (award_id,)).fetchone()
        if award is None:
            raise RfqError("الاعتماد غير موجود")
        remaining = {r[0]: r[1] for r in con.execute(
            "SELECT l.id,l.qty-coalesce((SELECT sum(c.qty) FROM rfq_award_cancellations c WHERE c.award_line_id=l.id),0)"
            "-coalesce((SELECT sum(p.qty) FROM purchase_rfq_links k JOIN purchase_lines p ON p.id=k.purchase_line_id "
            "WHERE k.award_line_id=l.id),0) "
            "FROM rfq_award_lines l WHERE l.award_id=?", (award_id,))}
        if wanted is None:
            wanted = tuple((lid, qty) for lid, qty in sorted(remaining.items()) if qty > 0)
        if not wanted or len({lid for lid, _ in wanted}) != len(wanted):
            raise RfqError("لا توجد كمية قابلة للإلغاء")
        for position, (lid, qty) in enumerate(wanted):
            if lid not in remaining or qty > remaining[lid]:
                raise RfqError("كمية الإلغاء أكبر من المتبقي في الاعتماد")
            # One request key covers the whole call, so only the first row carries it; others derive from it.
            row_key = key if position == 0 else f"{key}#{position}"
            con.execute("INSERT INTO rfq_award_cancellations(award_line_id,qty,request_key,payload_hash,reason,user_id) "
                        "VALUES(?,?,?,?,?,?)", (lid, qty, row_key, digest, reason, by.id))
        audit(con, by, "rfq.award.cancel", "rfq_award", award_id, _json(dict(lines=len(wanted), reason=reason)))
        return AwardSaved(award_id, award[0])


def get_awards(con, by, request_id=None, *, offer_id=None):
    """Read canonical approvals by request or stable offer, including current receipt balances."""
    _require(con, by, "purchases.rfq.view")
    if offer_id is not None:
        integer(offer_id, 'هوية العرض', 1)
        if request_id is not None:
            raise RfqError('اختر مصدر سجل الاعتمادات فقط')
        where = ('id IN (SELECT l.award_id FROM rfq_award_lines l JOIN supplier_quote_lines ql '
                 'ON ql.id=l.quote_line_id JOIN supplier_quote_revisions q ON q.id=ql.quote_revision_id '
                 'WHERE q.quote_id=?)')
        parameter = offer_id
    else:
        integer(request_id, "الطلب", 1)
        where, parameter = 'request_id=?', request_id
    result = []
    for a in con.execute("SELECT id,award_no,rfq_revision_id,method,economic,payable,baskets_json,search_json,"
                         f"warnings_json,reason,user_id,created_at FROM rfq_awards WHERE {where} AND sealed=1 "
                         "ORDER BY id", (parameter,)).fetchall():
        lines = [dict(id=r[0], quote_line_id=r[1], quote_id=r[2], supplier_id=r[3], supplier=r[4], request_line_id=r[5],
                      qty=r[6], cancelled=r[7], received=r[10], remaining=r[6] - r[7] - r[10], cost=r[8], payable=r[9])
                 for r in con.execute(
                     "SELECT l.id,l.quote_line_id,ql.quote_revision_id,q.supplier_id,s.name,ql.request_line_id,l.qty,"
                     "coalesce((SELECT sum(c.qty) FROM rfq_award_cancellations c WHERE c.award_line_id=l.id),0),"
                     "l.cost,l.payable,coalesce((SELECT sum(p.qty) FROM purchase_rfq_links k JOIN purchase_lines p "
                     "ON p.id=k.purchase_line_id WHERE k.award_line_id=l.id),0) FROM rfq_award_lines l JOIN supplier_quote_lines ql ON ql.id=l.quote_line_id "
                     "JOIN supplier_quote_revisions q ON q.id=ql.quote_revision_id JOIN suppliers s ON s.id=q.supplier_id "
                     "WHERE l.award_id=? ORDER BY l.id", (a[0],))]
        result.append(dict(id=a[0], award_no=a[1], rfq_revision_id=a[2], method=a[3], economic=a[4], payable=a[5],
                           baskets=json.loads(a[6]), search=json.loads(a[7]), warnings=json.loads(a[8]), reason=a[9],
                           user_id=a[10], created_at=a[11], lines=lines,
                           effective=any(x["remaining"] > 0 for x in lines)))
    return result
