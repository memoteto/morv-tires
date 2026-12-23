"""Read the canonical supplier offers, stable identities and pinned selection without fake RFQs."""
from dataclasses import dataclass
from datetime import date
import json

from morv.core.rfq import RfqError, integer, decode_line, decode_terms
from morv.core import item_kinds
from morv.core.text import norm_ar
from morv.infra import rfq, rfq_identity, search_sql


def offer_total(lines, terms):
    from morv.infra.rfq_pricing import quote_amounts
    if terms.unmodeled_conditions.strip() or any(line.unit_price is None for line in lines):
        return None
    try:
        return quote_amounts(tuple(lines), terms, tuple(line.available_qty for line in lines)).payable
    except RfqError:
        return None


STATES = ('offered', 'withdrawn', 'expired', 'all')
_FROM = ("FROM supplier_quotes s JOIN suppliers p ON p.id=s.supplier_id "
         "JOIN supplier_quote_revisions q ON q.quote_id=s.id ")
_E = " ESCAPE '!'"
_LINE = "SELECT 1 FROM supplier_quote_lines l WHERE l.quote_revision_id=q.id AND "
_ATTR = "EXISTS(SELECT 1 FROM item_attrs a WHERE a.item_id={item} AND a.field_key IN ({keys}) AND "
_VALUE = "replace(lower(a.value),' ','')"


def _compact(value):
    return norm_ar(value).replace(' ', '')


def _scope(state, query, *, supplier_id=None, item_id=None, size=None, ah=None, reference=None, offer_id=None):
    """WHERE clause and parameters for the latest sealed offers of a state, filter and typed words."""
    today = date.today().isoformat()
    params = [state, state, today, state, today, state]
    sql = ("q.sealed=1 AND q.revision_no=(SELECT max(revision_no) FROM supplier_quote_revisions "
           "WHERE quote_id=s.id AND sealed=1) AND (?='all' OR (?='expired' AND q.state='offered' AND q.expires_on<?) "
           "OR (?='offered' AND q.state='offered' AND q.expires_on>=?) OR (?='withdrawn' AND q.state='withdrawn'))")
    attr = _ATTR.format(item='l.offered_item_id', keys="'{}'")
    for clause, value in (
            ("s.supplier_id=?", supplier_id), ("s.id=?", offer_id), ("item", item_id),
            ("lower(q.supplier_reference)=?", None if reference is None else norm_ar(reference)),
            ("size", None if size is None else _compact(size)), ("ah", None if ah is None else _compact(ah))):
        if value is None:
            continue
        if clause == "item":
            clause = f"EXISTS({_LINE}l.offered_item_id=?)"
        elif clause in ("size", "ah"):
            clause = f"EXISTS({_LINE}{attr.format(clause)}{_VALUE}=?))"
        sql += " AND " + clause
        params.append(value)
    item_attr = _ATTR.format(item='i.id', keys="'size','ah'")
    for word in search_sql.words(query):
        sql += (f" AND (p.name_norm LIKE ?{_E} OR lower(q.supplier_reference) LIKE ?{_E} OR CAST(s.id AS TEXT) LIKE ?{_E}"
                f" OR EXISTS({_LINE}EXISTS(SELECT 1 FROM items i WHERE i.id=l.offered_item_id AND "
                f"(i.name_norm LIKE ?{_E} OR lower(i.code) LIKE ?{_E} OR {item_attr}{_VALUE} LIKE ?{_E})))))")
        params += [search_sql.contains(word)] * 6
    return sql, params


def list_offers(con, by, *, query='', state='offered', limit=300, offset=0, include_totals=True, **target):
    """Latest sealed offers; `target` narrows by supplier_id, item_id, size, ah, reference or offer_id."""
    rfq._require(con, by, 'purchases.rfq.view')
    integer(limit, 'عدد النتائج', 1, 300)
    integer(offset, 'بداية النتائج')
    if state not in STATES:
        raise RfqError('حالة العرض غير صالحة')
    where, params = _scope(state, query, **target)
    rows = con.execute("SELECT s.id,p.name,q.supplier_reference,q.issued_on,q.expires_on,q.state,q.id,"
        "q.revision_no,r.request_id,(SELECT count(*) FROM supplier_quote_lines WHERE quote_revision_id=q.id),"
        "(SELECT coalesce(sum(available_qty),0) FROM supplier_quote_lines WHERE quote_revision_id=q.id) "
        + _FROM + "LEFT JOIN rfq_revisions r ON r.id=q.rfq_revision_id WHERE " + where +
        " ORDER BY s.id DESC LIMIT ? OFFSET ?", (*params, limit, offset)).fetchall()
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


