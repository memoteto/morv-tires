"""Printable table of an RFQ revision for suppliers; it never names the other invited suppliers."""
import json
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date

from morv.core.money import fmt
from morv.core.rfq import RfqError, decode_line, integer
from morv.infra import rfq, rfq_purchase, supplier_offers, suppliers
from morv.infra.db.connection import read_snapshot
from morv.infra.rfq_prices import BASIS
from morv.infra.rfq_pricing import quote_amounts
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
        rows.append(('line', (detail['item']['name'], line.available_qty if line.quantity_known else 'غير محددة',
            'غير مقدم' if line.unit_price is None else fmt(line.unit_price), line.dot or 'غير محدد', details)))
    subtitle = (f"{quote['supplier_name']} · عرض {offer_id} · إصدار {quote['revision_no']} · "
        f"{quote['reference']} · {quote['issued']} حتى {quote['expires']} · " +
        ('مسحوب' if quote['state'] == 'withdrawn' else 'محفوظ') + ' · ' + _terms(quote['terms']))
    try:
        if quote['terms'].unmodeled_conditions.strip():
            raise RfqError('شروط العرض غير محسومة')
        if any(line.unit_price is None for line in quote['lines']):
            raise RfqError('سعر العرض غير محدد')
        price = quote_amounts(quote['lines'], quote['terms'], tuple(l.available_qty for l in quote['lines']))
        economic = 'غير محدد' if price.economic is None else f'{fmt(price.economic)} ج.م'
        subtitle += f' · كميات العرض: المستحق {fmt(price.payable)} ج.م، الاقتصادي {economic}'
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


@dataclass(frozen=True)
class SupplierDocument(Table):
    document_date: str = ""
    info: tuple[tuple[str, str], ...] = ()
    totals: tuple[tuple[str, str], ...] = ()
    payment_details: tuple[tuple[str, str], ...] = ()


def _supplier_info(con, supplier_id):
    supplier = suppliers.get(con, supplier_id)
    fields = (("المورد", supplier.name), ("الموبايل", supplier.mobile),
              ("هاتف إضافي", supplier.phone2), ("مسؤول التواصل", supplier.contact_person),
              ("العنوان", supplier.address), ("البريد الإلكتروني", supplier.email),
              ("رقم التسجيل الضريبي", supplier.tax_id), ("السجل التجاري", supplier.commercial_reg))
    return tuple((label, value) for label, value in fields if value)


def _payment_details(terms):
    fields = []
    if terms.payment_method:
        fields.append(("طريقة الدفع", terms.payment_method))
    if terms.payment_days:
        basis = "الفاتورة" if terms.payment_from == "invoice_date" else "الاستلام"
        fields.append(("الأجل", f"{terms.payment_days} يومًا من {basis}"))
    if terms.lead_days is not None:
        fields.append(("التوريد", f"{terms.lead_days} يومًا"))
    if terms.warranty:
        fields.append(("الضمان", terms.warranty))
    return tuple(fields)


def _money_totals(price, terms, final_label):
    gross_label = "الإجمالي قبل الخصم"
    if terms.price_mode == "inclusive":
        gross_label += " (شامل الضريبة)"
    rows = [(gross_label, fmt(price.gross))]
    if price.discounts:
        rows.append(("الخصم", fmt(price.discounts)))
    if price.freight:
        rows.append(("الشحن", fmt(price.freight)))
    if terms.price_mode in ("inclusive", "exclusive"):
        rows.extend((("الإجمالي قبل الضريبة", fmt(price.before_tax)),
                     ("ضريبة القيمة المضافة", fmt(price.tax))))
    rows.append((final_label, fmt(price.payable) + " ج.م"))
    return tuple(rows)


def external_offer(con, by, offer_id, revision_id):
    with nullcontext() if con.in_transaction else read_snapshot(con):
        return _external_offer(con, by, offer_id, revision_id)


