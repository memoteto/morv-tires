"""Advisory delivery-time check: cheapest offer versus the offer that arrives before stock-out."""
from morv.core import reorder_plan


class TimingMixin:
    def offer_timing(self, index: int) -> reorder_plan.Timing:
        """Delivery time of one offer against the earliest expected stock-out of the needed items it supplies."""
        offer = self.data.offers[index]
        need_by_line = {n.request_line_id: n.item_id for n in self.data.needs}
        links = dict(self.data.matches)
        covered = {need_by_line[links[lid]] for lid in offer.line_ids if links.get(lid) in need_by_line}
        return reorder_plan.offer_timing(offer.terms.lead_days, [self.stockout_days.get(i) for i in covered])

    def compute_timing_notes(self) -> list[str]:
        """Sentences about arrival versus stock-out; an unknown delivery time is never read as in time."""
        if not self.stockout_days or not self.data or not self.data.needs:
            return []
        name = lambda i: self.data.offers[i].name
        complete = [r for r in self.ranking.values() if r.plan and r.plan.complete]
        if not complete:                          # no single offer covers the basket: judge the chosen plan's offers
            plan = self.plan
            notes = []
            for index in sorted({i for i, _ in (plan.baskets if plan else ())}):
                text = reorder_plan.timing_text(self.offer_timing(index))
                if text:
                    notes.append(f"{name(index)}: {text}")
            return notes
        cheapest = min(complete, key=lambda r: (bool(r.plan.warnings), r.plan.economic, r.plan.payable))
        timing = self.offer_timing(cheapest.offer_index)
        notes = []
        text = reorder_plan.timing_text(timing)
        if text:
            notes.append(f"الأقل تكلفة: {name(cheapest.offer_index)} — {text}")
        if timing.kind in (reorder_plan.LATE, reorder_plan.LEAD_MISSING):
            safe = [r for r in complete if self.offer_timing(r.offer_index).kind
                    in (reorder_plan.IN_TIME, reorder_plan.NO_DEADLINE)]
            if safe:
                best = min(safe, key=lambda r: (bool(r.plan.warnings), r.plan.economic, r.plan.payable))
                notes.append(f"الأقل تكلفة بين العروض التي تصل قبل النفاد: {name(best.offer_index)} — "
                             f"{reorder_plan.timing_text(self.offer_timing(best.offer_index)) or 'لا نفاد متوقع'}")
            else:
                notes.append("لا يوجد عرض كامل مؤكد وصوله قبل النفاد المتوقع")
        return notes

    def show_timing(self):
        """Fill the timing line under the result card and add it to the comparison alerts."""
        self.timing_notes = self.compute_timing_notes()
        self.timing_alert = bool(self.timing_notes)
        self.timing_label.setText("\n".join(self.timing_notes))
        self.timing_label.setVisible(self.timing_alert)
        if self.timing_alert:
            self.feedback = "\n".join(part for part in (getattr(self, "feedback", ""),
                                                        "توقيت التوريد:", *self.timing_notes) if part)
