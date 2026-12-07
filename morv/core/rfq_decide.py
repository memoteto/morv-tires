"""Pure plan decision for the supplier-offer comparison: ranking, search, notes and manual plans."""
from dataclasses import replace

from morv.core.rfq_compare import Pick, build_plan, compare_offers, line_issues, offer_issues, search


def cells_and_eligible(data):
    cells, eligible = {}, {}
    by_need = {n.request_line_id: n for n in data.needs}
    for oi, offer in enumerate(data.offers):
        issues = offer_issues(offer, data.today)
        for li, line in enumerate(offer.lines):
            key = (line.request_line_id, oi)
            cells.setdefault(key, []).append((li, line))
            need = by_need[line.request_line_id]
            if not issues and not line_issues(need, line, offer.terms) and line.available_qty >= need.qty:
                eligible.setdefault(key, []).append(line)
    return cells, eligible


def _distribution(data, ranked, price, advisory, cancelled):
    found = search(data.needs, data.offers, price, data.today, cancelled=cancelled, prefer_warning_free=advisory)
    if advisory and not found.proven:
        # A bounded distribution must not discard a known feasible single-supplier plan.
        baseline = next((r.plan for r in ranked if r.plan and r.plan.complete), None)

        def plan_key(candidate):
            return bool(candidate.warnings), candidate.economic, candidate.payable
        if baseline and (not found.plan or plan_key(baseline) < plan_key(found.plan)):
            found = replace(found, plan=baseline)
    return found


def _best_complete(ranked, selection, advisory):
    plan, method, note = None, 'manual', ''
    full = [r for r in ranked if r.plan and r.plan.complete]
    if full:
        proven = all(r.proven for r in ranked)
        plan, method = full[0].plan, 'best_complete' if proven and len(selection) > 1 else 'manual'
        if len(selection) == 1:
            note = ('النتيجة التقديرية للعرض المحدد' if advisory else
                    'كميات الشراء محسوبة من العرض المحدد؛ راجعها واكتب سبب الاعتماد.')
        else:
            note = ('أفضل مورد واحد بالتكلفة الاقتصادية' if proven else
                    'عرض كامل عُثر عليه دون إثبات الأمثلية' if advisory else
                    'عرض كامل عُثر عليه دون إثبات الأمثلية؛ يلزم اعتماد يدوي مع سبب')
    else:
        note = 'لا يوجد عرض كامل متحقق آليًا؛ راجع الاشتراطات أو اختر يدويًا.'
    return plan, method, note


def _suggestion(found, advisory):
    plan, method = found.plan, 'suggestion'
    note = (('أقل تكلفة محسوبة بين الموردين' if advisory else 'أفضل توزيع للشراء') if found.proven else
            'اقتراح محدود؛ لم تثبت الأمثلية') if plan else (
                'لا توجد تغطية كاملة مؤهلة' if found.proven else
                'لم يعثر البحث المحدود على تغطية كاملة؛ لا يعني ذلك تعذرها')
    if not plan and found.reasons:
        note += ': ' + ' · '.join(found.reasons)
    if advisory and plan and plan.warnings:
        note = 'نتيجة تقديرية تحتاج مراجعة التنبيهات'
    return plan, method, note


def _manual(data, picks, price):
    plan, note = None, ''
    chosen = [Pick(oi, li, picks[lid]) for oi, o in enumerate(data.offers)
              for li, lid in enumerate(o.line_ids) if picks.get(lid)]
    where = {lid for offer in data.offers for lid in offer.line_ids}
    if any(qty and lid not in where for lid, qty in picks.items()):
        note = 'بعض الدفعات المختارة لم تعد مربوطة بالاحتياج؛ راجع الربط أو صفّر كميات الشراء.'
    else:
        try:
            plan = build_plan(data.needs, data.offers, chosen, price, data.today)
        except ValueError as error:
            note = str(error)
    return plan, note


def decide(data, *, operation, picks, wanted, selection, advisory, price, cancelled):
    """The (ranking, plan, note, method, cells, eligible, found) of one refresh of the comparison."""
    ranking, plan, note, method, found = {}, None, '', 'manual', None
    cells, eligible = cells_and_eligible(data)
    if data.needs:
        ranked = compare_offers(data.needs, data.offers, price, data.today, cancelled=cancelled,
                                prefer_warning_free=advisory)
        ranking = {r.offer_index: r for r in ranked}
        if advisory or operation == 'suggestion':
            found = _distribution(data, ranked, price, advisory, cancelled)
        if operation == 'best_complete':
            plan, method, note = _best_complete(ranked, selection, advisory)
        elif operation == 'suggestion':
            plan, method, note = _suggestion(found, advisory)
        elif any(picks.values()):
            plan, note = _manual(data, picks, price)
    if not wanted:
        note = 'أدخل الكميات المطلوبة؛ المتاح ليس هو الاحتياج.'
    return ranking, plan, note, method, cells, eligible, found