def _external_offer(con, by, offer_id, revision_id):
    quote = supplier_offers.get_offer(con, by, offer_id)
    if quote["id"] != revision_id or quote["state"] != "offered" or quote["expires"] < date.today().isoformat():
        raise RfqError("العرض غير حالي أو منتهي أو مسحوب")
    # Only the original supplier's offer and public payable figures leave the application.
    lines, terms = quote["lines"], quote["terms"]
    quantities = tuple(line.available_qty for line in lines)
    price = None
    if not terms.unmodeled_conditions.strip():
        try:
            price = quote_amounts(lines, terms, quantities)
        except RfqError:
            pass
    rows = tuple(("line", (detail["item"]["name"], line.dot or "", str(line.available_qty) if line.quantity_known else 'غير محددة',
                          line.unit_price, "" if line.tax_rate_bp is None else fmt(line.tax_rate_bp) + "%",
                          None if price is None else price.line_payables[index]))
                 for index, (line, detail) in enumerate(zip(lines, quote["line_details"], strict=True)))
    number = f"عرض {offer_id} / {quote['revision_no']}"
    info = _supplier_info(con, quote["supplier_id"]) + (
        ("مرجع العرض", quote["reference"]), ("صالح حتى", quote["expires"]),
        ("الإصدار", str(quote["revision_no"])), ("الأسعار", BASIS[terms.price_mode]))
    note = "تأكيد بيانات العرض فقط؛ ليس قبولًا أو طلب شراء."
    totals = (("عدد الأصناف", str(len({line.offered_item_id or line.request_line_id for line in lines}))),
              ("إجمالي الكمية المعروضة", str(sum(quantities)) if all(line.quantity_known for line in lines) else 'غير محددة'))
    if price is None:
        totals += (("الإجمالي التقديري", "غير مكتمل"),)
        note += " لم يكتمل التسعير أو الشروط؛ لا يوجد إجمالي مالي مؤكد."
    else:
        totals += _money_totals(price, terms, "الإجمالي التقديري")
        if terms.freight_scope == "per_delivery":
            note += " التقدير لتسليم واحد."
    table = SupplierDocument("email_supplier_offer", f"تأكيد بيانات {number}", note,
                   ("الصنف", "DOT", "الكمية المعروضة", "سعر الوحدة (ج.م)", "نسبة الضريبة",
                    "المستحق التقديري (ج.م)"),
                   (TEXT, CODE, CODE, MONEY, TEXT, MONEY), rows,
                   document_date=quote["issued"], info=tuple((k, v) for k, v in info if v),
                   totals=totals, payment_details=_payment_details(terms))
    return quote["supplier_id"], number, table


def external_award(con, by, award_id, revision_id):
    with nullcontext() if con.in_transaction else read_snapshot(con):
        return _external_award(con, by, award_id, revision_id)


def _external_award(con, by, award_id, revision_id):
    rfq._require(con, by, "purchases.rfq.view")
    integer(award_id, "الاعتماد", 1)
    integer(revision_id, "إصدار العرض", 1)
    basket = rfq_purchase._basket(con, award_id, revision_id)
    quote = rfq.get_quote(con, by, revision_id)
    approved = con.execute("SELECT created_at FROM rfq_awards WHERE id=? AND sealed=1",
                           (award_id,)).fetchone()
    if approved is None:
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
    info = _supplier_info(con, basket["supplier_id"]) + (
        ("مرجع العرض", quote["reference"]), ("تاريخ العرض", quote["issued"]),
        ("الإصدار", str(quote["revision_no"])), ("الأسعار", BASIS[basket["terms"].price_mode]))
    totals = tuple((label, str(sum(int(cells[index]) for _, cells in rows)))
                   for index, label in ((2, "الكمية المعتمدة"), (3, "الكمية المستلمة"),
                                        (4, "الكمية الملغاة"), (5, "الكمية المتبقية")))
    totals += _money_totals(basket["price"], basket["terms"], "إجمالي المستحق الأصلي")
    table = SupplierDocument("email_award", f"بيان اعتماد مورد {award_id}",
                   "بيان تاريخي للكميات والمبالغ الأصلية؛ ليس مديونية جديدة.",
                   ("الصنف", "DOT", "المعتمد", "المستلم", "الملغى", "المتبقي", "المستحق الأصلي"),
                   (TEXT, CODE, CODE, CODE, CODE, CODE, MONEY), tuple(rows),
                   document_date=approved[0][:10], info=tuple((k, v) for k, v in info if v),
                   totals=totals, payment_details=_payment_details(basket["terms"]))
    return basket["supplier_id"], f"{award_id}-R{revision_id}", table
