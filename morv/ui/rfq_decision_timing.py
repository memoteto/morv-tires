"""Advisory delivery-time check: the plan's real picks against each item's expected stock-out."""
from morv.core import reorder_plan as rp


class TimingMixin:
    def plan_offer_items(self, plan) -> dict[int, dict[int, int]]:
        """Offer index -> {needed item id: quantity} exactly as the plan's picks assign them."""
        need_by_line = {n.request_line_id: n.item_id for n in self.data.needs}
        links = dict(self.data.matches)
        out: dict[int, dict[int, int]] = {}
        for pick in plan.picks:
            if pick.qty <= 0:
                continue
            offer = self.data.offers[pick.offer_index]
            item = need_by_line.get(links.get(offer.line_ids[pick.line_index]))
            if item is not None:
                items = out.setdefault(pick.offer_index, {})
                items[item] = items.get(item, 0) + pick.qty
        return out

    def plan_timing(self, plan) -> tuple[list[tuple[int, rp.Timing]], rp.Timing | None]:
        """Timing of every offer the plan buys from, judged on the items and quantities it takes there."""
        rows = [(index, rp.offer_timing(self.data.offers[index].terms.lead_days,
                                        [self.stockout_days.get(item) for item in items]))
                for index, items in sorted(self.plan_offer_items(plan).items())]
        verdict = rp.worst(t for _, t in rows)
        if verdict is not None and verdict.kind == rp.IN_TIME and any(t.kind == rp.NO_DEADLINE for _, t in rows):
            verdict = rp.Timing(rp.UNCONFIRMED, verdict.lead_days, verdict.days_left, verdict.gap)
        return rows, verdict

    def timing_lines(self, plan, label: str) -> list[tuple[str, rp.Timing]]:
        """One sentence per offer of the plan; a single-supplier plan and a split plan are read the same way."""
        rows, _worst = self.plan_timing(plan)
        lines = []
        for index, timing in rows:
            text = rp.timing_text(timing)
            if text:
                lines.append((f"{label}{self.data.offers[index].name}: {text}", timing))
        return lines

    def compute_timing(self) -> tuple[list[str], list[str]]:
        """(information, warnings): the chosen plan, then the cheapest single offer confirmed before stock-out.

        An unknown stock-out date or delivery time never becomes a confirmed verdict.
        """
        if not any(v is not None for v in self.stockout_days.values()) or not self.data or not self.data.needs:
            return [], []
        info, warnings = [], []
        complete = [r for r in self.ranking.values() if r.plan and r.plan.complete]
        subject = self.plan if self.plan and self.plan.complete else None
        label = "الخطة المختارة — "
        if subject is None and complete:
            subject = min(complete, key=lambda r: (bool(r.plan.warnings), r.plan.economic, r.plan.payable)).plan
            label = "الأقل تكلفة — "
        if subject is None:
            return [], []
        subject_rows, verdict = self.plan_timing(subject)
        for text, timing in self.timing_lines(subject, label):
            (info if timing.kind == rp.IN_TIME else warnings).append(text)
        if any(t.kind != rp.NO_DEADLINE for _i, t in subject_rows):      # a dated offer next to one without data
            for index, timing in subject_rows:
                if timing.kind == rp.NO_DEADLINE:
                    warnings.append(f"{label}{self.data.offers[index].name}: لا توجد بيانات نفاد موثوقة لأصنافه؛ "
                                    "لا حكم مؤكد على وصوله")
        if verdict is not None and verdict.kind in (rp.LATE, rp.LEAD_MISSING, rp.UNCONFIRMED):
            confirmed = [r for r in complete
                         if (w := self.plan_timing(r.plan)[1]) is not None and w.kind == rp.IN_TIME]
            if confirmed:
                best = min(confirmed, key=lambda r: (bool(r.plan.warnings), r.plan.economic, r.plan.payable))
                info.append(f"الأقل تكلفة بين العروض المفردة الكاملة التي تصل قبل النفاد: "
                            f"{self.data.offers[best.offer_index].name}")
            else:
                warnings.append("لا يوجد عرض مفرد كامل مؤكد وصوله قبل النفاد المتوقع")
        return info, warnings

    def show_timing(self):
        """Fill the timing lines under the result card; information and warnings are kept apart."""
        info, warnings = self.compute_timing()
        self.timing_info, self.timing_warnings = info, warnings
        self.timing_notes = [*info, *warnings]
        self.timing_alert = bool(warnings)
        self.timing_label.setText("\n".join(info))
        self.timing_label.setVisible(bool(info))
        self.timing_warning.setText("\n".join(warnings))
        self.timing_warning.setVisible(bool(warnings))
        if warnings:
            self.feedback = "\n".join(part for part in (getattr(self, "feedback", ""), "تحذير توقيت التوريد:",
                                                        *warnings) if part)

    def clear_timing(self):
        """Forget the previous comparison's timing lines the moment a refresh starts or fails."""
        self.timing_info, self.timing_warnings, self.timing_notes, self.timing_alert = [], [], [], False
        if hasattr(self, "timing_label"):
            for label in (self.timing_label, self.timing_warning):
                label.clear()
                label.hide()
