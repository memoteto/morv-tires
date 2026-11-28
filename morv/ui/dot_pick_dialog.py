"""Choose which DOT batches a sale line hands over, without touching how FIFO costs it."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QSpinBox, QWidget

from morv.core.text import ltr
from morv.infra import inventory
from morv.ui.modal import Modal
from morv.ui.widgets import field_label, ltr_edit, muted

PERMISSION = "stock.pick_lot"


def batch_label(lots: list, picks: dict | None) -> str:
    """The one line the sale row shows: the chosen batches, or the automatic suggestion."""
    by_id = {lot[0]: lot for lot in lots}
    if picks:
        parts = [f"{ltr(by_id[lot][2] or '—')}×{ltr(str(q))}" for lot, q in picks.items() if lot in by_id]
        return "دفعة: " + " + ".join(parts) if parts else "دفعة: —"
    return "دفعة: تلقائي (الأقدم تصنيعًا)"


class DotPickDialog(Modal):
    """Picks must total the line quantity; leaving the oldest batch needs the permission and a reason."""

    def __init__(self, session, item_id: int, qty: int, picks: dict | None = None, parent=None):
        super().__init__("اختيار دفعة DOT", parent, width=620)
        self.session, self.item_id, self.qty = session, item_id, qty
        self.result_picks: dict | None = None
        self.result_reason: str | None = None
        self.lots = inventory.available_lots(session.con, item_id)
        self.suggested = inventory.suggest_lots(session.con, item_id, qty)
        self.allowed = session.can(PERMISSION)
        self.spins: dict[int, QSpinBox] = {}

        self.body.addWidget(muted(f"المطلوب {ltr(str(qty))} وحدة. الافتراضي هو الأقدم تصنيعًا، "
                                  "ولا يتغير حساب التكلفة بأي اختيار."))
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(8)
        for col, head in enumerate(("DOT", "المرجع", "تاريخ الاستلام", "المتاح", "المختار")):
            grid.addWidget(field_label(head), 0, col)
        for row, (lot_id, ref_no, dot, received, on_hand) in enumerate(self.lots, start=1):
            grid.addWidget(QLabel(ltr(dot or "—")), row, 0)
            grid.addWidget(QLabel(ltr(ref_no or "—")), row, 1)
            grid.addWidget(QLabel(ltr(received or "—")), row, 2)
            grid.addWidget(QLabel(ltr(str(on_hand))), row, 3)
            spin = QSpinBox()
            spin.setRange(0, on_hand)
            spin.setAccessibleName(f"الكمية من الدفعة {dot or ref_no or lot_id}")
            spin.setValue((picks or self.suggested).get(lot_id, 0))
            spin.valueChanged.connect(self._refresh)
            self.spins[lot_id] = spin
            grid.addWidget(spin, row, 4)
        self.body.addLayout(grid)

        self.tally = muted("")
        self.body.addWidget(self.tally)
        self.reason_row = QWidget()
        rl = QHBoxLayout(self.reason_row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(field_label("سبب مخالفة الأقدم *"))
        self.reason = ltr_edit("مثال: طلب العميل DOT محدد")
        self.reason.setText("")
        rl.addWidget(self.reason, 1)
        self.body.addWidget(self.reason_row)
        if not self.allowed:
            self.body.addWidget(muted("لا تملك صلاحية اختيار دفعة غير الأقدم؛ العرض للاطلاع فقط."))
            for spin in self.spins.values():
                spin.setEnabled(False)
            self.reason.setEnabled(False)
        self.save_btn = self.add_footer("حفظ الاختيار", self.save, "إلغاء")
        self._refresh()

    def _picked(self) -> dict:
        return {lot_id: spin.value() for lot_id, spin in self.spins.items() if spin.value() > 0}

    def _refresh(self) -> None:
        picked = self._picked()
        total = sum(picked.values())
        self.tally.setText(f"المختار {ltr(str(total))} من {ltr(str(self.qty))}")
        differs = picked != self.suggested
        self.reason_row.setVisible(differs and self.allowed)
        self.save_btn.setEnabled(self.allowed and total == self.qty)

    def save(self) -> None:
        picked = self._picked()
        if picked == self.suggested:                 # Back on the automatic choice: store nothing
            self.result_picks, self.result_reason = None, None
            self.accept()
            return
        try:
            inventory.check_picks(self.session.con, self.item_id, self.qty, picked)
        except inventory.StockError as e:
            self.notice.show_message(str(e))
            return
        if len(self.reason.text().strip()) < 3:
            self.notice.show_message("اختيار دفعة غير الأقدم يحتاج سببًا مسجلًا")
            return
        self.result_picks, self.result_reason = picked, self.reason.text().strip()
        self.accept()


def pick_batches(session, item_id: int, qty: int, picks: dict | None, parent=None):
    """Returns (picks, reason) chosen by the user, or None when nothing was confirmed."""
    dlg = DotPickDialog(session, item_id, qty, picks, parent)
    if dlg.exec():
        return dlg.result_picks, dlg.result_reason
    return None


def opener_button(text: str):
    """Built here so the sale page gets a focusable control from a shared component, not its own button."""
    from morv.ui.widgets import icon_button
    btn = icon_button(text, "inventory")      # Standard styling: no new object name, no theme rule
    btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    return btn
