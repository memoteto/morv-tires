"""Adapt pinned supplier offers to the existing comparison engine and atomic award storage."""
from dataclasses import dataclass, replace
from datetime import date
import json

from morv.core.rfq import RfqError, decode_line, decode_terms, integer, text
from morv.core.rfq_compare import Need, Offer, Pick, build_plan
from morv.infra import rfq, rfq_awards
from morv.infra.db.connection import read_snapshot, transaction
from morv.infra.rfq_pricing import price_basket


@dataclass(frozen=True)
class Comparison:
    selection: tuple
    needs: tuple
    offers: tuple
    items: dict
    sources: dict
    matches: tuple
    token: str
    today: str
    metadata: dict
    need_items: dict
    need_sources: tuple
    payable_only: bool = False


def _arguments(selection, needs, matches):
    selection = tuple(sorted((integer(a, 'العرض', 1), integer(b, 'الإصدار', 1)) for a, b in selection))
    if not selection or len(dict(selection)) != len(selection):
        raise RfqError('حدد عرضًا واحدًا على الأقل دون تكرار')
    wanted = []
    for i, spec in enumerate(needs,1):
        if not isinstance(spec,(tuple,list)) or len(spec) not in (3,4):
            raise RfqError('بيانات الاحتياج غير صالحة')
        item, qty, year = spec[:3]
        wanted.append(Need(i,integer(item,'الصنف',1),integer(qty,'الكمية المطلوبة',1),
            None if year is None else integer(year,'سنة التصنيع',2000,2099),
            text(spec[3],'اشتراطات الاحتياج',maximum=5000) if len(spec)==4 else ''))
    needs = tuple(wanted)
    matches = tuple(sorted((integer(line, 'دفعة العرض', 1), integer(need, 'الاحتياج', 1))
                           for line, need in matches))
    if len(dict(matches)) != len(matches):
        raise RfqError('لا تربط دفعة العرض باحتياجين')
    return selection, needs, matches


def load(con, by, selection, needs=(), matches=(), *, source_needs=(), today=None, advisory=False, only_item=None):
    selection, needs, matches = _arguments(selection, needs, matches)
    source_needs = tuple(source_needs)
    with read_snapshot(con):
        return _load(con, by, selection, needs, matches, today or date.today().isoformat(), source_needs,
                     advisory=advisory, only_item=only_item)