@dataclass(frozen=True)
class Suggestion:
    kind: str       # supplier, item, code, size, ah, offer or reference
    key: object     # the record id, or the value itself for size, ah and reference
    label: str
    detail: str
    offers: int     # offers in the chosen state that carry it


_KIND_ORDER = ('supplier', 'item', 'code', 'size', 'ah', 'offer', 'reference')
_LINES = "JOIN supplier_quote_lines l ON l.quote_revision_id=o.rev "
_ITEMS = _LINES + "JOIN items i ON i.id=l.offered_item_id "
_ATTRS = _LINES + "JOIN item_attrs a ON a.item_id=l.offered_item_id AND a.field_key='{}' "
_VALUE_NORM = "replace(lower(a.value),' ','')"


def _source(kind, key, label, detail, norm, tables, group, words, rank_text, *, not_in_name=()):
    """One kind of suggestion over the offers CTE `o`; the SELECT parameters come before the WHERE ones."""
    ranked, matched = [], []
    rank = search_sql.rank(norm, rank_text, ranked)
    condition = search_sql.every_word(norm, words, matched)
    if not_in_name:
        condition += f" AND NOT ({search_sql.every_word('i.name_norm', not_in_name, matched)})"
    sql = (f"SELECT '{kind}' AS kind,{key} AS key,{label} AS label,{detail} AS detail,"
           f"count(DISTINCT o.id) AS offers,{rank} AS rank,{norm} AS norm FROM o {tables}"
           f"WHERE {condition} GROUP BY {group}")
    return sql, [*ranked, *matched]


def suggest_values(con, by, query, *, state='offered', limit=50, offset=0):
    """Values typed words match in the offers of a state, exact first, then from the start, then anywhere."""
    rfq._require(con, by, 'purchases.rfq.view')
    integer(limit, 'عدد النتائج', 1, 300)
    integer(offset, 'بداية النتائج')
    if state not in STATES:
        raise RfqError('حالة العرض غير صالحة')
    typed = search_sql.words(query)
    if not typed:
        return []
    where, params = _scope(state, '')
    text, joined = ' '.join(typed), ''.join(typed)      # ranked on the text without spaces, as sizes are
    sources = [
        _source('supplier', 'o.supplier_id', 'o.supplier', "''", 'o.supplier_norm', '', 'o.supplier_id', typed, text),
        _source('item', 'i.id', 'i.name', 'i.code', 'i.name_norm', _ITEMS, 'i.id', typed, text),
        _source('code', 'i.id', 'i.code', 'i.name', 'lower(i.code)', _ITEMS, 'i.id', typed, text, not_in_name=typed),
        *(_source(kind, 'a.value', 'a.value', "''", _VALUE_NORM, _ATTRS.format(kind), _VALUE_NORM, typed, joined)
          for kind in ('size', 'ah')),
        _source('offer', 'o.id', 'CAST(o.id AS TEXT)', 'o.supplier', 'CAST(o.id AS TEXT)', '', 'o.id', typed, joined),
        _source('reference', 'o.reference', 'o.reference', "''", 'lower(o.reference)', '', 'lower(o.reference)',
                typed, joined)]
    order = ' '.join(f"WHEN '{kind}' THEN {n}" for n, kind in enumerate(_KIND_ORDER))
    sql = ("WITH o AS (SELECT s.id AS id,q.id AS rev,s.supplier_id AS supplier_id,p.name AS supplier,"
           "p.name_norm AS supplier_norm,q.supplier_reference AS reference " + _FROM + "WHERE " + where + ") "
           + "SELECT * FROM (" + " UNION ALL ".join(f"SELECT * FROM ({source})" for source, _ in sources) + ")"
           + f" ORDER BY rank,CASE kind {order} END,norm,key LIMIT ? OFFSET ?")
    flat = [value for _, source_params in sources for value in source_params]
    return [Suggestion(kind, key, label, detail or '', offers)
            for kind, key, label, detail, offers, _rank, _norm in con.execute(sql, (*params, *flat, limit, offset))]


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
