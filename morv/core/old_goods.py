"""Pure rules for old goods received from a customer as part of paying a sale invoice."""
from dataclasses import dataclass

from morv.core import tax

CATEGORIES = {"battery": "بطاريات قديمة", "tire": "إطارات قديمة"}
MAX_LINES = 6
# Both categories share the accounts the chart already carries for old batteries.
STOCK_ACCOUNT = "1420"
REVENUE_ACCOUNT = "4150"
COST_ACCOUNT = "5130"
SALE_METHODS = ("cash", "card", "transfer", "wallet")
RETURN_HANDLING = ("item", "value")


class OldGoodsError(ValueError):
    """Old-goods input refused, with a message fit to show."""


@dataclass(frozen=True)
class TradeIn:
    category: str
    description: str
    qty: int
    value: int


def check_trade_ins(items: list[TradeIn], invoice_total: int) -> int:
    """The agreed value pays part of the invoice, so it must leave some amount due in money."""
    if len(items) > MAX_LINES:
        raise OldGoodsError(f"الحد الأقصى {MAX_LINES} أصناف للقديم في الفاتورة")
    for no, it in enumerate(items, start=1):
        if it.category not in CATEGORIES:
            raise OldGoodsError(f"القديم {no}: النوع غير معروف")
        if not (it.description or "").strip() or len(it.description.strip()) > 120:
            raise OldGoodsError(f"القديم {no}: الوصف مطلوب ولا يزيد على 120 حرفًا")
        if type(it.qty) is not int or it.qty <= 0:
            raise OldGoodsError(f"القديم {no}: العدد عدد صحيح موجب")
        if type(it.value) is not int or it.value <= 0:
            raise OldGoodsError(f"القديم {no}: القيمة عدد صحيح موجب بالقرش")
    value = sum(it.value for it in items)
    if value >= invoice_total:
        raise OldGoodsError("قيمة القديم يجب أن تكون أقل من إجمالي الفاتورة ويبقى مبلغ مستحق")
    return value


def sale_amounts(price: int, rate_bp: int, enabled: bool, inclusive: bool) -> tuple[int, int, int]:
    """(net revenue, tax, gross) for one old-goods sale; no automatic exemption, the general rate applies."""
    if type(price) is not int or price <= 0:
        raise OldGoodsError("سعر البيع عدد صحيح موجب بالقرش")
    if not enabled:
        return price, 0, price
    if inclusive:
        net, vat = tax.split_inclusive(price, rate_bp)
        return net, vat, price
    vat = tax.tax_on_exclusive(price, rate_bp)
    return price, vat, price + vat


def deal_breakeven(remaining_value: int, remaining_qty: int, new_profit: int, realized_old_profit: int,
                   rate_bp: int) -> tuple[int | None, int | None]:
    """(breakeven price before tax, the same price including tax) for the old item still physically held.

    Gated on quantity, not book value: a unit can still sit on the shelf with a book value of zero (today's
    own cost split never lets that happen while it alone remains, but nothing here should assume that holds
    forever), and hiding the price there would hide a real recovery opportunity. Both None together: nothing
    physically left to sell, or the deal has no open loss to recover in the first place.
    """
    deficit = -(new_profit + realized_old_profit)             # the deal's realized loss, if any
    if remaining_qty <= 0 or deficit <= 0:
        return None, None
    before_tax = remaining_value + deficit
    with_tax = sale_amounts(before_tax, rate_bp, True, False)[2]   # gross, entered as tax-exclusive
    return before_tax, with_tax
