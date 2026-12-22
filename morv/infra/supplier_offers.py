"""Read the canonical supplier offers, stable identities and pinned selection without fake RFQs."""
from datetime import date
import json

from morv.core.rfq import RfqError, integer, decode_line, decode_terms
from morv.core import item_kinds
from morv.infra import rfq, rfq_identity


def offer_total(lines, terms):
    from morv.infra.rfq_pricing import quote_amounts
    if terms.unmodeled_conditions.strip() or any(line.unit_price is None for line in lines):
        return None
    try:
        return quote_amounts(tuple(lines), terms, tuple(line.available_qty for line in lines)).payable
    except RfqError:
        return None


def list_offers(con, by, *, query='', state='offered', limit=300, offset=0, include_totals=True):
    rfq._require(con, by, 'purchases.rfq.view')
    integer(limit, 'عدد النتائج', 1, 300)
    integer(offset, 'بداية النتائج')
    if state not in ('offered', 'withdrawn', 'expired', 'all'):
        raise RfqError('حالة العرض غير صالحة')
    rows = con.execute("SELECT s.id,p.name,q.supplier_reference,q.issued_on,q.expires_on,q.state,q.id,"
        "q.revision_no,r.request_id,(SELECT count(*) FROM supplier_quote_lines WHERE quote_revision_id=q.id),"
        "(SELECT coalesce(sum(available_qty),0) FROM supplier_quote_lines WHERE quote_revision_id=q.id) "
        "FROM supplier_quotes s JOIN suppliers p ON p.id=s.supplier_id JOIN supplier_quote_revisions q ON q.quote_id=s.id "
        "LEFT JOIN rfq_revisions r ON r.id=q.rfq_revision_id WHERE q.sealed=1 AND q.revision_no="
        "(SELECT max(revision_no) FROM supplier_quote_revisions WHERE quote_id=s.id AND sealed=1) "
        "AND (?='all' OR (?='expired' AND q.state='offered' AND q.expires_on<?) OR "
        "(?='offered' AND q.state='offered' AND q.expires_on>=?) OR (?='withdrawn' AND q.state='withdrawn')) "
        "AND (p.name LIKE ? OR q.supplier_reference LIKE ? OR CAST(s.id AS TEXT)=? OR EXISTS("
        "SELECT 1 FROM supplier_quote_lines l JOIN items i ON i.id=l.offered_item_id "
        "WHERE l.quote_revision_id=q.id AND (i.name LIKE ? OR i.code LIKE ?))) "
        "ORDER BY s.id DESC LIMIT ? OFFSET ?",
        (state,state,date.today().isoformat(),state,date.today().isoformat(),state,
         f'%{query.strip()}%',f'%{query.strip()}%',query.strip(),f'%{query.strip()}%',f'%{query.strip()}%',limit,offset)).fetchall()
    if not rows or not include_totals:
        return rows
    revisions = tuple(row[6] for row in rows)
    slots = ','.join('?' for _ in revisions)
    lines = {revision: [] for revision in revisions}
    for revision, raw in con.execute(
            f'SELECT quote_revision_id,data_json FROM supplier_quote_lines WHERE quote_revision_id IN ({slots}) '
            'ORDER BY quote_revision_id,line_no', revisions):
        lines[revision].append(decode_line(raw))
    terms = {revision: decode_terms(raw) for revision, raw in con.execute(
        f'SELECT id,terms_json FROM supplier_quote_revisions WHERE id IN ({slots})', revisions)}
    return [(*row, len({line.offered_item_id for line in lines[row[6]]}),
             offer_total(lines[row[6]], terms[row[6]])) for row in rows]


def current_revisions(con, by, offer_ids):
    """Validate all selected identities, including rows outside the visible result page."""
    rfq._require(con, by, 'purchases.rfq.view')
    ids = tuple(sorted({integer(i, 'هوية العرض', 1) for i in offer_ids}))
    revisions = {}
    for offset in range(0, len(ids), 300):
        batch = ids[offset:offset+300]
        marks = ','.join('?' for _ in batch)
        revisions.update(con.execute(
            f'SELECT q.quote_id,q.id FROM supplier_quote_revisions q WHERE q.quote_id IN ({marks}) '
            'AND q.sealed=1 AND q.revision_no=(SELECT max(n.revision_no) FROM supplier_quote_revisions n '
            'WHERE n.quote_id=q.quote_id AND n.sealed=1)', batch))
    return revisions


