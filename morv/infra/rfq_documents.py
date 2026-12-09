"""Printable table of an RFQ revision for suppliers; it never names the other invited suppliers."""
import json
from datetime import date

from morv.core.money import fmt
from morv.core.rfq import RfqError, decode_line, integer
from morv.infra import rfq, rfq_purchase, supplier_offers
from morv.infra.rfq_prices import BASIS
from morv.infra.rfq_pricing import price_basket
from morv.infra.reports import CODE, MONEY, TEXT, Table


def request_table(con, by, request_id, revision_id=None) -> Table:
    request = rfq.get_request(con, by, request_id, revision_id=revision_id)
    rows = tuple(("line", (str(no), ln["item_snapshot"]["name"], str(ln["qty"]),
                           str(ln["minimum_year"] or ""), ln["notes"] or ""))
                 for no, ln in enumerate(request["lines"], start=1))
    subtitle = f"تاريخ الطلب {request['issued']} · صالح حتى {request['expires']}"
    if request["notes"]:
        subtitle += f" · {request['notes']}"
    return Table("rfq_request", f"طلب عرض أسعار {request['number']}", subtitle,
                 ("#", "الصنف", "الكمية المطلوبة", "أقل سنة تصنيع", "ملاحظات"),
                 (CODE, TEXT, CODE, CODE, TEXT), rows, 1)


def _discount(discount):
    return fmt(discount.value) + ('%' if discount.kind == 'percent' else ' ج.م')


def _terms(terms):
    bases = dict(gross_price='الإجمالي الخام', after_line_price='بعد خصم الأسطر',
        after_line_ex_vat='بعد خصم الأسطر دون الضريبة', after_order_price='بعد خصم السلة',
        after_order_ex_vat='بعد خصم السلة دون الضريبة')
    lines = [BASIS[terms.price_mode],
        f'خصم السلة {_discount(terms.invoice_discount)} على {bases[terms.discount_basis]}',
        f"الشحن {fmt(terms.freight_amount)} ج.م · " +
        {'qty':'بالكمية', 'value':'بالقيمة', 'manual':'حصص يدوية'}[terms.freight_basis] +
        (' · لكل تسليم' if terms.freight_scope == 'per_delivery' else ' · للطلب كله') +
        (' · خاضع للضريبة' if terms.freight_taxable else ' · غير خاضع للضريبة'),
        f'الأجل {terms.payment_days} يومًا من ' +
        ('الفاتورة' if terms.payment_from == 'invoice_date' else 'الاستلام'),
        f'حد الطلب {fmt(terms.minimum_order)} ج.م على {bases[terms.minimum_order_basis]}']
    if terms.free_freight_at is not None:
        lines.append(f'شحن مجاني عند {fmt(terms.free_freight_at)} ج.م على {bases[terms.freight_threshold_basis]}')
    for tier in terms.order_tiers:
        lines.append(f'خصم مشروط {_discount(tier.discount)} عند {tier.minimum_qty} قطعة و'
                     f'{fmt(tier.minimum_value)} ج.م على {bases[terms.tier_basis]}')
    if terms.lead_days is not None:
        lines.append(f'التوريد {terms.lead_days} يومًا')
    lines += [terms.payment_method, terms.warranty, terms.notes, terms.unmodeled_conditions]
    return ' · '.join(line for line in lines if line)


