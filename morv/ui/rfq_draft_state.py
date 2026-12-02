"""Unsaved RFQ editor state and explicit saves through the existing revision services."""
from copy import deepcopy
from dataclasses import replace
from datetime import date, timedelta
import uuid

from morv.core.money import parse_money
from morv.core.rfq import QuoteLine, QuoteTerms, RequestLine, RfqError
from morv.infra import rfq


class RfqDraftState:
    def __init__(self, request=None, headers=None):
        self.original_request = deepcopy(request)
        self.request = deepcopy(request) if request else dict(
            request_id=None, revision_id=None, revision_no=0, number='طلب جديد', state='open',
            issued=date.today().isoformat(), expires=(date.today()+timedelta(days=14)).isoformat(),
            notes='', reason='', lines=[], supplier_ids=[])
        self.original_quotes = deepcopy(headers or {})
        self.quotes = deepcopy(headers or {})
        for quote in self.quotes.values():
            quote['reason'] = ''
        self.initial_request = deepcopy(self.request)
        self.new_defaults = {}
        self.raw = {}
        self.request_raw = {}
        self.errors = {}
        self.keys = {}

    @property
    def request_dirty(self):
        keys = ('issued', 'expires', 'notes', 'lines')
        return (bool(self.request_raw) or any(self.request[k] != self.initial_request[k] for k in keys)
                or sorted(self.request['supplier_ids']) != sorted(self.initial_request['supplier_ids']))

    def quote_dirty(self, sid):
        quote = self.quotes.get(sid)
        baseline = self.original_quotes.get(sid, self.new_defaults.get(sid))
        changed = quote and {k: v for k, v in quote.items() if k != 'reason'} != {
            k: v for k, v in (baseline or {}).items() if k != 'reason'}
        return bool(quote and (changed or any(k[0] == sid for k in self.raw)
                              or any(k[0] == sid for k in self.errors)))

    @property
    def dirty(self):
        return self.request_dirty or any(self.quote_dirty(sid) for sid in self.quotes)

    def quote(self, sid):
        if sid not in self.quotes:
            self.quotes[sid] = dict(id=None, rfq_revision_id=self.request['revision_id'], supplier_id=sid,
                                    reference='', issued=date.today().isoformat(), expires=self.request['expires'],
                                    terms=QuoteTerms(), reason='', state='offered', lines=())
            self.new_defaults[sid] = deepcopy(self.quotes[sid])
        return self.quotes[sid]

    def lines(self, sid, request_line_id):
        quote = self.quotes.get(sid)
        return tuple(ln for ln in quote['lines'] if ln.request_line_id == request_line_id) if quote else ()

    def add_lot(self, sid, request_line_id, *, quantity=None):
        if self.request['request_id'] is None or self.request_dirty:
            raise RfqError('احفظ تغييرات الطلب أولًا قبل إدخال عروض الموردين')
        need = next(ln for ln in self.request['lines'] if ln['id'] == request_line_id)
        line = QuoteLine(request_line_id, uuid.uuid4().hex, need['qty'] if quantity is None else quantity)
        quote = self.quote(sid)
        quote['lines'] = (*quote['lines'], line)
        return line

    def replace_line(self, sid, old, new):
        quote = self.quote(sid)
        quote['lines'] = tuple(new if ln.lot_key == old.lot_key and ln.request_line_id == old.request_line_id
                               else ln for ln in quote['lines'])

    def set_cell(self, sid, request_line_id, part, text):
        lines = self.lines(sid, request_line_id)
        if len(lines) > 1:
            raise RfqError('اختر دفعة محددة من تفاصيل السطر')
        line = lines[0] if lines else self.add_lot(sid, request_line_id)
        key = (sid, line.lot_key, part)
        self.raw[key] = text
        try:
            if part == 0:
                new = replace(line, unit_price=parse_money(text) if text.strip() else None)
            elif part == 1:
                new = replace(line, available_qty=int(text))
            else:
                new = replace(line, dot=text.strip() or None)
            new.validate()
        except (ValueError, TypeError) as error:
            self.errors[key] = str(error)
            return False
        self.replace_line(sid, line, new)
        self.raw.pop(key, None)
        self.errors.pop(key, None)
        return True

    def add_item(self, item_id, name, qty, minimum_year=None, notes=''):
        line = RequestLine(uuid.uuid4().hex, item_id, qty, minimum_year, notes)
        line.validate()
        if any(self.quote_dirty(sid) for sid in self.quotes):
            raise RfqError('احفظ عروض الموردين أو تراجع عنها قبل تغيير بنية الطلب')
        self.request['lines'].append(dict(id=-len(self.request['lines'])-1, key=line.key, item_id=item_id,
                                          qty=qty, minimum_year=minimum_year, notes=notes,
                                          item_snapshot=dict(id=item_id, name=name)))

    def key(self, target, payload):
        signature = repr(payload)
        if target not in self.keys or self.keys[target][0] != signature:
            self.keys[target] = (signature, uuid.uuid4().hex)
        return self.keys[target][1]

    def save_request(self, con, user, reason):
        if self.request_raw:
            raise RfqError('صحح كميات الطلب غير الصالحة أولًا؛ القيم المكتوبة محفوظة في المسودة')
        if any(self.quote_dirty(sid) for sid in self.quotes):
            raise RfqError('احفظ عروض الموردين أو تراجع عنها قبل حفظ إصدار طلب جديد')
        r = self.request
        payload = dict(issued=r['issued'], expires=r['expires'], notes=r['notes'], reason=reason,
                       request_id=r['request_id'], expected_revision=r['revision_id'],
                       supplier_ids=tuple(r['supplier_ids']), lines=tuple(
                           RequestLine(ln['key'], ln['item_id'], ln['qty'], ln['minimum_year'], ln['notes'])
                           for ln in r['lines']))
        saved = rfq.save_request(con, user, request_key=self.key('request', payload), **payload)
        current = rfq.get_request(con, user, saved.request_id)
        self.__init__(current)
        return saved

    def save_quotes(self, con, user):
        if self.request_dirty or self.request['request_id'] is None:
            raise RfqError('احفظ الطلب أولًا قبل حفظ عروض الموردين')
        if self.errors or self.raw:
            raise RfqError('صحح المدخلات غير الصالحة قبل الحفظ؛ لم تُفقد القيم المكتوبة')
        dirty = [sid for sid in self.quotes if self.quote_dirty(sid)]
        payloads = {}
        for sid in dirty:
            q = self.quotes[sid]
            q['terms'].validate()
            for line in q['lines']:
                line.validate()
            original = self.original_quotes.get(sid)
            payloads[sid] = dict(rfq_revision_id=self.request['revision_id'], supplier_id=sid,
                                 reference=q['reference'], issued=q['issued'], expires=q['expires'],
                                 reason=q['reason'], terms=q['terms'], lines=tuple(q['lines']),
                                 expected_quote=original['id'] if original else None)
        saved_ids = []
        for sid, payload in payloads.items():
            try:
                saved = rfq.save_quote(con, user, request_key=self.key(sid, payload), **payload)
                current = rfq.get_quote(con, user, saved.revision_id)
            except Exception as error:
                return saved_ids, (sid, str(error))
            self.quotes[sid] = current
            self.original_quotes[sid] = deepcopy(current)
            self.quotes[sid]['reason'] = ''
            self.keys.pop(sid, None)
            saved_ids.append(sid)
        return saved_ids, None
