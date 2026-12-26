"""Stable offer identities, shared quantity ceilings and atomic supplier availability confirmations."""
from morv.core.rfq import RfqError, decode_line, integer, text
from morv.infra.db.connection import transaction
from morv.infra.rfq import _hash, _json, _key, _require
from morv.infra.users import audit


def enabled(con):
    version = con.execute('SELECT max(version) FROM schema_migrations').fetchone()[0]
    if version < 59:
        return False
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='supplier_quotes'").fetchone():
        raise RfqError('مخطط هوية العروض غير مكتمل')
    return True


def prepare(con, by, revision_id, supplier_id, lines, items, *, independence_reference=None, existing_quote=None):
    _require(con, by, 'purchases.rfq.quotes')
    if not con.in_transaction:
        raise RfqError('تهيئة الهوية تتطلب معاملة المصدر')
    if independence_reference is not None:
        independence_reference = text(independence_reference, 'دليل استقلال الإتاحة', required=True)
        if len(independence_reference) < 3:
            raise RfqError('اكتب دليل استقلال كميات العرض')
    row = con.execute('SELECT id,independence_reference FROM supplier_quotes WHERE legacy_rfq_revision_id=? AND supplier_id=?',
                      (revision_id, supplier_id)).fetchone()
    if existing_quote is not None:
        integer(existing_quote, 'هوية العرض', 1)
        row = con.execute('SELECT id,independence_reference FROM supplier_quotes WHERE id=? AND supplier_id=?',
                          (existing_quote,supplier_id)).fetchone()
        if row is None:
            raise RfqError('هوية العرض لا تخص المورد')
        if independence_reference is None:
            independence_reference = row[1]
    quote = row[0] if row else con.execute(
        'INSERT INTO supplier_quotes(supplier_id,legacy_rfq_revision_id,independence_reference) VALUES(?,?,?)',
        (supplier_id, revision_id, independence_reference)).lastrowid
    if row and row[1] != independence_reference:
        raise RfqError('لا يتغير دليل استقلال العرض بتعديل إصداره')
    if not row and independence_reference:
        audit(con, by, 'rfq.offer.independent', 'supplier_quote', quote, independence_reference)
    scope = f'quote:{quote}' if independence_reference else 'shared'
    lots = []
    quantities = {}
    for line in lines:
        item = line.offered_item_id or items[line.request_line_id]
        con.execute('INSERT OR IGNORE INTO supplier_availability_groups(supplier_id,item_id,scope_key) VALUES(?,?,?)',
                    (supplier_id, item, scope))
        group = con.execute("SELECT id FROM supplier_availability_groups WHERE supplier_id=? AND item_id=? AND scope_key=?",
                            (supplier_id, item, scope)).fetchone()[0]
        raw_source = _json([line.request_line_id, line.lot_key, item, line.dot or ''])
        found = con.execute('SELECT id FROM supplier_quote_lots WHERE quote_id=? AND source_key=?',
                            (quote, raw_source)).fetchone()
        source = _json([line.request_line_id, line.lot_key, item, line.dot_key()])
        if not found:
            previous = con.execute('SELECT l.lot_id,l.data_json FROM supplier_quote_lines l '
                                   'JOIN supplier_quote_revisions r ON r.id=l.quote_revision_id '
                                   'WHERE r.quote_id=? AND r.sealed=1 AND l.request_line_id IS ? '
                                   'AND l.lot_key=? AND l.offered_item_id=?',
                                   (quote, line.request_line_id, line.lot_key, item))
            candidates = {lot_id for lot_id, data in previous if decode_line(data).dot_key() == line.dot_key()}
            if len(candidates) > 1:
                raise RfqError('توجد دفعات سابقة متطابقة في رمز DOT؛ احتفظ بالرمز المسجل أو راجع الإتاحة')
            if candidates:
                found = (next(iter(candidates)),)
        lot = found[0] if found else con.execute(
            'INSERT INTO supplier_quote_lots(quote_id,group_id,item_id,source_key) VALUES(?,?,?,?)',
            (quote, group, item, source)).lastrowid
        lots.append((lot, group, line.available_qty, line.quantity_known, bool(found)))
        if line.quantity_known:
            quantities[group] = quantities.get(group, 0) + line.available_qty
    for lot, group, qty, known, existing in lots:
        if not known or existing:
            continue
        previous = con.execute('SELECT group_ceiling,verified FROM supplier_availability_changes WHERE group_id=? ORDER BY id DESC LIMIT 1', (group,)).fetchone()
        ceiling, verified = previous if previous else (quantities[group], 1)
        con.execute('INSERT INTO supplier_availability_changes(lot_id,group_id,mode,quantity,lot_ceiling,group_ceiling,verified,request_key,payload_hash,reason,user_id) '
                    "VALUES(?,?,'initial',?,?,?,?,?,?,'Initial recorded offer availability',?)",
                    (lot, group, qty, qty, ceiling, verified, f'rfq-initial-lot-{lot}', _hash(lot, qty), by.id))
    return quote, [lot for lot, *_ in lots]


