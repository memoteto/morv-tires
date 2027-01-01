"""Read the canonical supplier offers, stable identities and pinned selection without fake RFQs."""
from dataclasses import dataclass
from datetime import date
import json

from morv.core.rfq import RfqError, integer, decode_line, decode_terms, offer_content_key
from morv.core import item_kinds
from morv.core.text import norm_ar
from morv.infra import rfq, rfq_identity, search_sql


def offer_total(lines, terms):
    from morv.infra.rfq_pricing import quote_amounts
    if terms.unmodeled_conditions.strip() or any(line.unit_price is None or not line.quantity_known for line in lines):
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
# What an offer says about its item is read from the snapshot saved with the line, never the live catalogue.
_NAME, _CODE = "json_extract(l.item_snapshot,'$.name')", "json_extract(l.item_snapshot,'$.code')"
_SIZE, _AH = "json_extract(l.item_snapshot,'$.attrs.size')", "json_extract(l.item_snapshot,'$.attrs.ah')"


def _compact(expression):
    return f"replace(morv_norm({expression}),' ','')"


def _scope(state, query, *, words=False, supplier_id=None, item_id=None, size=None, ah=None, reference=None,
           offer_id=None, code=None, today=None):
    """WHERE clause and parameters for the latest sealed offers of a state, filter and typed text."""
    today = today or date.today().isoformat()
    params = [state, state, today, state, today, state]
    sql = ("q.sealed=1 AND q.revision_no=(SELECT max(revision_no) FROM supplier_quote_revisions "
           "WHERE quote_id=s.id AND sealed=1) AND (?='all' OR (?='expired' AND q.state='offered' AND q.expires_on<?) "
           "OR (?='offered' AND q.state='offered' AND q.expires_on>=?) OR (?='withdrawn' AND q.state='withdrawn'))")
    for clause, value in (
            ("s.supplier_id=?", supplier_id), ("s.id=?", offer_id),
            ("morv_norm(q.supplier_reference)=?", None if reference is None else norm_ar(reference)),
            (f"EXISTS({_LINE}{_compact(_SIZE)}=?)", None if size is None else norm_ar(size).replace(' ', '')),
            (f"EXISTS({_LINE}{_compact(_AH)}=?)", None if ah is None else norm_ar(ah).replace(' ', ''))):
        if value is not None:
            sql += " AND " + clause
            params.append(value)
    # A selected historical code and its item identity must match the same saved line.
    item_conditions = []
    for expression, value in (("l.offered_item_id", item_id),
                              (f"morv_norm({_CODE})", None if code is None else norm_ar(code))):
        if value is not None:
            item_conditions.append(f"{expression}=?")
            params.append(value)
    if item_conditions:
        sql += f" AND EXISTS({_LINE}" + " AND ".join(item_conditions) + ")"
    if not words:      # the original phrase match, kept for the callers that rely on it
        text = (query or '').strip()
        if text:
            sql += (" AND (p.name LIKE ? OR q.supplier_reference LIKE ? OR CAST(s.id AS TEXT)=? OR EXISTS("
                    f"{_LINE}EXISTS(SELECT 1 FROM items i WHERE i.id=l.offered_item_id AND (i.name LIKE ? OR i.code LIKE ?))))")
            params += [f'%{text}%', f'%{text}%', text, f'%{text}%', f'%{text}%']
        return sql, params
    for word in search_sql.words(query):
        fields = (f"morv_norm({_NAME})", f"morv_norm({_CODE})", _compact(_SIZE), _compact(_AH))
        sql += (f" AND (p.name_norm LIKE ?{_E} OR morv_norm(q.supplier_reference) LIKE ?{_E} "
                f"OR CAST(s.id AS TEXT) LIKE ?{_E} OR EXISTS({_LINE}("
                + " OR ".join(f"{field} LIKE ?{_E}" for field in fields) + ")))")
        params += [search_sql.contains(word)] * (3 + len(fields))
    return sql, params