def commitment_totals(con, by, offer_id):
    rfq._require(con, by, 'purchases.rfq.view')
    integer(offer_id, 'هوية العرض', 1)
    approved, cancelled, received = con.execute(
        'SELECT coalesce(sum(a.qty),0),'
        'coalesce(sum((SELECT coalesce(sum(c.qty),0) FROM rfq_award_cancellations c WHERE c.award_line_id=a.id)),0),'
        'coalesce(sum((SELECT coalesce(sum(p.qty),0) FROM purchase_rfq_links k JOIN purchase_lines p '
        'ON p.id=k.purchase_line_id WHERE k.award_line_id=a.id)),0) '
        'FROM rfq_award_lines a JOIN rfq_awards w ON w.id=a.award_id '
        'JOIN supplier_quote_lines l ON l.id=a.quote_line_id '
        'JOIN supplier_quote_revisions q ON q.id=l.quote_revision_id WHERE q.quote_id=? AND w.sealed=1',
        (offer_id,)).fetchone()
    return dict(approved=approved, cancelled=cancelled, received=received,
                remaining=approved-cancelled-received)


def get_offer(con, by, offer_id, *, revision_id=None):
    rfq._require(con, by, 'purchases.rfq.view')
    integer(offer_id, 'هوية العرض', 1)
    if revision_id is not None:
        integer(revision_id,'إصدار العرض',1)
    row = con.execute('SELECT q.id,r.request_id,s.independence_reference,p.name FROM supplier_quote_revisions q '
        'JOIN supplier_quotes s ON s.id=q.quote_id JOIN suppliers p ON p.id=s.supplier_id LEFT JOIN rfq_revisions r ON r.id=q.rfq_revision_id '
        'WHERE q.quote_id=? AND q.sealed=1 AND (? IS NULL OR q.id=?) ORDER BY q.revision_no DESC LIMIT 1',
        (offer_id,revision_id,revision_id)).fetchone()
    if row is None:
        raise RfqError('العرض غير موجود')
    result = rfq.get_quote(con, by, row[0])
    rows = con.execute('SELECT l.id,l.lot_id,l.item_snapshot FROM supplier_quote_lines l '
                       'WHERE l.quote_revision_id=? ORDER BY l.line_no', (row[0],)).fetchall()
    result.update(offer_id=offer_id,request_id=row[1],independence_reference=row[2],supplier_name=row[3],
                  line_details=[dict(id=lid,lot_id=lot,item=json.loads(snapshot),
                                     balance=rfq_identity.balance(con,by,lot)) for lid,lot,snapshot in rows])
    return result


def history(con, by, offer_id, *, limit=300, offset=0):
    rfq._require(con, by, 'purchases.rfq.view')
    integer(offer_id, 'هوية العرض', 1)
    integer(limit,'عدد الإصدارات',1,300)
    integer(offset,'بداية الإصدارات')
    rows = con.execute('SELECT id,revision_no,issued_on,state,reason,terms_json FROM supplier_quote_revisions '
        'WHERE quote_id=? AND sealed=1 ORDER BY revision_no DESC LIMIT ? OFFSET ?', (offer_id,limit,offset)).fetchall()
    lines = {r[0]:[] for r in rows}
    if rows:
        slots=','.join('?' for _ in rows)
        for revision,snapshot,data in con.execute(f'SELECT quote_revision_id,item_snapshot,data_json FROM supplier_quote_lines '
                f'WHERE quote_revision_id IN ({slots}) ORDER BY quote_revision_id,line_no',tuple(lines)):
            lines[revision].append((json.loads(snapshot)['name'],decode_line(data)))
    return [(*r[:5],decode_terms(r[5]),tuple(lines[r[0]])) for r in rows]


def reuse_items(con, by, offer_id, revision_id):
    """Read current catalog identities and past quantities, never commercial or availability data."""
    rfq._require(con, by, 'purchases.rfq.view')
    rfq._require(con, by, 'purchases.rfq.quotes')
    integer(offer_id, 'هوية العرض', 1)
    integer(revision_id, 'إصدار العرض', 1)
    row = con.execute('SELECT id FROM supplier_quote_revisions WHERE quote_id=? AND sealed=1 '
                      'ORDER BY revision_no DESC LIMIT 1', (offer_id,)).fetchone()
    if not row or row[0] != revision_id:
        raise RfqError('تغير إصدار العرض؛ أعد البحث واختره من جديد')
    grouped = {}
    for iid, name, qty, active, kind in con.execute(
            'SELECT i.id,i.name,l.available_qty,i.active,i.kind FROM supplier_quote_lines l '
            'JOIN items i ON i.id=l.offered_item_id WHERE l.quote_revision_id=? ORDER BY l.line_no',
            (revision_id,)):
        previous = grouped.get(iid)
        grouped[iid] = (iid, name, qty + (previous[2] if previous else 0),
                        bool(active) and kind in item_kinds.STOCKED)
    return tuple(grouped.values())


def identity_for_revision(con, by, revision_id):
    rfq._require(con, by, 'purchases.rfq.view')
    integer(revision_id, 'إصدار العرض', 1)
    row = con.execute('SELECT quote_id FROM supplier_quote_revisions WHERE id=? AND sealed=1', (revision_id,)).fetchone()
    if row is None:
        raise RfqError('العرض غير موجود')
    return row[0]
