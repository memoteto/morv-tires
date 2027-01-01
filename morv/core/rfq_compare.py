"""RFQ comparison rules: offer eligibility, plan pricing and bounded search over whole-unit splits."""
from dataclasses import dataclass
from itertools import product
from datetime import date
import time

from morv.core import dot
from morv.core.money import fmt
from morv.core.rfq import QuoteLine, QuoteTerms, RfqError

MAX_CASES = 50_000
MAX_MILLISECONDS = 1000
DOT_GAP_WEEKS = 8
UNKNOWN_AGE = 10_000      # an unknown DOT ranks as the oldest when everything else ties


@dataclass(frozen=True)
class Need:
    request_line_id: int
    item_id: int
    qty: int
    minimum_year: int | None = None
    notes: str = ""


@dataclass(frozen=True)
class Offer:
    quote_id: int
    supplier_id: int
    name: str
    terms: QuoteTerms
    lines: tuple[QuoteLine, ...]
    line_ids: tuple[int, ...]
    state: str = "offered"
    expires: str = ""
    alternative_group: int | None = None
    capacity_groups: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class Issue:
    reason: str
    hard: bool


@dataclass(frozen=True)
class Pick:
    offer_index: int
    line_index: int
    qty: int


@dataclass(frozen=True)
class Plan:
    picks: tuple[Pick, ...]
    economic: int
    payable: int
    baskets: tuple
    shortfalls: tuple[tuple[int, int], ...]
    warnings: tuple[str, ...]

    @property
    def complete(self) -> bool:
        return not self.shortfalls


@dataclass(frozen=True)
class Suggestion:
    plan: Plan | None
    proven: bool
    examined: int
    feasible: int
    elapsed_ms: int
    stopped: str
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class OfferResult:
    offer_index: int
    plan: Plan | None
    proven: bool
    reasons: tuple[str, ...]


def offer_issues(offer: Offer, today: str) -> list[Issue]:
    issues = []
    if offer.state != "offered":
        issues.append(Issue("العرض مسحوب", True))
    if offer.expires and offer.expires < today:
        issues.append(Issue("العرض منتهي الصلاحية", True))
    if offer.terms.price_mode == "unknown":
        issues.append(Issue("أساس الضريبة غير محدد", True))
    if offer.terms.unmodeled_conditions.strip():
        issues.append(Issue("شروط غير ممثلة حسابيًا", False))
    return issues


def line_issues(need: Need, line: QuoteLine, terms: QuoteTerms) -> list[Issue]:
    issues = []
    if need.notes.strip():
        issues.append(Issue('اشتراطات نصية تحتاج مراجعة يدوية', False))
    if line.unit_price is None:
        issues.append(Issue("سعر غير مقدم", True))
    if not line.quantity_known:
        issues.append(Issue("كمية العرض غير محددة", True))
    elif line.available_qty <= 0:
        issues.append(Issue("لا كمية متاحة", True))
    if terms.price_mode != "none" and (line.tax_rate_bp is None or line.deductible is None):
        issues.append(Issue("نسبة الضريبة أو قابلية خصمها غير محددة", True))
    if line.conformity == "different":
        issues.append(Issue("غير مطابق للمواصفات", False))
    if line.offered_item_id not in (None, need.item_id) and line.conformity != "match":
        issues.append(Issue("صنف بديل غير مؤكد المطابقة", False))
    if need.minimum_year is not None:
        if not line.dot:
            issues.append(Issue("DOT غير معلوم والطلب يشترط سنة تصنيع", False))
        elif 2000 + dot.mfg_key(line.dot) // 100 < need.minimum_year:
            issues.append(Issue("DOT أقدم من سنة التصنيع المطلوبة", False))
    return issues


def _age(line: QuoteLine, today: date) -> int | None:
    return dot.age_weeks(line.dot, today) if line.dot else None


def _staleness(picks, offers, today: str) -> int:
    """Quantity-weighted DOT age of a plan in weeks: the tie-break that prefers fresher tyres."""
    day = date.fromisoformat(today)
    total = 0
    for pick in picks:
        age = _age(offers[pick.offer_index].lines[pick.line_index], day)
        total += pick.qty * (UNKNOWN_AGE if age is None else age)
    return total


