"""Receive an approved RFQ basket as a purchase invoice, in full or in partial deliveries."""
from dataclasses import dataclass, replace
import json

from morv.core import item_kinds
from morv.core.rfq import RfqError, decode_line, decode_terms, integer, text
from morv.infra import settings
from morv.infra.db.connection import transaction
from morv.infra.purchasing import (PostedInvoice, PurchaseError, PurchaseLine, PurchaseRequest, compute_allocations,
                                  compute_line_taxes, post_invoice_in_transaction)
from morv.infra.rfq import _hash, _key, _require
from morv.infra.rfq_pricing import financial_segments, price_basket
from morv.infra.users import audit, require


@dataclass(frozen=True)
class Converted:
    invoice: PostedInvoice
    pieces: int


def convert(con, by, *, award_id, quote_id, request_key, supplier_invoice_no, invoice_date, received_date,
            receipts, dots=None, notes=None, expected_preview=None):
    """Post one delivery of an approved basket re-priced here; receipts are (award_line_id, qty)."""
    _require(con, by, "purchases.rfq.view")
    integer(award_id, "الاعتماد", 1)
    integer(quote_id, "عرض المورد", 1)
    key = _key(request_key)
    invoice_no = text(supplier_invoice_no, "رقم فاتورة المورد", required=True, maximum=100)
    receipts = tuple((integer(a, "سطر الاعتماد", 1), integer(b, "الكمية", 1)) for a, b in receipts)
    if not receipts or len({a for a, _ in receipts}) != len(receipts):
        raise RfqError("اختر كمية مستلمة واحدة على الأقل لكل سطر مرة واحدة")
    dots = dict(dots or {})
    digest = _hash("convert", award_id, quote_id, sorted(receipts), invoice_no, invoice_date, received_date,
                   sorted(dots.items()), notes)
    with transaction(con):
        _require(con, by, 'purchases.rfq.view')
        require(con, by, 'purchases.post', PurchaseError)
        old = con.execute("SELECT id, number, total FROM purchase_invoices WHERE request_key=?", (key,)).fetchone()
        if old:
            hashes = {r[0] for r in con.execute(
                "SELECT l.context_hash FROM purchase_rfq_links l JOIN purchase_lines p ON p.id=l.purchase_line_id "
                "WHERE p.invoice_id=?", (old[0],))}
            if hashes != {digest}:
                raise RfqError("مفتاح الطلب سبق استخدامه بمحتوى مختلف")
            return Converted(PostedInvoice(old[0], old[1], old[2], True), 0)
        basket = _basket(con, award_id, quote_id)
        _check_due_basis(basket, invoice_date, received_date)
        if expected_preview is not None:
            current = preview(con, by, award_id=award_id, quote_id=quote_id, receipts=receipts, dots=dots)
            if current['token'] != expected_preview:
                raise RfqError('تغير الاستلام أو الإلغاء أو أساس الفاتورة؛ راجع المعاينة مجددًا')
        terms = basket["terms"]
        enabled = check_receipt_terms(con, terms, basket["price"])
        pieces, discount, freight = _receipt_pieces(con, basket, receipts, dots, enabled)
        request = PurchaseRequest(
            key, basket["supplier_id"], invoice_no, invoice_date, [p[1] for p in pieces], received_date,
            freight, terms.freight_basis, discount, terms.price_mode == "inclusive", terms.freight_taxable,
            notes, terms.payment_days)
        posted = post_invoice_in_transaction(con, by, request)
        rows = con.execute("SELECT id FROM purchase_lines WHERE invoice_id=? ORDER BY line_no",
                           (posted.id,)).fetchall()
        if len(rows) != len(pieces):
            raise RfqError("أسطر الفاتورة لا تطابق أسطر الاستلام")
        for (line_id,), (award_line, _piece) in zip(rows, pieces, strict=True):
            con.execute("INSERT INTO purchase_rfq_links(purchase_line_id, award_line_id, context_hash, user_id) "
                        "VALUES(?,?,?,?)", (line_id, award_line, digest, by.id))
        audit(con, by, "rfq.purchase", "rfq_award", award_id,
              json.dumps(dict(invoice=posted.id, quote=quote_id, lines=len(receipts)), sort_keys=True))
        return Converted(posted, len(pieces))


