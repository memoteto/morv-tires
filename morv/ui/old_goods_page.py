"""Old goods stock tab inside the inventory page: held lines, totals and selling them later."""
from PySide6.QtWidgets import QGridLayout, QWidget

from morv.core import old_goods as rules
from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import old_goods
from morv.ui.listpage import ListPage
from morv.ui.notifications import notify
from morv.ui.trade_in_dialog import OldGoodsHistoryDialog, OldGoodsSellDialog
from morv.ui.widgets import kpi_tile

CARDS = (("qty", "إجمالي القطع القديمة"), ("value", "القيمة الدفترية"), ("battery", "بطاريات قديمة"),
         ("tire", "إطارات قديمة"))


def can_view(session) -> bool:
    return session.can_read(old_goods.PERMISSION) or session.can_read("reports.view")


class OldGoodsPage(ListPage):
    title = "المخزون القديم"
    add_label = None
    search_placeholder = "الوصف أو رقم فاتورة الاستلام (F2)"
    filters = [("all", "جميع الأنواع")] + [(k, v) for k, v in rules.CATEGORIES.items()]
    columns = [
        ("الوصف", lambda r: r[1]),
        ("النوع", lambda r: rules.CATEGORIES[r[2]]),
        ("الكمية المتاحة", lambda r: ltr(str(r[3]))),
        ("القيمة الدفترية", lambda r: ltr(fmt(r[4]))),
        ("فاتورة الاستلام", lambda r: ltr(r[5])),
        ("تاريخ الاستلام", lambda r: ltr(r[6])),
    ]

    def __init__(self, session):
        self._cards: dict[str, object] = {}
        self._cards_box: QWidget | None = None
        super().__init__(session)

    def can_edit(self) -> bool:
        return False

    def extra_header(self) -> QWidget:
        box = self._cards_box = QWidget()
        grid = QGridLayout(box)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)
        for i, (key, title) in enumerate(CARDS):
            tile, value, _sub = kpi_tile(title, initial="—", sub=False)
            self._cards[key] = value
            grid.addWidget(tile, 0, i)
        return box

    def extra_actions(self) -> list:
        if not self.session.can(old_goods.PERMISSION):
            return []
        return [self.header_feature_action("inventory.old_goods.history", "سجل بيع القديم", self.open_history,
                                           "history")]

    def open_history(self) -> None:
        dialog = OldGoodsHistoryDialog(self.session, self)
        dialog.exec()
        if dialog.changed:
            self.reload()

    def fetch(self, con, query, filter_key, offset):
        return old_goods.rows(con, query, filter_key, offset=offset)

    def on_loaded(self, rows: list) -> None:
        totals = old_goods.totals(self.session.con)
        for key, label in self._cards.items():
            label.setText(ltr(fmt(totals[key])) if key == "value" else ltr(str(totals[key])))

    def total(self) -> str:
        return ""

    def show_preview_id(self, row_id: int) -> None:
        super().show_preview_id(row_id)
        self._cards_box.hide()

    def hide_preview(self) -> None:
        super().hide_preview()
        self._cards_box.show()

    def _row(self, row_id: int):
        return next((r for r in old_goods.stock(self.session.con) if r.id == row_id), None)

    def build_preview(self, row_id: int) -> None:
        row = self._row(row_id)
        if row is None:
            self.heading("القديم غير متاح")
            return
        self.heading(row.description, rules.CATEGORIES[row.category])
        self.summary_section("بيانات القديم", "inventory")
        self.summary_details([
            ("الكمية المتاحة", ltr(str(row.qty))), ("القيمة الدفترية", ltr(fmt(row.value))),
            ("فاتورة الاستلام", ltr(row.sale_number)), ("تاريخ الاستلام", ltr(row.sale_date))])
        if self.session.can(old_goods.PERMISSION):
            self.record_feature_actions([("inventory.old_goods.sell", "بيع القديم",
                                          lambda: self.open_sell(row_id), "edit")], compact=True, spaced_icons=True)

    def open_sell(self, row_id: int) -> None:
        row = self._row(row_id)
        if row is None:
            return
        dialog = OldGoodsSellDialog(self.session, row, self)
        try:
            if dialog.exec() == dialog.DialogCode.Accepted:
                self.reload(keep_id=row_id)
                notify(self, f"تم ترحيل بيع القديم {dialog.posted.number}")
        finally:
            dialog.deleteLater()
