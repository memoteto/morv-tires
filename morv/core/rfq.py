"""Validated commercial RFQ inputs and quantity rules without accounting or database effects."""
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal
import json

from morv.core import dot, money


class RfqError(ValueError):
    pass


def integer(value, label, minimum=0, maximum=money.MAX_MINOR):
    if type(value) is not int or not minimum <= value <= maximum:
        raise RfqError(f"{label}: عدد صحيح بين {minimum} و{maximum}")
    return value


def text(value, label, *, required=False, maximum=2000):
    if not isinstance(value, str) or len(value) > maximum or (required and not value.strip()):
        raise RfqError(f"{label}: نص غير صالح")
    return value.strip()


def day(value, label):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError
        return parsed
    except (TypeError, ValueError):
        raise RfqError(f"{label}: تاريخ غير صالح") from None


def period(issued, expires):
    if day(issued, "تاريخ المستند") > date.today():
        raise RfqError("تاريخ المستند في المستقبل")
    if day(expires, "انتهاء الصلاحية") < day(issued, "تاريخ المستند"):
        raise RfqError("انتهاء الصلاحية يسبق تاريخ المستند")


@dataclass(frozen=True)
class Discount:
    kind: str = "amount"
    value: int = 0

    def validate(self):
        if self.kind not in ("amount", "percent"):
            raise RfqError("نوع خصم غير معروف")
        integer(self.value, "الخصم", maximum=10000 if self.kind == "percent" else money.MAX_MINOR)

    def resolve(self, base):
        self.validate()
        return (self.value if self.kind == "amount" else
                money.percent_of(base, str(Decimal(self.value) / 100)))


@dataclass(frozen=True)
class QuantityPrice:
    minimum: int
    unit_price: int


@dataclass(frozen=True)
class OrderDiscount:
    minimum_value: int
    minimum_qty: int
    discount: Discount


@dataclass(frozen=True)
class RequestLine:
    key: str
    item_id: int
    qty: int
    minimum_year: int | None = None
    notes: str = ""

    def validate(self):
        text(self.key, "هوية السطر", required=True, maximum=100)
        integer(self.item_id, "الصنف", 1)
        integer(self.qty, "الكمية المطلوبة", 1)
        if self.minimum_year is not None:
            integer(self.minimum_year, "سنة التصنيع الدنيا", 2000, 2099)
        text(self.notes, "ملاحظات السطر")


@dataclass(frozen=True)
class QuoteLine:
    request_line_id: int | None
    lot_key: str
    available_qty: int
    unit_price: int | None = None
    offered_item_id: int | None = None
    dot: str | None = None
    conformity: str = "unknown"
    discount: Discount = Discount()
    tax_rate_bp: int | None = None
    deductible: bool | None = None
    tier_mode: str = "all_units"
    tiers: tuple[QuantityPrice, ...] = ()
    freight_share: int | None = None
    notes: str = ""
    quantity_known: bool = True

    def dot_key(self):
        return dot.parse_dot(self.dot) if self.dot is not None else ''

    def validate(self):
        if self.request_line_id is not None:
            integer(self.request_line_id, "سطر الطلب", 1)
        else:
            integer(self.offered_item_id, "الصنف في العرض الوارد", 1)
        text(self.lot_key, "هوية الدفعة", required=True, maximum=100)
        integer(self.available_qty, "الكمية المتاحة")
        if type(self.quantity_known) is not bool or (not self.quantity_known and self.available_qty):
            raise RfqError("حالة كمية العرض غير صالحة")
        if self.unit_price is not None:
            integer(self.unit_price, "سعر الوحدة", 1)
        if self.offered_item_id is not None:
            integer(self.offered_item_id, "الصنف المعروض", 1)
        if self.conformity not in ("unknown", "match", "different"):
            raise RfqError("حالة مطابقة غير معروفة")
        if self.dot is not None:
            try:
                self.dot_key()
            except (dot.DotError, TypeError, AttributeError) as e:
                raise RfqError(str(e)) from e
        self.discount.validate()
        if self.freight_share is not None:
            integer(self.freight_share, "نصيب الشحن")
        if self.tax_rate_bp is not None:
            integer(self.tax_rate_bp, "نسبة ضريبة الشراء", maximum=10000)
        if self.deductible is not None and type(self.deductible) is not bool:
            raise RfqError("قابلية خصم الضريبة غير صالحة")
        if self.tier_mode not in ("all_units", "graduated"):
            raise RfqError("أسلوب شرائح الكمية غير معروف")
        previous = 1
        for tier in self.tiers:
            integer(tier.minimum, "حد شريحة الكمية", 2)
            integer(tier.unit_price, "سعر الشريحة", 1)
            if tier.minimum <= previous:
                raise RfqError("شرائح الكمية يجب أن تكون مرتبة وفريدة")
            previous = tier.minimum
        text(self.notes, "ملاحظات العرض")
        if self.unit_price is not None and self.available_qty:
            parts = self._parts(self.available_qty)
            integer(sum(q * p for q, p in parts), "قيمة السطر", 1)

    def parts(self, qty):
        self.validate()
        integer(qty, "الكمية المختارة", 1, self.available_qty)
        if self.unit_price is None:
            raise RfqError("سعر غير مقدم؛ لا يعامل كصفر")
        parts = self._parts(qty)
        integer(sum(q * p for q, p in parts), "قيمة السطر", 1)
        return parts

    def _parts(self, qty):
        if self.tier_mode == "all_units":
            price = self.unit_price
            for tier in self.tiers:
                if qty >= tier.minimum:
                    price = tier.unit_price
            parts = [(qty, price)]
        else:
            starts = [(1, self.unit_price), *((t.minimum, t.unit_price) for t in self.tiers)]
            parts = []
            for i, (start, price) in enumerate(starts):
                end = starts[i + 1][0] - 1 if i + 1 < len(starts) else qty
                take = min(qty, end) - start + 1
                if take > 0:
                    parts.append((take, price))
        return parts