def preview(con, by, *, award_id, quote_id, receipts, dots=None, invoice_date=None, received_date=None):
    """Use the posting calculators; the token guards consumption and settings inside conversion."""
    _require(con, by, 'purchases.rfq.view')
    integer(award_id, 'الاعتماد', 1)
    integer(quote_id, 'عرض المورد', 1)
    receipts = tuple((integer(a, 'سطر الاعتماد', 1), integer(q, 'الكمية', 1)) for a, q in receipts)
    if not receipts or len({a for a, _ in receipts}) != len(receipts):
        raise RfqError('اختر كمية مستلمة واحدة على الأقل لكل سطر مرة واحدة')
    basket = _basket(con, award_id, quote_id)
    _check_due_basis(basket, invoice_date, received_date)
    terms = basket['terms']
    enabled = check_receipt_terms(con, terms, basket['price'])
    dots = dict(dots or {})
    pieces, discount, freight = _receipt_pieces(con, basket, receipts, dots, enabled)
    lines = [piece for _, piece in pieces]
    allocations = compute_allocations(lines, freight, terms.freight_basis, discount)
    taxes = compute_line_taxes(lines, allocations, tax_enabled=enabled,
        prices_tax_inclusive=terms.price_mode == 'inclusive', freight_taxable=terms.freight_taxable)
    balances = [(b['quote_id'], b['lines']) for b in receivable(con, by, award_id)]
    approved = 0
    for line_id, qty in receipts:
        total, units, done = con.execute('SELECT a.payable,a.qty,coalesce((SELECT sum(p.qty) '
            'FROM purchase_rfq_links k JOIN purchase_lines p ON p.id=k.purchase_line_id '
            'WHERE k.award_line_id=a.id),0) FROM rfq_award_lines a WHERE a.id=?', (line_id,)).fetchone()
        approved += _share(total, units, done, done + qty)
    economic = sum(t.cost_amount for t in taxes)
    deductible = sum(t.deductible_amount for t in taxes)
    token = _hash('receipt-preview', award_id, quote_id, sorted(receipts), sorted(dots.items()),
                  balances, enabled, economic, deductible, discount, freight)
    return dict(token=token, economic=economic, payable=economic + deductible,
                deductible_tax=deductible, tax=sum(t.tax_amount for t in taxes),
                discount=discount, freight=freight, price_mode=terms.price_mode,
                approved_payable=basket['price'].payable, approved_delivery=approved,
                difference=economic + deductible - approved,
                financial_lines=financial_segments((key for key, _ in pieces), lines, allocations, taxes))


def check_receipt_terms(con, terms, price):
    if price.freight > 0 and (terms.freight_basis == 'manual' or terms.freight_scope != 'per_order'):
        raise RfqError('شحن العرض اليدوي أو لكل تسليم غير مدعوم في التحويل؛ سجّل الفاتورة يدويًا')
    enabled = settings.get(con, 'tax.enabled', '0') == '1'
    if not enabled and terms.price_mode != 'none':
        raise RfqError('أساس ضريبة العرض يتطلب تفعيل الضريبة من إعدادات البرنامج؛ لا ترحيل صامت')
    return enabled


def _receipt_pieces(con, basket, receipts, dots, enabled):
    pieces, discount, freight = _pieces(con, basket, receipts, dots)
    # A non-taxed offer in a VAT-enabled shop is an explicit zero-rate purchase, not a settings change.
    if enabled and basket['terms'].price_mode == 'none':
        pieces = [(key, replace(line, input_tax_rate=0, input_tax_deductible=False)) for key,line in pieces]
    return pieces, discount, freight


def _check_due_basis(basket, invoice_date, received_date):
    terms = basket['terms']
    if (basket['independent'] and terms.payment_from == 'invoice_date'
            and invoice_date and received_date and invoice_date != received_date):
        raise RfqError('أجل العرض من تاريخ الفاتورة، ومحرك الشراء يثبته من الاستلام؛ '
                       'اختلاف التاريخين غير مدعوم في التحويل ولا يُغيّر الأجل تلقائيًا')


def _basket(con, award_id, quote_id):
    award = con.execute("SELECT id,request_id FROM rfq_awards WHERE id=? AND sealed=1", (award_id,)).fetchone()
    if award is None:
        raise RfqError("الاعتماد غير موجود")
    quote = con.execute("SELECT supplier_id, terms_json FROM supplier_quote_revisions WHERE id=?",
                        (quote_id,)).fetchone()
    rows = con.execute(
        "SELECT a.id, a.qty, a.cost, a.payable, a.invoice_share, a.freight_share, q.data_json "
        "FROM rfq_award_lines a JOIN supplier_quote_lines q ON q.id=a.quote_line_id "
        "WHERE a.award_id=? AND q.quote_revision_id=? ORDER BY a.id", (award_id, quote_id)).fetchall()
    if quote is None or not rows:
        raise RfqError("عرض المورد ليس ضمن هذا الاعتماد")
    terms = decode_terms(quote[1])
    price = price_basket(tuple(decode_line(r[6]) for r in rows), terms, tuple(r[1] for r in rows))
    if tuple(tuple(r[2:6]) for r in rows) != price.line_values:
        raise RfqError("تسعير الاعتماد المحفوظ لا يطابق إعادة الحساب؛ لا يمكن التحويل")
    return dict(supplier_id=quote[0], terms=terms, price=price, lines=[(r[0], r[1]) for r in rows],
                independent=award[1] is None)