def _load(con, by, selection, needs, matches, today, source_needs=(), *, advisory=False, only_item=None):
    rfq._require(con, by, 'purchases.rfq.view')
    slots = ','.join('?' for _ in selection)
    headers = con.execute(
        f'SELECT s.id,q.id,s.supplier_id,p.name,q.terms_json,q.state,q.expires_on,s.independence_reference,'
        f'r.request_id,current.id,current.state,q.supplier_reference,q.issued_on FROM supplier_quotes s '
        f'JOIN supplier_quote_revisions q ON q.quote_id=s.id JOIN suppliers p ON p.id=s.supplier_id '
        f'LEFT JOIN rfq_revisions r ON r.id=q.rfq_revision_id LEFT JOIN rfq_requests req ON req.id=r.request_id '
        f'LEFT JOIN rfq_revisions current ON current.id=req.current_revision_id '
        f'WHERE s.id IN ({slots}) AND q.sealed=1 AND q.id=(SELECT n.id FROM supplier_quote_revisions n '
        f'WHERE n.quote_id=s.id AND n.sealed=1 ORDER BY n.revision_no DESC LIMIT 1) ORDER BY s.id',
        tuple(identity for identity, _ in selection)).fetchall()
    if tuple((r[0], r[1]) for r in headers) != selection:
        raise RfqError('تغير إصدار عرض محدد أو اختفى؛ أعد اختياره صراحة من القائمة')
    if any(r[10] == 'cancelled' for r in headers):
        raise RfqError('يوجد عرض مرتبط بطلب ملغى؛ لا يعاد استخدام إتاحته تلقائيًا')
    revisions = tuple(r[1] for r in headers)
    rows = con.execute(
        f'SELECT l.id,l.quote_revision_id,l.data_json,l.item_snapshot,l.lot_id,v.group_id,v.used,v.group_used,'
        f'v.lot_ceiling,v.group_ceiling,v.lot_verified,v.group_verified,'
        f'(SELECT max(id) FROM supplier_availability_changes WHERE lot_id=v.lot_id),'
        f'(SELECT max(id) FROM supplier_availability_changes WHERE group_id=v.group_id) '
        f'FROM supplier_quote_lines l JOIN supplier_lot_availability v ON v.lot_id=l.lot_id '
        f'WHERE l.quote_revision_id IN ({slots}) ORDER BY l.quote_revision_id,l.line_no', revisions).fetchall()
    if only_item is not None:      # a one-item comparison never sees, prices or links any other item
        rows = [row for row in rows if json.loads(row[3])['id'] == only_item]
    catalog = {json.loads(row[3])['id']: json.loads(row[3]) for row in rows}
    items = rfq._items(con, tuple({n.item_id for n in needs})) if needs else catalog
    by_need = {n.request_line_id: n for n in needs}
    source_needs = tuple(sorted((integer(key,'الاحتياج',1),integer(line,'سطر الطلب المصدر',1))
                                for key,line in source_needs))
    if len(dict(source_needs))!=len(source_needs) or len({line for _,line in source_needs})!=len(source_needs):
        raise RfqError('مصدر احتياج مكرر')
    need_items = {n.request_line_id:dict(items[n.item_id]) for n in needs}
    origins = []
    if source_needs:
        origin_slots = ','.join('?' for _ in source_needs)
        source_rows = con.execute(
            f'SELECT l.id,l.item_id,l.item_snapshot,r.request_id,r.id,cur.id,cur.state '
            f'FROM rfq_lines l JOIN rfq_revisions r ON r.id=l.revision_id JOIN rfq_requests req ON req.id=r.request_id '
            f'JOIN rfq_revisions cur ON cur.id=req.current_revision_id WHERE l.id IN ({origin_slots})',
            tuple(line for _,line in source_needs)).fetchall()
        found = {r[0]:r for r in source_rows}
        for key,line_id in source_needs:
            origin = found.get(line_id)
            if key not in by_need or origin is None or origin[1]!=by_need[key].item_id:
                raise RfqError('مصدر الاحتياج لا يطابق الصنف المطلوب')
            if origin[4]!=origin[5] or origin[6]!='open':
                raise RfqError('تغير طلب مصدر الاحتياج أو ألغي؛ أعد استيراده صراحة')
            need_items[key] = json.loads(origin[2])
            origins.append((key,*origin[:2],*origin[3:]))

    explicit = dict(matches)
    if set(explicit) - {r[0] for r in rows} or set(explicit.values()) - set(by_need):
        raise RfqError('ربط الدفعات لا يخص مصادر المقارنة أو احتياجها')
    suppliers = tuple(sorted({h[2] for h in headers if h[7] is None}))
    supplier_slots = ','.join('?' for _ in suppliers)
    commitments = con.execute(
        f'SELECT q.quote_id,q.supplier_id,s.independence_reference,a.id,a.qty,'
        f'(SELECT coalesce(sum(qty),0) FROM rfq_award_cancellations WHERE award_line_id=a.id),'
        f'(SELECT coalesce(sum(p.qty),0) FROM purchase_rfq_links k JOIN purchase_lines p '
        f'ON p.id=k.purchase_line_id WHERE k.award_line_id=a.id) FROM rfq_award_lines a '
        f'JOIN rfq_awards award ON award.id=a.award_id JOIN supplier_quote_lines l ON l.id=a.quote_line_id '
        f'JOIN supplier_quote_revisions q ON q.id=l.quote_revision_id JOIN supplier_quotes s ON s.id=q.quote_id '
        f'WHERE award.sealed=1 AND s.independence_reference IS NULL AND q.supplier_id IN ({supplier_slots}) ORDER BY a.id', suppliers).fetchall() if suppliers else []
    blocked = {h[1] for h in headers if not h[7] and any(
        c[0] != h[0] and c[1] == h[2] and not c[2] and c[4] > c[5]+c[6] for c in commitments)}
    grouped, links, sources = {}, [], {}
    for row in rows:
        lid, revision, raw, snapshot, lot, group, used, group_used, ceiling, group_ceiling, verified, group_verified, lot_token, group_token = row
        line = decode_line(raw)
        item = json.loads(snapshot)['id']
        candidates = [n.request_line_id for n in needs if n.item_id == item]
        target = explicit.get(lid, candidates[0] if len(candidates) == 1 else None)
        source_item = json.loads(snapshot)
        changed_spec = target is not None and any(source_item.get(key) != need_items[target].get(key)
                                                  for key in ('kind','brand','model','attrs'))
        if target is not None and (item != by_need[target].item_id or changed_spec):
            if lid not in explicit:
                target = None
            elif line.conformity != 'match':
                raise RfqError('البديل أو المواصفات المتغيرة تحتاج ربطًا صريحًا وعرضًا مؤكد المطابقة')
        confirmed = line.quantity_known and bool(verified and group_verified)
        free = max(0, min(ceiling-used, group_ceiling-group_used)) if confirmed and revision not in blocked else 0
        # Advisory pricing uses the recorded quote, not a promise of free supplier stock.
        capacity = (group, max(0, (group_ceiling or 0)-group_used))
        if advisory:
            free = line.available_qty
            capacity = (lid, line.available_qty)
        sources[lid] = dict(revision_id=revision, lot=lot, group=group, lot_token=lot_token, group_token=group_token,
                            used=used, group_used=group_used, item=json.loads(snapshot), line=line,
                            available=free, verified=line.quantity_known and (advisory or confirmed),
                            blocked=not advisory and revision in blocked)
        if target is not None:
            grouped.setdefault(revision, []).append((lid, replace(line, request_line_id=target,
                available_qty=min(line.available_qty, free)), capacity))
            links.append((lid, target))
    offers = []
    for header in headers:
        identity, revision, supplier, name, terms, state, expires, independent, *_ = header
        lines = grouped.get(revision, [])
        offers.append(Offer(revision, supplier, f'{name} · عرض {identity}', decode_terms(terms),
            tuple(r[1] for r in lines), tuple(r[0] for r in lines), state, expires,
            supplier if advisory or not independent else None, tuple(r[2] for r in lines)))
    payable_only = advisory and any(
        line.deductible is None for offer in offers if offer.terms.price_mode in ('inclusive', 'exclusive')
        for line in offer.lines if line.available_qty and line.unit_price is not None)
    if payable_only:
        # Rank every candidate on the same cash basis; keep the sealed source lines unchanged.
        offers = [replace(offer, lines=tuple(replace(line, deductible=False) for line in offer.lines))
                  if offer.terms.price_mode in ('inclusive', 'exclusive') else offer for offer in offers]
    stamp = [(lid, v['lot_token'], v['group_token'], v['used'], v['group_used']) for lid, v in sources.items()]
    token = rfq._hash('advisory-comparison-v1' if advisory else 'comparison-v1', selection, [(n.item_id,n.qty,n.minimum_year,n.notes) for n in needs],
                      sorted(links), stamp, commitments, need_items, origins, [tuple(h[8:]) for h in headers], today)
    return Comparison(selection, needs, tuple(offers), items, sources, tuple(sorted(links)), token, today,
        {h[1]:dict(offer_id=h[0],reference=h[11],issued=h[12],expires=h[6],independence=h[7]) for h in headers},
        need_items, source_needs, payable_only)


