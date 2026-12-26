"""Pure purchase suggestion: quantity and Arabic reason from stock, minimum and sales speed."""
from dataclasses import dataclass

from morv.core.text import ltr

UNKNOWN_STOCK = "unknown_stock"    # no stock history: the balance is not known
NO_MINIMUM = "no_minimum"          # no minimum is set: no shortage can be measured
ENOUGH = "enough"                  # the balance already reaches the minimum
NO_SALES = "no_sales"              # no net sales in the period: only the shortage is suggested
MINIMUM = "minimum"                # sales over the cover days fit inside the minimum
COVER = "cover"                    # sales over the cover days exceed the minimum

MAX_DAYS = 3650


@dataclass(frozen=True)
class Suggestion:
    code: str
    qty: int | None         # None means unknown: never a placeholder number
    on_hand: int | None
    min_qty: int | None
    sold: int
    days: int
    cover_days: int


def suggest(on_hand: int | None, min_qty: int | None, sold: int, days: int, cover_days: int) -> Suggestion:
    """Order up to max(minimum, sales over the cover days) and never below the shortage to the minimum.

    Sales are net units in the period (negative nets count as zero). The cover demand is
    sold * cover_days / days rounded UP to a whole unit, so rounding never under-orders.
    """
    for value, label in ((days, "days"), (cover_days, "cover_days")):
        if type(value) is not int or not 1 <= value <= MAX_DAYS:
            raise ValueError(f"{label} must be a whole number of days between 1 and {MAX_DAYS}")
    sold = max(0, sold)

    def make(code, qty):
        return Suggestion(code, qty, on_hand, min_qty, sold, days, cover_days)

    if on_hand is None:
        return make(UNKNOWN_STOCK, None)
    if min_qty is None or min_qty <= 0:
        return make(NO_MINIMUM, None)
    on_hand = max(0, on_hand)
    if on_hand >= min_qty:
        return make(ENOUGH, 0)
    demand = -(-sold * cover_days // days)
    target = max(min_qty, demand)
    code = NO_SALES if sold == 0 else COVER if demand > min_qty else MINIMUM
    return make(code, target - on_hand)


def reason_text(s: Suggestion) -> str:
    if s.code == UNKNOWN_STOCK:
        return "الرصيد غير معروف لعدم وجود حركة مخزون؛ لا توجد كمية مقترحة"
    if s.code == NO_MINIMUM:
        return "لا يوجد حد أدنى للصنف؛ لا توجد كمية مقترحة"
    head = f"الرصيد {ltr(s.on_hand)} " + ("غير أقل من" if s.code == ENOUGH else "أقل من") + f" الحد {ltr(s.min_qty)}"
    if s.code == ENOUGH:
        return head + "؛ لا حاجة لطلب"
    if s.code == NO_SALES:
        return head + f"؛ لا مبيعات خلال {ltr(s.days)} يومًا → الوصول إلى الحد فقط"
    sales = f"؛ البيع {ltr(s.sold)} خلال {ltr(s.days)} يومًا"
    if s.code == MINIMUM:
        return head + sales + " يغطيه الحد → الوصول إلى الحد"
    return head + sales + f" → تغطية {ltr(s.cover_days)} يومًا"
