"""Pure purchase suggestion: quantity and Arabic reason from stock, minimum and sales speed."""
from dataclasses import dataclass
from datetime import date, timedelta
from fractions import Fraction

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


# ---- Smart plan: sales speed over the days the item was actually available, lead time and safety days ----

URGENT = "urgent"                  # out now, or out before a shipment can arrive
NEAR = "near"                      # below the effective minimum or inside the safety days
NORMAL = "normal"                  # buying only to restore the usual cover
NONE = "none"                      # nothing to buy
UNSURE = "unsure"                  # the data needed for a safe figure is missing
PRIORITIES = (URGENT, NEAR, NORMAL, NONE, UNSURE)
PRIORITY_TEXT = {URGENT: "عاجل", NEAR: "قريب", NORMAL: "طبيعي", NONE: "لا حاجة للشراء", UNSURE: "بيانات غير كافية"}
RELIABLE_DAYS = 7                  # fewer available days than this: the sales speed is not trusted
MAX_SETTING_DAYS = 365


@dataclass(frozen=True)
class Plan:
    """One item's smart result; every field is derived from the inputs and none is a placeholder."""
    priority: str
    qty: int | None                 # None: unknown, never a made-up number
    approved_min: int
    suggested_min: int | None       # None when the speed, lead time or safety days are missing
    effective_min: int
    target: int | None
    on_hand: int | None
    speed_per_day: Fraction | None    # sound net units per available day; None when not trusted
    available_days: int
    window_days: int
    cover_days: int
    lead_days: int | None
    safety_days: int | None
    days_left: Fraction | None       # days the balance lasts at that speed
    runs_out_before_arrival: bool
    reason: str


def available_days(opening: int, events: list[tuple[str, int]], start: str, days: int) -> int:
    """Days of the window on which the item could be sold: a daily estimate, never a measure of hours.

    A day counts when the balance at its start is above zero, or when units arrived that day (so an item
    received and sold out on the same day still counts). `events` are (date, signed quantity) in any order.
    """
    first = date.fromisoformat(start)
    by_day: dict[str, list[int]] = {}
    for day, qty in events:
        by_day.setdefault(day, []).append(qty)
    balance, count = opening, 0
    for offset in range(days):
        day = (first + timedelta(days=offset)).isoformat()
        deltas = by_day.get(day, [])
        arrived = sum(q for q in deltas if q > 0)
        if balance > 0 or arrived > 0:
            count += 1
        balance += sum(deltas)
    return count


def plan(on_hand: int | None, approved_min: int | None, sound_sold: int, avail_days: int, window_days: int,
         cover_days: int, lead_days: int | None, safety_days: int | None) -> Plan:
    """Effective minimum = max(approved, suggested); target = max(that, cover-day demand).
    Quantity = max(0, target - confirmed on hand); safety days sit only in the suggested minimum."""
    approved = max(0, approved_min or 0)
    reliable = avail_days >= RELIABLE_DAYS
    sold = max(0, sound_sold)
    speed = Fraction(sold, avail_days) if reliable else None

    def units(days: int) -> int:                     # Whole units over `days` at the speed, rounded up in integers
        return -(-(sold * days) // avail_days)

    suggested = None
    if reliable and lead_days is not None and safety_days is not None:
        suggested = units(lead_days + safety_days)
    effective = max(approved, suggested or 0)
    cover_demand = units(cover_days) if reliable else None
    target = None if on_hand is None else max(effective, cover_demand or 0)
    qty = None if on_hand is None else max(0, target - max(0, on_hand))
    days_left = None
    late = short = False
    if on_hand is not None and reliable and sold:
        days_left = Fraction(max(0, on_hand) * avail_days, sold)
        late = lead_days is not None and max(0, on_hand) * avail_days < lead_days * sold
        short = (lead_days is not None and safety_days is not None
                 and max(0, on_hand) * avail_days < (lead_days + safety_days) * sold)

    def make(priority, reason):
        return Plan(priority, qty, approved, suggested, effective, target, on_hand, speed, avail_days, window_days,
                    cover_days, lead_days, safety_days, days_left, late, reason)

    if on_hand is None:
        return make(UNSURE, "الرصيد غير معروف لعدم وجود حركة مخزون؛ لا توجد كمية مقترحة")
    on_hand = max(0, on_hand)
    if speed is None and approved == 0:
        return make(UNSURE, f"الصنف متاح {ltr(avail_days)} يومًا فقط من {ltr(window_days)} ولا حد معتمد؛ "
                            "سرعة البيع غير موثوقة ولا توجد كمية مقترحة")
    basis = _basis(speed, avail_days, window_days, cover_days, lead_days, safety_days, suggested, approved, effective)
    if late:
        out = f"ينفد الرصيد خلال {ltr(_num(days_left))} يومًا قبل وصول الشحنة بعد {ltr(lead_days)} يومًا"
        note = "؛ اطلب توريدًا أسرع أو شحنة عاجلة جزئية، فالكمية وحدها لا تمنع النفاد"
        return make(URGENT, f"{out}{note}. {basis}")
    if on_hand == 0 and (effective > 0 or (speed or 0) > 0):
        return make(URGENT, f"نفد الرصيد. {basis}")
    if qty == 0:
        return make(NONE, f"الرصيد {ltr(on_hand)} يغطي الهدف {ltr(target)}. {basis}")
    if on_hand < effective or short:
        return make(NEAR, f"الرصيد {ltr(on_hand)} دون الحد الفعّال {ltr(effective)} أو داخل أيام الأمان. {basis}")
    return make(NORMAL, f"شراء لاستعادة تغطية {ltr(cover_days)} يومًا. {basis}")


def _num(value: Fraction) -> str:
    """A day count or speed for display: whole numbers without a decimal point, else two places."""
    if value.denominator == 1:
        return str(value.numerator)
    hundredths = (value * 100 * 2 + 1) // 2          # Half up in exact integers
    whole, part = divmod(int(hundredths), 100)
    return f"{whole}.{part:02d}".rstrip("0")


def _basis(speed, avail_days, window_days, cover_days, lead, safety, suggested, approved, effective) -> str:
    parts = []
    if speed is not None:
        parts.append(f"البيع {ltr(_num(speed))} يوميًا على {ltr(avail_days)} يومًا متاحة من {ltr(window_days)}")
    else:
        parts.append("سرعة البيع غير موثوقة فاعتُمد الحد المعتمد")
    if suggested is not None:
        parts.append(f"الحد المقترح {ltr(suggested)} (توريد {ltr(lead)} + أمان {ltr(safety)} يومًا)")
    elif speed is not None:
        parts.append("مدة التوريد أو أيام الأمان غير محددة فلا حد مقترح")
    parts.append(f"الحد الفعّال {ltr(effective)}" + (f" (المعتمد {ltr(approved)})" if approved != effective else ""))
    return "، ".join(parts)