def offer_table(con, by, offer_id, *, revision_id=None):
    quote = supplier_offers.get_offer(con, by, offer_id, revision_id=revision_id)
    rows = []
    for line, detail in zip(quote['lines'], quote['line_details'], strict=True):
        tax = 'ضريبة غير محددة' if line.tax_rate_bp is None else f'ضريبة {fmt(line.tax_rate_bp)}%'
        tax += ' · قابلية الخصم غير محددة' if line.deductible is None else (
            ' · قابلة للخصم' if line.deductible else ' · غير قابلة للخصم')
        tiers = '، '.join(f'{t.minimum}: {fmt(t.unit_price)} ج.م' for t in line.tiers)
        details = f'خصم السطر {_discount(line.discount)} · {tax}'
        if tiers:
            details += ' · شرائح ' + ('تدريجية: ' if line.tier_mode == 'graduated' else 'لكل الكمية: ') + tiers
        details += ' · ' + {'unknown':'المطابقة غير محددة', 'match':'مطابق', 'different':'بديل مختلف'}[line.conformity]
        if line.notes:
            details += ' · ' + line.notes
        if line.freight_share is not None:
            details += f' · حصة شحن يدوية {fmt(line.freight_share)} ج.م'
        rows.append(('line', (detail['item']['name'], line.available_qty,
            'غير مقدم' if line.unit_price is None else fmt(line.unit_price), line.dot or 'غير محدد', details)))
    subtitle = (f"{quote['supplier_name']} · عرض {offer_id} · إصدار {quote['revision_no']} · "
        f"{quote['reference']} · {quote['issued']} حتى {quote['expires']} · " +
        ('مسحوب' if quote['state'] == 'withdrawn' else 'محفوظ') + ' · ' + _terms(quote['terms']))
    try:
        price = price_basket(quote['lines'], quote['terms'], tuple(l.available_qty for l in quote['lines']))
        subtitle += f' · كميات العرض: المستحق {fmt(price.payable)} ج.م، الاقتصادي {fmt(price.economic)} ج.م'
    except RfqError as error:
        subtitle += f' · الإجمالي غير مكتمل: {error}'
    return Table('supplier_offer', f'عرض المورد {offer_id} — نسخة محفوظة', subtitle,
        ('الصنف', 'كمية العرض', 'سعر الوحدة (ج.م)', 'DOT', 'التفاصيل'),
        (TEXT, CODE, TEXT, CODE, TEXT), tuple(rows), 0)


def award_sources(con, by, award_id):
    rfq._require(con, by, 'purchases.rfq.view')
    integer(award_id, 'الاعتماد', 1)
    return con.execute('SELECT DISTINCT q.id, s.name, q.quote_id, q.revision_no, q.supplier_reference '
        'FROM rfq_award_lines a JOIN rfq_awards w ON w.id=a.award_id AND w.sealed=1 '
        'JOIN supplier_quote_lines l ON l.id=a.quote_line_id '
        'JOIN supplier_quote_revisions q ON q.id=l.quote_revision_id JOIN suppliers s ON s.id=q.supplier_id '
        'WHERE a.award_id=? ORDER BY q.id', (award_id,)).fetchall()


def award_table(con, by, *, award_id, quote_id):
    """One pinned supplier basket only; never disclose competing sources or whole-plan totals."""
    rfq._require(con, by, 'purchases.rfq.view')
    integer(award_id, 'الاعتماد', 1)
    integer(quote_id, 'إصدار العرض', 1)
    basket = rfq_purchase._basket(con, award_id, quote_id)
    quote = con.execute('SELECT quote_id, supplier_reference, revision_no FROM supplier_quote_revisions '
                        'WHERE id=?', (quote_id,)).fetchone()
    offer = supplier_offers.get_offer(con, by, quote[0], revision_id=quote_id)
    rows = []
    for line in con.execute('SELECT a.id, q.item_snapshot, q.data_json, a.qty, a.cost, a.payable, '
            'coalesce((SELECT sum(c.qty) FROM rfq_award_cancellations c WHERE c.award_line_id=a.id),0), '
            'coalesce((SELECT sum(p.qty) FROM purchase_rfq_links k JOIN purchase_lines p '
            'ON p.id=k.purchase_line_id WHERE k.award_line_id=a.id),0) '
            'FROM rfq_award_lines a JOIN supplier_quote_lines q ON q.id=a.quote_line_id '
            'WHERE a.award_id=? AND q.quote_revision_id=? ORDER BY a.id', (award_id, quote_id)):
        _, snapshot, data, qty, cost, payable, cancelled, received = line
        rows.append(('line', (json.loads(snapshot)['name'], decode_line(data).dot or 'غير محدد',
            qty, received, cancelled, qty - received - cancelled, cost, payable)))
    invoices = con.execute('SELECT DISTINCT p.number FROM purchase_rfq_links k JOIN purchase_lines l '
        'ON l.id=k.purchase_line_id JOIN purchase_invoices p ON p.id=l.invoice_id '
        'JOIN rfq_award_lines a ON a.id=k.award_line_id JOIN supplier_quote_lines q ON q.id=a.quote_line_id '
        'WHERE a.award_id=? AND q.quote_revision_id=? ORDER BY p.number', (award_id, quote_id)).fetchall()
    subtitle = (f"{offer['supplier_name']} · عرض {quote[0]} · إصدار {quote[2]} · {quote[1]} · "
        f"سلة الاعتماد الأصلية: المستحق {fmt(basket['price'].payable)} ج.م، "
        f"الاقتصادي {fmt(basket['price'].economic)} ج.م · " + _terms(basket['terms']) +
        ' · فواتير الاستلام: ' + ('، '.join(i[0] for i in invoices) or 'لم تُرحّل بعد') +
        ' · بيان اعتماد غير محاسبي؛ المبالغ للكميات الأصلية وليست مديونية جديدة')
    return Table('supplier_award', f'بيان اعتماد شراء {award_id}', subtitle,
        ('الصنف', 'DOT', 'المعتمد', 'المستلم', 'الملغى', 'المتبقي', 'الاقتصادي (ج.م)', 'المستحق (ج.م)'),
        (TEXT, CODE, CODE, CODE, CODE, CODE, MONEY, MONEY), tuple(rows), 0)


