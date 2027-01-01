"""Price explicit supplier baskets with the existing purchase allocation and VAT calculators."""
from dataclasses import dataclass, replace

from morv.core import money, tax
from morv.core.rfq import QuoteLine, QuoteTerms, RfqError, integer
from morv.infra.purchasing import PurchaseError, PurchaseLine, compute_allocations, compute_line_taxes


@dataclass(frozen=True)
class FinancialSegment:
    """One priced purchase segment in integer piasters, linked to its source line."""
    owner: int
    qty: int
    dot: str | None
    unit_price: int
    line_discount: int
    invoice_share: int
    freight_share: int
    tax: int
    deductible_tax: int
    economic: int

    @property
    def payable(self) -> int:
        return self.economic + self.deductible_tax


def financial_segments(owners, segments, allocations, taxes):
    """Expose calculator results without recalculating or averaging tier prices."""
    return tuple(FinancialSegment(owner, line.qty, line.dot, line.unit_cost, line.line_discount,
                 allocation.invoice_share, allocation.freight_share, vat.tax_amount,
                 vat.deductible_amount, vat.cost_amount)
                 for owner, line, allocation, vat in zip(owners, segments, allocations, taxes, strict=True))


@dataclass(frozen=True)
class BasketPrice:
    economic: int
    payable: int
    tax: int
    deductible_tax: int
    invoice_discount: int
    freight: int
    line_values: tuple
    warnings: tuple[str, ...]
    gross: int
    discounts: int
    before_tax: int
    segments: tuple = ()
    owners: tuple = ()
    allocations: tuple = ()
    taxes: tuple = ()

    @property
    def financial_lines(self):
        return financial_segments(self.owners, self.segments, self.allocations, self.taxes)