def require_quantity_confirmations(con, quote, lines, lots, updates):
    """A previously unknown quantity cannot acquire confirmed stock from an edited number alone."""
    confirmed = {lot for lot, _, _ in updates}
    for line, lot in zip(lines, lots, strict=True):
        if not line.quantity_known:
            continue
        # A commercial row can change its technical lot identity when its item or DOT is corrected.
        prior_key = con.execute('SELECT l.lot_id,l.data_json FROM supplier_quote_lines l '
                                'JOIN supplier_quote_revisions r ON r.id=l.quote_revision_id '
                                'WHERE r.quote_id=? AND r.sealed=1 AND l.lot_key=? '
                                'ORDER BY r.revision_no DESC LIMIT 1', (quote, line.lot_key)).fetchone()
        if prior_key and prior_key[0] != lot and not decode_line(prior_key[1]).quantity_known:
            raise RfqError('احفظ تغيير هوية السطر والكمية غير محددة أولًا، ثم أكد الكمية مع المورد')
        previous = con.execute('SELECT data_json FROM supplier_quote_lines WHERE lot_id=? '
                               'ORDER BY quote_revision_id DESC LIMIT 1', (lot,)).fetchone()
        if previous and not decode_line(previous[0]).quantity_known and lot not in confirmed:
            raise RfqError('أكد الكمية مع المورد عند حفظ إصدار العرض')


def balance(con, by, lot_id):
    _require(con, by, 'purchases.rfq.view')
    integer(lot_id, 'دفعة العرض', 1)
    row = con.execute('SELECT lot_id,group_id,used,group_used,lot_ceiling,group_ceiling,lot_verified,group_verified '
                      'FROM supplier_lot_availability WHERE lot_id=?', (lot_id,)).fetchone()
    if row is None:
        raise RfqError('دفعة العرض غير موجودة')
    latest = con.execute('SELECT max(id) FROM supplier_availability_changes WHERE group_id=?', (row[1],)).fetchone()[0]
    free = max(0, min(row[4]-row[2], row[5]-row[3])) if row[6] and row[7] else None
    return dict(lot_id=row[0], group_id=row[1], used=row[2], group_used=row[3], lot_ceiling=row[4],
                group_ceiling=row[5], verified=bool(row[6] and row[7]), available=free, token=(latest,row[2],row[3]))


def confirm(con, by, *, lot_id, mode, quantity, expected_token, request_key, reason, expected_revision=None):
    """Balance replaces confirmed free units; add increments the existing ceiling."""
    with transaction(con):
        return _confirm_in_transaction(con, by, lot_id=lot_id, mode=mode, quantity=quantity,
            expected_token=expected_token, request_key=request_key, reason=reason,
            expected_revision=expected_revision)


def _confirm_in_transaction(con, by, *, lot_id, mode, quantity, expected_token, request_key, reason, expected_revision=None):
    if not con.in_transaction:
        raise RfqError("تأكيد الإتاحة يحتاج معاملة مفتوحة")
    _require(con, by, 'purchases.rfq.quotes')
    integer(lot_id, 'دفعة العرض', 1)
    integer(quantity, 'الكمية المؤكدة')
    reason = text(reason, 'مرجع تأكيد المورد', required=True)
    if len(reason) < 3 or mode not in ('balance', 'add'):
        raise RfqError('حدد تأكيد الرصيد الحر أو إضافة كمية ومرجع تأكيد المورد')
    key = _key(request_key)
    digest = _hash('availability', lot_id, mode, quantity, expected_token, reason)
    if expected_revision is not None:
        integer(expected_revision, 'إصدار العرض', 1)
        digest = _hash(digest, expected_revision)
    old = con.execute('SELECT id,payload_hash FROM supplier_availability_changes WHERE request_key=?', (key,)).fetchone()
    if old:
        if old[1] != digest:
            raise RfqError('مفتاح الطلب سبق استخدامه بمحتوى مختلف')
        return old[0]
    if expected_revision is not None:
        pinned = con.execute(
            'SELECT 1 FROM supplier_quote_lines l JOIN supplier_quote_revisions q ON q.id=l.quote_revision_id '
            'WHERE l.lot_id=? AND q.id=? AND q.sealed=1 AND q.state=\'offered\' AND q.revision_no='
            '(SELECT max(revision_no) FROM supplier_quote_revisions WHERE quote_id=q.quote_id AND sealed=1)',
            (lot_id, expected_revision)).fetchone()
        if pinned is None:
            raise RfqError('تغير إصدار العرض أو سُحب؛ افتح العرض الحالي من جديد')
    latest_line = con.execute(
        'SELECT l.data_json FROM supplier_quote_lines l JOIN supplier_quote_revisions q ON q.id=l.quote_revision_id '
        'WHERE l.lot_id=? AND q.sealed=1 ORDER BY q.revision_no DESC LIMIT 1', (lot_id,)).fetchone()
    if latest_line and not decode_line(latest_line[0]).quantity_known:
        raise RfqError('حدد الكمية في إصدار جديد من العرض أولًا')
    current = balance(con, by, lot_id)
    if current['token'] != expected_token:
        raise RfqError('تغير رصيد المجموعة المشتركة؛ أعد تحميله')
    if mode == 'add' and not current['verified']:
        raise RfqError('الإتاحة التاريخية ملتبسة؛ أكد الرصيد الحر أولًا')
    lot_base = current['used'] if mode == 'balance' else current['lot_ceiling']
    group_base = current['group_used'] if mode == 'balance' else current['group_ceiling']
    lot_ceiling, group_ceiling = lot_base+quantity, group_base+quantity
    integer(lot_ceiling, 'سقف الدفعة')
    integer(group_ceiling, 'سقف المجموعة')
    saved = con.execute('INSERT INTO supplier_availability_changes(lot_id,group_id,mode,quantity,lot_ceiling,group_ceiling,verified,request_key,payload_hash,reason,user_id) '
                        'VALUES(?,?,?,?,?,?,1,?,?,?,?)',
                        (lot_id, current['group_id'], mode, quantity, lot_ceiling, group_ceiling, key, digest, reason, by.id)).lastrowid
    audit(con, by, 'rfq.availability', 'supplier_quote_lot', lot_id, _json(dict(mode=mode, quantity=quantity, reason=reason)))
    return saved