def dot_notes(needs, offers, plan: Plan, today: str, gap_weeks: int = DOT_GAP_WEEKS) -> tuple[str, ...]:
    """Notes where the chosen batch is much older (or of unknown DOT) than another eligible offer's batch."""
    day = date.fromisoformat(today)
    usable = [i for i, o in enumerate(offers) if not offer_issues(o, today)]
    notes = []
    for pick in plan.picks:
        chosen_offer = offers[pick.offer_index]
        chosen = chosen_offer.lines[pick.line_index]
        need = next((n for n in needs if n.request_line_id == chosen.request_line_id), None)
        if need is None:
            continue
        age = _age(chosen, day)
        rivals = []
        for i in usable:
            for j, line in enumerate(offers[i].lines):
                if (i, j) == (pick.offer_index, pick.line_index) or line.request_line_id != need.request_line_id:
                    continue
                if line_issues(need, line, offers[i].terms):
                    continue
                other = _age(line, day)
                if other is not None and (age is None or other <= age - gap_weeks):
                    rivals.append((other, line.unit_price, i, line))
        if not rivals:
            continue
        other, price, i, line = min(rivals, key=lambda r: (r[0], r[1], r[2]))
        extra = f"، وسعره أعلى بـ{fmt(price - chosen.unit_price)}" if price > chosen.unit_price else ""
        if age is None:
            notes.append(f"DOT غير معروف للعرض المختار ({chosen_offer.name})؛ عند {offers[i].name} DOT {line.dot}{extra}")
        else:
            notes.append(f"DOT {chosen.dot} ({chosen_offer.name}) أقدم بـ{age - other} أسبوعًا من DOT {line.dot} عند "
                         f"{offers[i].name}{extra}")
    return tuple(dict.fromkeys(notes))


def _need_map(needs):
    return {need.request_line_id: need for need in needs}


def _check_capacities(offers, picks):
    alternatives, taken, limits = {}, {}, {}
    for pick in picks:
        offer = offers[pick.offer_index]
        if offer.alternative_group is not None:
            previous = alternatives.setdefault(offer.alternative_group, pick.offer_index)
            if previous != pick.offer_index:
                raise RfqError("عروض المورد بدائل تجارية؛ لا تجمع كمياتها دون إثبات الاستقلال")
        if offer.capacity_groups:
            group, available = offer.capacity_groups[pick.line_index]
            limits[group] = min(limits.get(group, available), available)
            taken[group] = taken.get(group, 0) + pick.qty
            if taken[group] > limits[group]:
                raise RfqError("الكمية المختارة تتجاوز الإتاحة المشتركة لدفعات المورد")


def build_plan(needs, offers, picks, price, today: str) -> Plan:
    """Price each supplier basket with the injected calculator; refuse over-buying and unusable offers."""
    picks = tuple(picks)
    _check_capacities(offers, picks)
    by_need = _need_map(needs)
    grouped: dict[int, list[Pick]] = {}
    taken: dict[int, int] = {}
    seen = set()
    for pick in picks:
        if (pick.offer_index, pick.line_index) in seen:
            raise RfqError("دفعة مكررة في الاختيار")
        seen.add((pick.offer_index, pick.line_index))
        if type(pick.qty) is not int or pick.qty <= 0:
            raise RfqError("الكمية المختارة يجب أن تكون موجبة")
        line = offers[pick.offer_index].lines[pick.line_index]
        need = by_need.get(line.request_line_id)
        if need is None:
            raise RfqError("الدفعة لا تخص سطرًا في الطلب")
        if pick.qty > line.available_qty:
            raise RfqError("الكمية المختارة أكبر من المتاح في العرض")
        taken[need.request_line_id] = taken.get(need.request_line_id, 0) + pick.qty
        if taken[need.request_line_id] > need.qty:
            raise RfqError("الكمية المختارة أكبر من المطلوب؛ لا شراء زائد")
        grouped.setdefault(pick.offer_index, []).append(pick)
    if not grouped:
        raise RfqError("اختر كمية موجبة واحدة على الأقل")
    baskets, warnings, ordered = [], [], []
    for index in sorted(grouped):
        offer = offers[index]
        for issue in offer_issues(offer, today):
            if issue.hard:
                raise RfqError(f"{offer.name}: {issue.reason}")
            warnings.append(f"{offer.name}: {issue.reason}")
        chosen = sorted(grouped[index], key=lambda p: p.line_index)
        lines = tuple(offer.lines[p.line_index] for p in chosen)
        for line in lines:
            for issue in line_issues(by_need[line.request_line_id], line, offer.terms):
                if issue.hard:
                    raise RfqError(f"{offer.name}: {issue.reason}")
                warnings.append(f"{offer.name}: {issue.reason}")
        basket = price(lines, offer.terms, tuple(p.qty for p in chosen))
        warnings.extend(f"{offer.name}: {w}" for w in basket.warnings)
        baskets.append((index, basket))
        ordered.extend(chosen)
    shortfalls = tuple((need.request_line_id, need.qty - taken.get(need.request_line_id, 0))
                       for need in needs if need.qty > taken.get(need.request_line_id, 0))
    return Plan(tuple(ordered), sum(b.economic for _, b in baskets), sum(b.payable for _, b in baskets),
                tuple(baskets), shortfalls, tuple(dict.fromkeys(warnings)))