@dataclass(frozen=True)
class QuoteTerms:
    version: int = 1
    price_mode: str = "unknown"
    invoice_discount: Discount = Discount()
    discount_basis: str = "after_line_price"
    order_tiers: tuple[OrderDiscount, ...] = ()
    tier_basis: str = "after_line_ex_vat"
    freight_amount: int = 0
    freight_basis: str = "qty"
    freight_taxable: bool = False
    freight_scope: str = "per_order"
    free_freight_at: int | None = None
    freight_threshold_basis: str = "after_order_ex_vat"
    minimum_order: int = 0
    minimum_order_basis: str = "after_order_ex_vat"
    payment_method: str = ""
    payment_days: int = 0
    payment_from: str = "invoice_date"
    lead_days: int | None = None
    warranty: str = ""
    notes: str = ""
    unmodeled_conditions: str = ""

    def validate(self):
        if type(self.version) is not int or self.version != 1:
            raise RfqError("إصدار شروط العرض غير مدعوم")
        if self.price_mode not in ("unknown", "none", "inclusive", "exclusive"):
            raise RfqError("أساس الضريبة غير معروف")
        if self.discount_basis not in ("gross_price", "after_line_price"):
            raise RfqError("أساس الخصم الإجمالي غير معروف")
        if self.tier_basis not in ("after_line_price", "after_line_ex_vat"):
            raise RfqError("حد خصم السلة لا يعتمد على الخصم نفسه")
        bases = ("after_line_price", "after_line_ex_vat", "after_order_price", "after_order_ex_vat")
        if self.freight_threshold_basis not in bases or self.minimum_order_basis not in bases:
            raise RfqError("أساس حد الشحن أو الطلب غير معروف")
        if self.freight_basis not in ("qty", "value", "manual"):
            raise RfqError("أساس توزيع الشحن غير معروف")
        if type(self.freight_taxable) is not bool:
            raise RfqError("خضوع الشحن للضريبة غير صالح")
        if self.freight_scope not in ("per_order", "per_delivery"):
            raise RfqError("نطاق الشحن غير معروف")
        if self.payment_from not in ("invoice_date", "received_date"):
            raise RfqError("أصل حساب الأجل غير معروف")
        self.invoice_discount.validate()
        integer(self.freight_amount, "الشحن")
        integer(self.minimum_order, "الحد الأدنى للطلب")
        integer(self.payment_days, "أيام الأجل")
        if self.free_freight_at is not None:
            integer(self.free_freight_at, "حد الشحن المجاني")
        if self.lead_days is not None:
            integer(self.lead_days, "أيام التوريد")
        previous = (-1, -1)
        for tier in self.order_tiers:
            integer(tier.minimum_value, "حد قيمة الخصم")
            integer(tier.minimum_qty, "حد كمية الخصم")
            tier.discount.validate()
            current = (tier.minimum_value, tier.minimum_qty)
            if (current[0] < previous[0] or current[1] < previous[1] or current == previous):
                raise RfqError("شرائح خصم السلة يجب أن تكون متزايدة دون تعارض")
            previous = current
        for name in ("payment_method", "warranty", "notes", "unmodeled_conditions"):
            text(getattr(self, name), name)


def quote_line_payload(line):
    """Keep the existing serialized bytes and request digests for known quantities."""
    result = asdict(line)
    if line.quantity_known is True:
        result.pop("quantity_known")
    return result


def encode(value):
    data = quote_line_payload(value) if isinstance(value, QuoteLine) else asdict(value)
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def offer_content_key(terms, lines):
    """Identity-independent commercial content for duplicate warnings, not authorization."""
    payloads = []
    for line in lines:
        payload = quote_line_payload(line)
        payload.pop("lot_key")
        payload["dot"] = line.dot_key() or None
        payloads.append(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return encode(terms), tuple(sorted(payloads))


def decode_terms(value):
    data = json.loads(value)
    data["invoice_discount"] = Discount(**data["invoice_discount"])
    data["order_tiers"] = tuple(OrderDiscount(t["minimum_value"], t["minimum_qty"],
                                               Discount(**t["discount"])) for t in data["order_tiers"])
    result = QuoteTerms(**data)
    result.validate()
    return result


def decode_line(value):
    data = json.loads(value)
    data["discount"] = Discount(**data["discount"])
    data["tiers"] = tuple(QuantityPrice(**t) for t in data["tiers"])
    result = QuoteLine(**data)
    result.validate()
    return result
