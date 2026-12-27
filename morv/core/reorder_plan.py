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


FAST, NORMAL_MOVE, SLOW, DEAD, MOVE_UNSURE = "fast", "normal", "slow", "dead", "unsure"
MOVE_TEXT = {FAST: "سريع", NORMAL_MOVE: "عادي", SLOW: "بطيء", DEAD: "راكد", MOVE_UNSURE: "بيانات غير كافية"}
TREND_UP, TREND_DOWN, TREND_FLAT, TREND_UNKNOWN = "up", "down", "flat", "unknown"
TREND_TEXT = {TREND_UP: "ارتفاع", TREND_DOWN: "انخفاض", TREND_FLAT: "ثبات", TREND_UNKNOWN: "غير محدد"}
FAST_FROM = Fraction(1)             # a unit a day or more
SLOW_BELOW = Fraction(1, 5)         # under a unit every five available days
MIN_HALF_DAYS = 4                   # available days each half of the window needs before a trend is stated
MIN_TREND_UNITS = 6                 # units sold in the whole window below which a trend means nothing


@dataclass(frozen=True)
class Movement:
    """How the item moves, from its real sales over the days it was available, and where sales are heading."""
    kind: str
    trend: str
    new: bool                       # first received inside the window: its history is short by nature
    speed: Fraction | None
    older_rate: Fraction | None
    recent_rate: Fraction | None
    reason: str


def _half_available(opening: int, events: list[tuple[str, int]], start: str, first_days: int, days: int):
    """Available days of each half; the later half starts with the balance the earlier one left."""
    mid = (date.fromisoformat(start) + timedelta(days=first_days)).isoformat()
    carried = opening + sum(q for d, q in events if d < mid)
    older = available_days(opening, [e for e in events if e[0] < mid], start, first_days)
    recent = available_days(carried, [e for e in events if e[0] >= mid], mid, days - first_days)
    return older, recent, mid


def movement(opening: int, events: list[tuple[str, int]], demand: dict[str, int], start: str, days: int,
             first_seen: str | None = None) -> Movement:
    """Classify the item and its sales trend from dated events and dated sellable demand of the window.

    `first_seen` is the date of the item's first stock movement ever, so a re-stocked old item is not new.
    Not enough available days, or too few sales, is said as such: it is never read as slow or as flat.
    """
    avail = available_days(opening, events, start, days)
    sold = max(0, sum(demand.values()))
    new = first_seen is not None and first_seen > start       # its very first stock movement is inside the window
    if avail < RELIABLE_DAYS:
        return Movement(MOVE_UNSURE, TREND_UNKNOWN, new, None, None, None,
                        f"بيانات غير كافية: متاح {ltr(avail)} يومًا فقط من {ltr(days)}؛ لا تصنيف ولا اتجاه")
    speed = Fraction(sold, avail)
    kind = DEAD if sold == 0 else FAST if speed >= FAST_FROM else SLOW if speed < SLOW_BELOW else NORMAL_MOVE
    first_days = days // 2
    older_days, recent_days, mid = _half_available(opening, events, start, first_days, days)
    older_units = max(0, sum(q for d, q in demand.items() if d < mid))
    recent_units = max(0, sum(q for d, q in demand.items() if d >= mid))
    base = f"{MOVE_TEXT[kind]}: بيع {ltr(sold)} خلال {ltr(avail)} يومًا متاحة ({ltr(_num(speed))} يوميًا)"
    if sold < MIN_TREND_UNITS or min(older_days, recent_days) < MIN_HALF_DAYS:
        why = ("مبيعات قليلة" if sold < MIN_TREND_UNITS else
               f"الأيام المتاحة في نصفي الفترة {ltr(older_days)} و{ltr(recent_days)} أقل من {ltr(MIN_HALF_DAYS)}")
        return Movement(kind, TREND_UNKNOWN, new, speed, None, None, f"{base}؛ الاتجاه غير محدد: {why}")
    older, recent = Fraction(older_units, older_days), Fraction(recent_units, recent_days)
    if recent > older and recent * 4 >= older * 5:
        trend = TREND_UP
    elif recent < older and recent * 5 <= older * 4:
        trend = TREND_DOWN
    else:
        trend = TREND_FLAT
    return Movement(kind, trend, new, speed, older, recent,
                    f"{base}؛ الاتجاه {TREND_TEXT[trend]}: {ltr(_num(older))} ثم {ltr(_num(recent))} يوميًا")


IN_TIME = "in_time"                # the offer arrives no later than the expected stock-out
LATE = "late"                      # the offer arrives after the expected stock-out
LEAD_MISSING = "lead_missing"      # the offer states no delivery time: arrival is never assumed
NO_DEADLINE = "no_deadline"        # no stock-out is expected from trusted data: nothing to compare with
UNCONFIRMED = "unconfirmed"        # in time for the items with a trusted date, but others have none: no verdict


@dataclass(frozen=True)
class Timing:
    """Delivery time of one offer against the earliest expected stock-out of the items it would supply."""
    kind: str
    lead_days: int | None
    days_left: Fraction | None       # days until the earliest expected stock-out; 0 when already out
    gap: Fraction | None             # lead minus days_left: above zero means it arrives after the stock-out


def stockout_days(p: Plan) -> Fraction | None:
    """Days until the item runs out: 0 when already out, None when no trusted speed says when."""
    if p.on_hand is not None and p.on_hand <= 0:
        return Fraction(0)
    return p.days_left


def offer_timing(lead_days: int | None, stockouts) -> Timing:
    """Compare a delivery time with the earliest stock-out of the supplied items; None means not known.

    Only a late arrival is certain from one item; in time is confirmed only when every item has a date.
    """
    stockouts = list(stockouts)
    known = [d for d in stockouts if d is not None]
    if not known:
        return Timing(NO_DEADLINE, lead_days, None, None)
    earliest = min(known)
    if lead_days is None:
        return Timing(LEAD_MISSING, None, earliest, None)
    gap = Fraction(lead_days) - earliest
    if gap > 0:
        return Timing(LATE, lead_days, earliest, gap)
    return Timing(IN_TIME if len(known) == len(stockouts) else UNCONFIRMED, lead_days, earliest, gap)


def timing_text(t: Timing) -> str:
    """One advisory sentence for a timing; empty when there is nothing to compare."""
    if t.kind == NO_DEADLINE:
        return ""
    left = "الرصيد نافد الآن" if t.days_left == 0 else f"ينفد الرصيد خلال {ltr(_num(t.days_left))} يومًا"
    if t.kind == LEAD_MISSING:
        return f"مدة التوريد غير مذكورة؛ لا يمكن التأكد من وصوله قبل النفاد ({left})"
    if t.kind == LATE:
        return f"توريد {ltr(t.lead_days)} يومًا يصل بعد النفاد المتوقع بنحو {ltr(_num(t.gap))} يومًا ({left})"
    if t.kind == UNCONFIRMED:
        return (f"توريد {ltr(t.lead_days)} يومًا يصل قبل النفاد المتوقع للأصناف ذات البيانات ({left})؛ "
                "لا توجد بيانات نفاد موثوقة لبقية الأصناف فلا حكم مؤكد")
    return f"توريد {ltr(t.lead_days)} يومًا يصل قبل النفاد المتوقع ({left})"


_SEVERITY = (LATE, LEAD_MISSING, UNCONFIRMED, IN_TIME, NO_DEADLINE)


def worst(timings) -> Timing | None:
    """The least safe timing of a plan's offers: late, no lead time, unconfirmed, in time, none."""
    return min(timings, key=lambda t: _SEVERITY.index(t.kind), default=None)