class _SearchStopped(Exception):
    pass


def _ways(total: int, caps: list[int], limit=MAX_CASES, check=lambda: None) -> int:
    # Count only up to the proof limit; complementing quantities reduces the table size.
    total = min(total, sum(caps) - total)
    if total < 0:
        return 0
    if total == 0 or len(caps) == 1:
        return 1
    if total > limit:
        return limit + 1
    table = [1] + [0] * total
    for cap in caps:
        check()
        window = 0
        counts = []
        for n in range(total + 1):
            if n % 256 == 0:
                check()
            window += table[n]
            if n > cap:
                window -= table[n - cap - 1]
            counts.append(min(window, limit + 1))
        table = counts
    return table[total]


def _splits(total: int, caps: list[int], candidates, limit: int, check):
    rest = [0] * (len(caps) + 1)
    for i in range(len(caps) - 1, -1, -1):
        rest[i] = rest[i + 1] + caps[i]
    found = []

    def choices(i, left):
        low, top = max(0, left - rest[i + 1]), min(caps[i], left)
        return iter(candidates(i, left, low, top))

    stack = [(total, choices(0, total))]
    path = []
    while stack and len(found) < limit:
        check()
        left, iterator = stack[-1]
        qty = next(iterator, None)
        if qty is None:
            stack.pop()
            if path:
                path.pop()
        elif len(stack) == len(caps):
            found.append([*path, qty])
        else:
            path.append(qty)
            stack.append((left - qty, choices(len(stack), left - qty)))
    return found