def price_basket(lines: tuple[QuoteLine, ...], terms: QuoteTerms, quantities: tuple[int, ...], *,
                 manual_shares: tuple[int, ...] | None = None) -> BasketPrice:
    terms.validate()
    if len(lines) != len(quantities) or not lines:
        raise RfqError("السلة بلا أسطر أو كمياتها غير متطابقة")
    if terms.price_mode == "unknown":
        raise RfqError("حدد أساس الضريبة قبل حساب السلة")
    keys = [(line.request_line_id, line.lot_key) for line in lines]
    if len(set(keys)) != len(keys):
        raise RfqError("دفعة عرض مكررة في السلة")
    if manual_shares is not None and (terms.freight_basis != "manual" or len(manual_shares) != len(lines)):
        raise RfqError("حصص الشحن اليدوي لا تطابق السلة")
    selected, segments, owners, supplied = [], [], [], []
    for index, (line, qty) in enumerate(zip(lines, quantities, strict=True)):
        line.validate()
        integer(qty, "الكمية المختارة", maximum=line.available_qty)
        if not qty:
            continue
        parts = line.parts(qty)
        bases = [n * p for n, p in parts]
        discount = line.discount.resolve(sum(bases))
        if discount > sum(bases):
            raise RfqError("خصم السطر أكبر من قيمته")
        shares = money.allocate(bases, discount)
        segment = len(segments)
        for (n, p), share in zip(parts, shares, strict=True):
            segments.append(PurchaseLine(line.offered_item_id or line.request_line_id, n, p, line.dot,
                                         share, input_tax_rate=None if terms.price_mode == "none" else line.tax_rate_bp,
                                         input_tax_deductible=None if terms.price_mode == "none" else line.deductible))
            owners.append(index)
        selected.append((index, segment, len(segments), qty, line.available_qty))
        supplied.append(manual_shares[index] if manual_shares is not None else line.freight_share)
    if not segments:
        raise RfqError("اختر كمية موجبة واحدة على الأقل")
    gross = sum(ln.qty * ln.unit_cost for ln in segments)
    integer(gross, "إجمالي السلة", 1)
    tax_enabled = terms.price_mode != "none"
    tax_args = dict(tax_enabled=tax_enabled, prices_tax_inclusive=terms.price_mode == "inclusive",
                    freight_taxable=terms.freight_taxable)
    try:
        # Thresholds precede real freight; final purchase validation must follow that freight.
        after_line_values = [ln.qty * ln.unit_cost - ln.line_discount for ln in segments]

        def ex_vat(values):
            if not tax_enabled:
                return sum(values)
            if any(ln.input_tax_rate is None or type(ln.input_tax_deductible) is not bool for ln in segments):
                raise RfqError("حدد نسبة الضريبة وقابلية خصمها لكل سطر")
            return sum(tax.purchase_line_split(value, 0, False, ln.input_tax_rate,
                       terms.price_mode == "inclusive")[0]
                       for ln, value in zip(segments, values, strict=True))

        after_line = sum(after_line_values)
        values = {"gross_price": gross, "after_line_price": after_line,
                  "after_line_ex_vat": ex_vat(after_line_values)}
        discount = terms.invoice_discount
        for tier in terms.order_tiers:
            if values[terms.tier_basis] >= tier.minimum_value and sum(quantities) >= tier.minimum_qty:
                discount = tier.discount
        invoice_discount = discount.resolve(values[terms.discount_basis])
        if invoice_discount > after_line:
            raise RfqError("الخصم الإجمالي أكبر من قيمة السلة")
        invoice_shares = money.allocate(after_line_values, invoice_discount)
        discounted = [value - share for value, share in zip(after_line_values, invoice_shares, strict=True)]
        values.update(after_order_price=sum(discounted), after_order_ex_vat=ex_vat(discounted))
        if values[terms.minimum_order_basis] < terms.minimum_order:
            raise RfqError("السلة لا تحقق الحد الأدنى للطلب")
        freight = terms.freight_amount
        if terms.free_freight_at is not None and values[terms.freight_threshold_basis] >= terms.free_freight_at:
            freight = 0
        if terms.freight_basis == "manual":
            for (_index, start, end, qty, available), share in zip(selected, supplied, strict=True):
                if freight == 0:
                    share = 0
                elif manual_shares is None and qty != available:
                    raise RfqError("تغيرت السلة؛ أكد حصص الشحن اليدوي بدل نسخ حصص العرض")
                integer(share, "نصيب الشحن اليدوي")
                split = money.allocate(discounted[start:end], share)
                for j, part in enumerate(split, start):
                    segments[j] = replace(segments[j], freight_share=part)
        allocations = compute_allocations(segments, freight, terms.freight_basis, invoice_discount)
        taxes = compute_line_taxes(segments, allocations, **tax_args)
    except (PurchaseError, money.MoneyError) as e:
        raise RfqError(str(e)) from e
    economic = sum(t.cost_amount for t in taxes)
    payable = sum(t.cost_amount + t.deductible_amount for t in taxes)
    integer(economic, "التكلفة الاقتصادية", 1)
    integer(payable, "المستحق للمورد", 1)
    rows = [[0, 0, 0, 0] for _ in lines]
    for owner, line_tax, allocation in zip(owners, taxes, allocations, strict=True):
        row = rows[owner]
        row[0] += line_tax.cost_amount
        row[1] += line_tax.cost_amount + line_tax.deductible_amount
        row[2] += allocation.invoice_share
        row[3] += allocation.freight_share
    warnings = []
    if terms.unmodeled_conditions.strip():
        warnings.append("شروط غير ممثلة حسابيًا؛ لا ترشيح تلقائي")
    if terms.freight_scope == "per_delivery":
        warnings.append("التقدير لتسليم واحد؛ تكلفة الاستلامات المتعددة غير مثبتة")
    return BasketPrice(economic, payable, sum(t.tax_amount for t in taxes),
                       sum(t.deductible_amount for t in taxes), invoice_discount, freight,
                       tuple(tuple(row) for row in rows), tuple(warnings), gross,
                       sum(ln.line_discount for ln in segments) + invoice_discount,
                       payable - sum(t.tax_amount for t in taxes),
                       tuple(segments), tuple(owners), tuple(allocations), tuple(taxes))


@dataclass(frozen=True)
class QuoteAmounts:
    gross: int
    discounts: int
    freight: int
    before_tax: int
    tax: int
    payable: int
    economic: int | None
    warnings: tuple[str, ...]
    line_payables: tuple[int, ...] = ()


def quote_amounts(lines, terms, quantities):
    """Read-only payable preview; unknown deduction never becomes an approved cost."""
    if any(not line.quantity_known for line in lines):
        raise RfqError("كمية العرض غير محددة؛ لا يمكن حساب إجمالي العرض")
    unresolved = terms.price_mode in ('inclusive', 'exclusive') and any(
        qty and line.deductible is None for line, qty in zip(lines, quantities, strict=True))
    # Payable and VAT do not depend on deduction; never expose the provisional economic cost.
    calculation = tuple(replace(line, deductible=False) if line.deductible is None else line
                        for line in lines) if unresolved else tuple(lines)
    result = price_basket(calculation, terms, quantities)
    return QuoteAmounts(result.gross, result.discounts, result.freight, result.before_tax,
                        result.tax, result.payable, None if unresolved else result.economic, result.warnings,
                        tuple(row[1] for row in result.line_values))