def external_offer(con, by, offer_id, revision_id):
    quote = supplier_offers.get_offer(con, by, offer_id)
    if quote["id"] != revision_id or quote["state"] != "offered" or quote["expires"] < date.today().isoformat():
        raise RfqError("العرض غير حالي أو منتهي أو مسحوب")
    # Deliberate external projection: original quoted fields, not availability or comparison results.
    rows = [("line", (detail["item"]["name"], line.dot or "", str(line.available_qty),
                      line.unit_price, line.tax_rate_bp))
            for line, detail in zip(quote["lines"], quote["line_details"], strict=True)]
    rows = [("line", (name, dot, qty, price, "" if rate is None else f"{rate // 100}.{rate % 100:02d}%"))
            for _, (name, dot, qty, price, rate) in rows]
    number = f"عرض {offer_id} / {quote['revision_no']}"
    table = Table("email_supplier_offer", f"تأكيد بيانات {number}",
                   f"{quote['supplier_name']} · مرجع {quote['reference']} · {quote['issued']} حتى {quote['expires']}"
                   " · للتأكد من بيانات الأصناف والأسعار الأولية فقط؛ ليس قبولًا أو طلب شراء",
                   ("الصنف", "DOT", "الكمية المعروضة", "سعر الوحدة (ج.م)", "نسبة الضريبة"),
                   (TEXT, CODE, CODE, MONEY, TEXT), tuple(rows))
    return quote["supplier_id"], number, table


def external_award(con, by, award_id, revision_id):
    rfq._require(con, by, "purchases.rfq.view")
    integer(award_id, "الاعتماد", 1)
    integer(revision_id, "إصدار العرض", 1)
    basket = rfq_purchase._basket(con, award_id, revision_id)
    quote = con.execute("SELECT supplier_reference,revision_no FROM supplier_quote_revisions WHERE id=?",
                        (revision_id,)).fetchone()
    if quote is None:
        raise RfqError("المستند غير موجود")
    rows = []
    for snapshot, encoded, qty, payable, received, cancelled in con.execute(
            "SELECT q.item_snapshot,q.data_json,a.qty,a.payable,"
            "coalesce((SELECT sum(p.qty) FROM purchase_rfq_links k JOIN purchase_lines p "
            "ON p.id=k.purchase_line_id WHERE k.award_line_id=a.id),0),"
            "coalesce((SELECT sum(c.qty) FROM rfq_award_cancellations c WHERE c.award_line_id=a.id),0) "
            "FROM rfq_award_lines a JOIN supplier_quote_lines q ON q.id=a.quote_line_id "
            "WHERE a.award_id=? AND q.quote_revision_id=? ORDER BY a.id", (award_id, revision_id)):
        rows.append(("line", (json.loads(snapshot)["name"], decode_line(encoded).dot or "",
                             str(qty), str(received), str(cancelled), str(qty-received-cancelled), payable)))
    if not rows or sum(row[1][-1] for row in rows) != basket["price"].payable:
        raise RfqError("بيان الاعتماد لا يطابق السلة المحفوظة")
    table = Table("email_award", f"بيان اعتماد مورد {award_id}",
                   f"مرجع المورد {quote[0]} · إصدار {quote[1]} · بيان تاريخي للكميات الأصلية وليس مديونية جديدة",
                   ("الصنف", "DOT", "المعتمد", "المستلم", "الملغى", "المتبقي", "المستحق الأصلي"),
                   (TEXT, CODE, CODE, CODE, CODE, CODE, MONEY),
                   tuple(rows))
    return basket["supplier_id"], f"{award_id}-R{revision_id}", table