def approve(con, by, *, selection, needs, matches=(), expected_token, request_key, method, picks,
            reason='', source_needs=(), today=None):
    rfq._require(con, by, 'purchases.rfq.approve')
    selection, wanted, matches = _arguments(selection, needs, matches)
    source_needs = tuple(source_needs)
    if not wanted or method not in rfq_awards.METHODS:
        raise RfqError('حدد الاحتياج وطريقة الاختيار')
    key = rfq._key(request_key)
    reason = text(reason, 'سبب الاعتماد')
    picks = tuple(sorted((integer(lid, 'دفعة العرض', 1), integer(qty, 'الكمية المختارة', 1)) for lid, qty in picks))
    digest = rfq._hash('comparison-approve-v1', selection, [(n.item_id,n.qty,n.minimum_year,n.notes) for n in wanted],
                       matches, tuple(sorted(source_needs)), expected_token, method, picks, reason)
    with transaction(con):
        replay = rfq._replay(con, 'rfq_awards', key, digest)
        if replay:
            return rfq_awards.AwardSaved(replay, 1, True)
        data = _load(con, by, selection, wanted, matches, today or date.today().isoformat(), source_needs)
        if data.token != expected_token:
            raise RfqError('تغيرت مصادر المقارنة أو الإتاحة؛ أعد الحساب قبل الاعتماد')
        where = {lid:(oi,li) for oi,o in enumerate(data.offers) for li,lid in enumerate(o.line_ids)}
        if any(lid not in where for lid, _ in picks):
            raise RfqError('الاختيار لا يخص مصادر المقارنة والاحتياج')
        plan = build_plan(data.needs, data.offers, [Pick(*where[lid],qty) for lid,qty in picks], price_basket, data.today)
        if any(data.offers[index].terms.unmodeled_conditions.strip() for index,_ in plan.baskets):
            raise RfqError('شروط العرض غير ممثلة حسابيًا؛ راجع إصدار العرض قبل الاعتماد')
        note = rfq_awards._search_note(method, data.needs, data.offers, plan, data.today,require_proof=True)
        if method == 'suggestion' and note['best_economic'] != plan.economic:
            raise RfqError('تغير اقتراح الشراء؛ أعد الحساب أو اختر الطريقة اليدوية')
        if (method == 'manual' or not plan.complete or plan.warnings) and len(reason) < 3:
            raise RfqError('اكتب سبب الاختيار اليدوي أو النقص أو التنبيهات')
        cycle = con.execute('INSERT INTO comparison_cycles DEFAULT VALUES').lastrowid
        actual_needs = {}
        for need in data.needs:
            actual_needs[need.request_line_id] = con.execute(
                'INSERT INTO comparison_needs(cycle_id,legacy_line_id,item_id,qty,minimum_year,item_snapshot) VALUES(?,?,?,?,?,?)',
                (cycle,dict(data.need_sources).get(need.request_line_id),need.item_id,need.qty,need.minimum_year,
                 rfq._json({**data.need_items[need.request_line_id],'need_notes':need.notes}))).lastrowid
        for offer in data.offers:
            con.execute('INSERT INTO comparison_offers(cycle_id,quote_revision_id) VALUES(?,?)', (cycle,offer.quote_id))
        stored_matches = {}
        for lid, target in data.matches:
            source = data.sources[lid]
            need_id = actual_needs[target]
            con.execute('INSERT INTO comparison_matches(cycle_id,need_id,quote_line_id,lot_token,group_token,lot_used,group_used) '
                        'VALUES(?,?,?,?,?,?,?)',(cycle,need_id,lid,source['lot_token'],source['group_token'],source['used'],source['group_used']))
            stored_matches[lid] = need_id
        con.execute('UPDATE comparison_cycles SET sealed=1 WHERE id=?', (cycle,))
        return rfq_awards._store_plan(con,by,request_id=None,expected_revision=None,number=1,expected_award=None,
            key=key,digest=digest,method=method,plan=plan,note=note,reason=reason,offers=data.offers,
            cycle=cycle,matches=stored_matches)