def _candidate_quantities(line, terms, left, low, top):
    marks = {low, top}
    marks.update(q for tier in line.tiers for q in (tier.minimum - 1, tier.minimum)
                 if low <= q <= top)
    if terms.minimum_order or terms.free_freight_at is not None or terms.order_tiers:
        # These are search seeds, not proofs of the commercial threshold after basket pricing.
        marks.update((left // 2, (left + 1) // 2))
        thresholds = [terms.minimum_order, terms.free_freight_at or 0]
        thresholds.extend(tier.minimum_value for tier in terms.order_tiers)
        for value in thresholds:
            q = (value + line.unit_price - 1) // line.unit_price
            marks.update((q - 1, q, q + 1, left - q))
        marks.update(tier.minimum_qty for tier in terms.order_tiers)
    return sorted((q for q in marks if low <= q <= top), reverse=True)


def search(needs, offers, price, today: str, *, only_offer: int | None = None, max_cases: int = MAX_CASES,
           max_ms: int = MAX_MILLISECONDS, clock=time.monotonic_ns, cancelled=lambda: False,
           prefer_warning_free=False) -> Suggestion:
    """Cheapest complete plan by economic cost; proven only when every whole-unit split was priced."""
    start = clock()
    def check():
        if cancelled():
            raise _SearchStopped("cancelled")
        if (clock() - start) // 1_000_000 > max_ms:
            raise _SearchStopped("time")

    try:
        check()
        usable = [i for i, o in enumerate(offers)
                  if (only_offer is None or i == only_offer) and not offer_issues(o, today)]
        cells, reasons = [], []
        for need in needs:
            check()
            mine = [(i, j) for i in usable for j, line in enumerate(offers[i].lines)
                    if line.request_line_id == need.request_line_id and not line_issues(need, line, offers[i].terms)]
            mine.sort(key=lambda c: (offers[c[0]].lines[c[1]].unit_price, c))
            if sum(offers[i].lines[j].available_qty for i, j in mine) < need.qty:
                reasons.append(f"لا توجد كمية مؤهلة تغطي السطر {need.request_line_id}")
            cells.append(mine)
        if reasons:
            return Suggestion(None, True, 0, 0, (clock() - start) // 1_000_000, "", tuple(reasons))
        caps = [[min(offers[i].lines[j].available_qty, need.qty) for i, j in mine]
                for need, mine in zip(needs, cells, strict=True)]
        space = 1
        for need, cap in zip(needs, caps, strict=True):
            space *= _ways(need.qty, cap, max_cases, check)
            if space > max_cases:
                break
        exhaustive = space <= max_cases
        options = []
        for need, mine, cap in zip(needs, cells, caps, strict=True):
            def candidates(i, left, low, top, mine=mine):
                if exhaustive:
                    return range(top, low - 1, -1)
                oi, li = mine[i]
                return _candidate_quantities(offers[oi].lines[li], offers[oi].terms, left, low, top)
            options.append(_splits(need.qty, cap, candidates, max_cases, check))
    except _SearchStopped as error:
        return Suggestion(None, False, 0, 0, (clock() - start) // 1_000_000, str(error))
    cache, best, best_key = {}, None, None
    examined = feasible = 0
    stopped = ""
    failures: list[str] = []

    def basket(index, group):
        key = (index, group)
        if key not in cache:
            offer = offers[index]
            try:
                cache[key] = price(tuple(offer.lines[j] for j, _ in group), offer.terms, tuple(q for _, q in group))
            except RfqError as error:
                cache[key] = str(error)
        return cache[key]

    for combo in product(*options):
        if examined >= max_cases:
            stopped = "cases"
            break
        if examined % 64 == 0 and (cancelled() or (clock() - start) // 1_000_000 > max_ms):
            stopped = "cancelled" if cancelled() else "time"
            break
        examined += 1
        groups: dict[int, list] = {}
        for mine, vector in zip(cells, combo, strict=True):
            for (i, j), qty in zip(mine, vector, strict=True):
                if qty:
                    groups.setdefault(i, []).append((j, qty))
        try:
            _check_capacities(offers, [Pick(i, j, q) for i, group in groups.items() for j, q in group])
        except RfqError as error:
            if str(error) not in failures and len(failures) < 3:
                failures.append(str(error))
            continue
        results = [(i, basket(i, tuple(sorted(group)))) for i, group in sorted(groups.items())]
        bad = [r for _, r in results if isinstance(r, str)]
        if bad:
            if bad[0] not in failures and len(failures) < 3:
                failures.append(bad[0])
            continue
        feasible += 1
        key = (bool(prefer_warning_free and any(r.warnings for _, r in results)),
               sum(r.economic for _, r in results), sum(r.payable for _, r in results),
               _staleness([Pick(i, j, q) for i, group in groups.items() for j, q in group], offers, today),
               len(results),
               tuple(sorted((i, j, q) for i, group in groups.items() for j, q in group)))
        if best_key is None or key < best_key:
            best_key, best = key, key[-1]
    if best is None:
        return Suggestion(None, exhaustive and not stopped, examined, feasible, (clock() - start) // 1_000_000, stopped or ("" if exhaustive else "restricted"),
                          tuple(failures) or ("لا توجد خطة كاملة تحقق شروط العروض",))
    plan = build_plan(needs, offers, [Pick(i, j, q) for i, j, q in best], price, today)
    return Suggestion(plan, exhaustive and not stopped, examined, feasible, (clock() - start) // 1_000_000,
                      stopped or ("" if exhaustive else "restricted"), tuple(failures))


def compare_offers(needs, offers, price, today: str, **limits) -> list[OfferResult]:
    """One complete plan per offer (that supplier only), cheapest economic first; others carry reasons."""
    ranked, left = [], []
    for index, offer in enumerate(offers):
        problems = [issue.reason for issue in offer_issues(offer, today)]
        if problems:
            left.append(OfferResult(index, None, True, tuple(problems)))
            continue
        found = search(needs, offers, price, today, only_offer=index, **limits)
        row = OfferResult(index, found.plan, found.proven, found.reasons)
        (ranked if found.plan else left).append(row)
    ranked.sort(key=lambda r: (bool(limits.get("prefer_warning_free") and r.plan.warnings),
                               r.plan.economic, r.plan.payable, _staleness(r.plan.picks, offers, today),
                               offers[r.offer_index].supplier_id))
    return ranked + left