def confirm_revision_quantities(con, by, *, previous, revision, updates, request_key):
    """Confirm free quantities in the same transaction as a new revision."""
    if not con.in_transaction:
        raise RfqError('تحديث الكمية يحتاج معاملة إصدار العرض')
    groups = set()
    for lot, token, quantity in updates:
        if con.execute('SELECT 1 FROM supplier_quote_lines WHERE quote_revision_id=? AND lot_id=?',
                       (previous, lot)).fetchone() is None:
            raise RfqError('الكمية المؤكدة لا تخص الإصدار السابق')
        current = con.execute('SELECT data_json FROM supplier_quote_lines WHERE quote_revision_id=? AND lot_id=?',
                              (revision, lot)).fetchone()
        if current is None or not (line := decode_line(current[0])).quantity_known or line.available_qty != quantity:
            raise RfqError('الكمية المؤكدة لا تطابق السطر المحفوظ')
        snapshot = balance(con, by, lot)
        if snapshot['token'] != token:
            raise RfqError('تغير رصيد المورد؛ افتح العرض مجددًا قبل تأكيد الكمية')
        if snapshot['group_id'] in groups:
            raise RfqError('أكثر من دفعة للصنف نفسه تشترك في الإتاحة؛ أكد كمية دفعة واحدة في كل حفظ')
        groups.add(snapshot['group_id'])
    for lot, token, quantity in updates:
        _confirm_in_transaction(con, by, lot_id=lot, mode='balance', quantity=quantity,
            expected_token=token, request_key='quote-qty-'+_hash(request_key, lot),
            reason='تأكيد المستخدم لكمية المورد عند حفظ إصدار العرض', expected_revision=revision)


def context(con, request_id, revision_id, offers):
    if not con.in_transaction:
        raise RfqError('تثبيت سياق المقارنة يتطلب معاملة الاعتماد')
    cycle = con.execute('INSERT INTO comparison_cycles(source_request_id) VALUES(?)', (request_id,)).lastrowid
    con.execute('INSERT INTO comparison_needs(cycle_id,legacy_line_id,item_id,qty,minimum_year,item_snapshot) '
                'SELECT ?,id,item_id,qty,minimum_year,item_snapshot FROM rfq_lines WHERE revision_id=?', (cycle, revision_id))
    for offer in offers:
        con.execute('INSERT INTO comparison_offers(cycle_id,quote_revision_id) VALUES(?,?)', (cycle, offer.quote_id))
        con.execute('INSERT INTO comparison_matches(cycle_id,need_id,quote_line_id,lot_token,group_token,lot_used,group_used) '
                    'SELECT ?,n.id,l.id,(SELECT max(id) FROM supplier_availability_changes WHERE lot_id=v.lot_id), '
                    '(SELECT max(id) FROM supplier_availability_changes WHERE group_id=v.group_id),v.used,v.group_used '
                    'FROM supplier_quote_lines l JOIN comparison_needs n ON n.legacy_line_id=l.request_line_id '
                    'JOIN supplier_lot_availability v ON v.lot_id=l.lot_id WHERE n.cycle_id=? AND l.quote_revision_id=?', (cycle, cycle, offer.quote_id))
    con.execute('UPDATE comparison_cycles SET sealed=1 WHERE id=?', (cycle,))
    return cycle, dict(con.execute('SELECT quote_line_id,need_id FROM comparison_matches WHERE cycle_id=?', (cycle,)))