def list_offers(con, by, *, query='', state='offered', limit=300, offset=0, include_totals=True, words=False,
                **target):
    """Latest sealed offers. `words` matches each typed word anywhere; `target` narrows by an exact value."""
    rfq._require(con, by, 'purchases.rfq.view')
    integer(limit, 'عدد النتائج', 1, 300)
    integer(offset, 'بداية النتائج')
    if state not in STATES:
        raise RfqError('حالة العرض غير صالحة')
    search_sql.register(con)
    where, params = _scope(state, query, words=words, **target)
    rows = con.execute("SELECT s.id,p.name,q.supplier_reference,q.issued_on,q.expires_on,q.state,q.id,"
        "q.revision_no,r.request_id,(SELECT count(*) FROM supplier_quote_lines WHERE quote_revision_id=q.id),"
        "(SELECT CASE WHEN min(coalesce(json_extract(data_json,'$.quantity_known'),1))=0 THEN NULL "
        "ELSE coalesce(sum(available_qty),0) END FROM supplier_quote_lines WHERE quote_revision_id=q.id) "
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


def duplicate_candidates(con, by, supplier_id, terms, lines, *, exclude_offer_id=None):
    """Warn about equal latest active offers; explicit user choice still controls saving."""
    rfq._require(con, by, 'purchases.rfq.view')
    integer(supplier_id, 'المورد', 1)
    wanted = offer_content_key(terms, lines)
    rows = con.execute("SELECT s.id,q.id,q.supplier_reference,q.terms_json FROM supplier_quotes s "
                       "JOIN supplier_quote_revisions q ON q.quote_id=s.id "
                       "WHERE s.supplier_id=? AND s.legacy_rfq_revision_id IS NULL AND q.sealed=1 "
                       "AND q.state='offered' AND q.terms_json=? AND q.id=(SELECT n.id FROM supplier_quote_revisions n "
                       "WHERE n.quote_id=s.id AND n.sealed=1 ORDER BY n.revision_no DESC LIMIT 1) "
                       "AND (SELECT count(*) FROM supplier_quote_lines WHERE quote_revision_id=q.id)=? "
                       "ORDER BY q.id DESC", (supplier_id, wanted[0], len(lines))).fetchall()
    result = []
    for offer_id, revision, reference, raw_terms in rows:
        if offer_id == exclude_offer_id:
            continue
        existing = tuple(decode_line(raw) for (raw,) in con.execute(
            'SELECT data_json FROM supplier_quote_lines WHERE quote_revision_id=?', (revision,)))
        if offer_content_key(decode_terms(raw_terms), existing) == wanted:
            result.append((offer_id, revision, reference))
    return tuple(result)


def offers_for_item(con, by, item_id, *, state='offered', today=None):
    """(offer, revision) of every latest sealed offer in the state that has this exact item.

    Matched by the identity saved on the line, never by name or size, and never paged: a comparison
    must include offers beyond the visible list page.
    """
    rfq._require(con, by, 'purchases.rfq.view')
    integer(item_id, 'هوية الصنف', 1)
    if state not in STATES:
        raise RfqError('حالة العرض غير صالحة')
    search_sql.register(con)
    where, params = _scope(state, '', words=True, item_id=item_id, today=today)
    return [(row[0], row[1]) for row in con.execute(
        "SELECT s.id,q.id " + _FROM + "WHERE " + where + " ORDER BY s.id", params)]


@dataclass(frozen=True)
class Suggestion:
    kind: str       # supplier, item, code, size, ah, offer or reference
    key: object     # record id or value; a code selection uses item_id=key and code=label
    label: str
    detail: str
    offers: int     # offers in the chosen state that carry it


_KIND_ORDER = ('supplier', 'item', 'code', 'size', 'ah', 'offer', 'reference')
# Text is folded once per distinct saved item snapshot, not once per line.
_FACTS = ("SELECT l.item_snapshot AS snap,{name} AS name,{code} AS code,{size} AS size,{ah} AS ah,"
          "morv_norm({name}) AS name_n,morv_norm({code}) AS code_n,{size_n} AS size_n,{ah_n} AS ah_n "
          "FROM (SELECT DISTINCT item_snapshot FROM supplier_quote_lines WHERE quote_revision_id IN "
          "(SELECT rev FROM o)) l").format(name=_NAME, code=_CODE, size=_SIZE, ah=_AH,
                                           size_n=_compact(_SIZE), ah_n=_compact(_AH))
_LINES = ("SELECT o.id AS oid,l.offered_item_id AS item,f.name,f.code,f.size,f.ah,f.name_n,f.code_n,f.size_n,f.ah_n "
          "FROM o JOIN supplier_quote_lines l ON l.quote_revision_id=o.rev JOIN facts f ON f.snap=l.item_snapshot")


def _source(kind, key, label, detail, norm, base, group, words, rank_text, *, not_in_name=None):
    """One kind of suggestion over `o` (offers) or `ln` (their lines); each key is grouped to appear once."""
    ranked, matched = [], []
    rank = search_sql.rank(norm, rank_text, ranked)
    condition = search_sql.every_word(norm, words, matched)
    if not_in_name:
        condition += f" AND NOT ({search_sql.every_word('ln.name_n', not_in_name, matched)})"
    offers = 'ln.oid' if base == 'ln' else 'o.id'
    # Choose one complete matching snapshot, not independent minima from different snapshots.
    grouped = (f"SELECT min(json_array({rank},{norm},{label},{detail},{key})) AS chosen,"
               f"count(DISTINCT {offers}) AS offers FROM {base} WHERE {condition} GROUP BY {group}")
    sql = (f"SELECT '{kind}' AS kind,json_extract(chosen,'$[4]') AS key,"
           "json_extract(chosen,'$[2]') AS label,json_extract(chosen,'$[3]') AS detail,offers,"
           "json_extract(chosen,'$[0]') AS rank,json_extract(chosen,'$[1]') AS norm "
           f"FROM ({grouped})")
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
    search_sql.register(con)
    where, params = _scope(state, '', words=True)
    text, joined = ' '.join(typed), ''.join(typed)      # ranked on the text without spaces, as sizes are
    sources = [
        _source('supplier', 'o.supplier_id', 'o.supplier', "''", 'o.supplier_norm', 'o', 'o.supplier_id', typed, text),
        _source('item', 'ln.item', 'ln.name', 'ln.code', 'ln.name_n', 'ln', 'ln.item', typed, text),
        _source('code', 'ln.item', 'ln.code', 'ln.name', 'ln.code_n', 'ln', 'ln.item,ln.code_n', typed, text,
                not_in_name=typed),
        *(_source(kind, f'ln.{kind}', f'ln.{kind}', "''", f'ln.{kind}_n', 'ln', f'ln.{kind}_n', typed, joined)
          for kind in ('size', 'ah')),
        _source('offer', 'o.id', 'CAST(o.id AS TEXT)', 'o.supplier', 'CAST(o.id AS TEXT)', 'o', 'o.id', typed, joined),
        _source('reference', 'o.reference', 'o.reference', "''", 'o.reference_n', 'o', 'o.reference_n', typed, joined)]
    order = ' '.join(f"WHEN '{kind}' THEN {n}" for n, kind in enumerate(_KIND_ORDER))
    sql = ("WITH o AS MATERIALIZED (SELECT s.id AS id,q.id AS rev,s.supplier_id AS supplier_id,p.name AS supplier,"
           "p.name_norm AS supplier_norm,q.supplier_reference AS reference,morv_norm(q.supplier_reference) AS reference_n "
           + _FROM + "WHERE " + where + f"), facts AS MATERIALIZED ({_FACTS}), ln AS MATERIALIZED ({_LINES}) "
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
    details = []
    for (lid, lot, snapshot), line in zip(rows, result['lines'], strict=True):
        balance = rfq_identity.balance(con, by, lot)
        if not line.quantity_known:
            balance.update(available=None, verified=False)
        details.append(dict(id=lid, lot_id=lot, item=json.loads(snapshot), balance=balance))
    result.update(offer_id=offer_id,request_id=row[1],independence_reference=row[2],supplier_name=row[3],
                  line_details=details)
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
    for iid, name, qty, known, active, kind in con.execute(
            "SELECT i.id,i.name,l.available_qty,coalesce(json_extract(l.data_json,'$.quantity_known'),1),i.active,i.kind "
            'FROM supplier_quote_lines l '
            'JOIN items i ON i.id=l.offered_item_id WHERE l.quote_revision_id=? ORDER BY l.line_no',
            (revision_id,)):
        previous = grouped.get(iid)
        total = qty + (previous[2] if previous else 0) if known and (not previous or previous[2] is not None) else None
        grouped[iid] = (iid, name, total, bool(active) and kind in item_kinds.STOCKED)
    return tuple(grouped.values())


def identity_for_revision(con, by, revision_id):
    rfq._require(con, by, 'purchases.rfq.view')
    integer(revision_id, 'إصدار العرض', 1)
    row = con.execute('SELECT quote_id FROM supplier_quote_revisions WHERE id=? AND sealed=1', (revision_id,)).fetchone()
    if row is None:
        raise RfqError('العرض غير موجود')
    return row[0]


@dataclass(frozen=True)
class Excluded:
    offer_id: int
    supplier: str
    reason: str


CANCELLED_REQUEST = "مرتبط بطلب عروض ملغى"


def comparison_offers(con, by, item_ids, *, today=None):
    """(offers to compare, excluded): live offers of the items minus those tied to a cancelled request.

    An excluded offer comes back with its reason, so one cancelled request never blocks the eligible ones.
    """
    found: dict[tuple[int, int], None] = {}
    for item_id in item_ids:
        for pair in offers_for_item(con, by, item_id, state='offered', today=today):
            found[pair] = None
    eligible, excluded = [], []
    for offer_id, revision in sorted(found):
        row = con.execute(
            'SELECT p.name, cur.state FROM supplier_quote_revisions q JOIN supplier_quotes s ON s.id=q.quote_id '
            'JOIN suppliers p ON p.id=s.supplier_id LEFT JOIN rfq_revisions r ON r.id=q.rfq_revision_id '
            'LEFT JOIN rfq_requests req ON req.id=r.request_id '
            'LEFT JOIN rfq_revisions cur ON cur.id=req.current_revision_id WHERE q.id=?', (revision,)).fetchone()
        if row and row[1] == 'cancelled':
            excluded.append(Excluded(offer_id, row[0], CANCELLED_REQUEST))
        else:
            eligible.append((offer_id, revision))
    return eligible, excluded