def _share(total, units, lo, hi):
    """Prefix split: consecutive ranges of one segment add up to the whole amount exactly."""
    return total * hi // units - total * lo // units


def _allows_dot(con, item_id):
    return item_kinds.BY_KEY[con.execute("SELECT kind FROM items WHERE id=?", (item_id,)).fetchone()[0]].allows_dot


def _pieces(con, basket, receipts, dots):
    """Split each received range over the basket's price segments; shares follow the received units."""
    price = basket["price"]
    taken = {a for a, _ in receipts}
    known = {a for a, _ in basket["lines"]}
    if not taken <= known or not set(dots) <= known:
        raise RfqError("سطر الاستلام ليس من هذا العرض")
    out, discount, freight = [], 0, 0
    for index, (award_line, qty) in enumerate(basket["lines"]):
        wanted = dict(receipts).get(award_line)
        if wanted is None:
            continue
        done, cancelled = con.execute(
            "SELECT coalesce((SELECT sum(p.qty) FROM purchase_rfq_links k JOIN purchase_lines p ON p.id=k.purchase_line_id "
            "WHERE k.award_line_id=?),0), coalesce((SELECT sum(qty) FROM rfq_award_cancellations "
            "WHERE award_line_id=?),0)", (award_line, award_line)).fetchone()
        if wanted > qty - done - cancelled:
            raise RfqError("كمية الاستلام أكبر من المتبقي في الاعتماد")
        start, end, offset = done, done + wanted, 0
        for j, owner in enumerate(price.owners):
            if owner != index:
                continue
            seg, alloc = price.segments[j], price.allocations[j]
            lo, hi = max(start - offset, 0), min(end - offset, seg.qty)
            offset += seg.qty
            if hi <= lo:
                continue
            if (seg.dot or dots.get(award_line)) and not _allows_dot(con, seg.item_id):
                raise RfqError("لا يُسجَّل DOT لهذا النوع")
            out.append((award_line, PurchaseLine(
                seg.item_id, hi - lo, seg.unit_cost, seg.dot or dots.get(award_line),
                _share(seg.line_discount, seg.qty, lo, hi), None, seg.input_tax_rate, seg.input_tax_deductible)))
            discount += _share(alloc.invoice_share, seg.qty, lo, hi)
            freight += _share(alloc.freight_share, seg.qty, lo, hi)
    return out, discount, freight


def receivable(con, by, award_id):
    """Per-supplier baskets of an approval with the quantity still open to receive on each line."""
    _require(con, by, "purchases.rfq.view")
    integer(award_id, "الاعتماد", 1)
    baskets = {}
    for row in con.execute(
            "SELECT q.id, s.name, q.terms_json, a.id, i.name, ql.data_json, a.qty - "
            "coalesce((SELECT sum(c.qty) FROM rfq_award_cancellations c WHERE c.award_line_id=a.id),0) - "
            "coalesce((SELECT sum(p.qty) FROM purchase_rfq_links k JOIN purchase_lines p ON p.id=k.purchase_line_id "
            "WHERE k.award_line_id=a.id),0), q.quote_id, q.revision_no, q.supplier_reference, w.request_id "
            "FROM rfq_award_lines a JOIN rfq_awards w ON w.id=a.award_id AND w.sealed=1 "
            "JOIN supplier_quote_lines ql ON ql.id=a.quote_line_id "
            "JOIN supplier_quote_revisions q ON q.id=ql.quote_revision_id JOIN suppliers s ON s.id=q.supplier_id "
            "JOIN items i ON i.id=ql.offered_item_id WHERE a.award_id=? ORDER BY q.id, a.id", (award_id,)):
        basket = baskets.setdefault(row[0], dict(quote_id=row[0], supplier=row[1],
            offer_id=row[7], revision_no=row[8], reference=row[9],
            payment_days=decode_terms(row[2]).payment_days,
            payment_from=decode_terms(row[2]).payment_from if row[10] is None else 'received_date', lines=[]))
        basket["lines"].append(dict(id=row[3], item=row[4], dot=decode_line(row[5]).dot, remaining=row[6]))
    return [b for b in baskets.values() if any(x["remaining"] > 0 for x in b["lines"])]
