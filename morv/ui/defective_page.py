"""Defective stock tab: summary cards, filtered list and the actions each selected segment allows."""
from PySide6.QtWidgets import QGridLayout, QWidget

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import defective_view
from morv.ui.defective_dialogs import (ClassifyDialog, DefectiveHistoryDialog, RepairDialog, SellDialog,
                                       SupplierReturnDialog, ValueDialog)
from morv.ui.listpage import ListPage
from morv.ui.notifications import notify
from morv.ui.widgets import kpi_tile

CARDS = (("qty", "إجمالي الكمية المعيبة"), ("value", "القيمة الدفترية"), ("pending", "بانتظار الفحص"),
         ("cosmetic", "عيوب تجميلية"), ("safety", "عيوب سلامة"))
VIEW_PERMS = ("reports.view", "inventory.defective.classify", "inventory.defective.dispose",
              "inventory.defective.reverse")


def can_view(session) -> bool:
    return any(session.can_read(p) for p in VIEW_PERMS)


class DefectivePage(ListPage):
    stretch_column = 1   # الصنف: the free-text item name, not the fixed-width code in column 0
    title = "المخزون المعيب"
    add_label = None
    search_placeholder = "الصنف أو الكود أو DOT أو مرجع المستند (F2)"
    filters = [("all", "جميع الحالات"), ("pending", "بانتظار الفحص"), ("cosmetic", "عيب تجميلي"),
               ("safety", "عيب سلامة")]
    columns = [
        ("الكود", lambda r: ltr(r[2])),
        ("الصنف", lambda r: r[1]),
        ("DOT", lambda r: ltr(r[3]) if r[3] else "—"),
        ("الكمية", lambda r: ltr(str(r[4]))),
        ("القيمة الدفترية", lambda r: ltr(fmt(r[5])) if r[5] is not None else "—"),
        ("الحالة", lambda r: defective_view.STATUS_TEXT[r[6]]),
        ("تاريخ الدخول", lambda r: ltr(r[7])),
        ("المستند الأصلي", lambda r: ltr(r[8])),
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
        return [self.header_feature_action("inventory.defective.history", "سجل التصرفات", self.open_history,
                                           "history")]

    def fetch(self, con, query, filter_key, offset):
        rows = defective_view.rows(con, query, filter_key, offset=offset)
        if self.session.can_see_cost(con):
            return rows
        return [r[:5] + (None,) + r[6:] for r in rows]

    def on_loaded(self, rows: list) -> None:
        totals = defective_view.totals(self.session.con)
        for key, label in self._cards.items():
            if key == "value":
                label.setText(ltr(fmt(totals[key])) if self.session.can_see_cost() else "—")
            else:
                label.setText(ltr(str(totals[key])))

    def total(self) -> str:
        return ""

    def show_preview_id(self, row_id: int) -> None:
        super().show_preview_id(row_id)
        self._cards_box.hide()                  # the record needs the height more than the page totals do

    def hide_preview(self) -> None:
        super().hide_preview()
        self._cards_box.show()

    def build_preview(self, row_id: int) -> None:
        info = defective_view.origin(self.session.con, row_id)
        status = defective_view.STATUS_TEXT[info["status"]]
        self.heading(info["item"], f"{ltr(info['code'])} · {status}")
        self.summary_section("بيانات القطعة", "tire")
        details = [("DOT الأصلي", ltr(info["dot"]) if info["dot"] else "—"), ("الحالة", status),
                   ("الكمية المتبقية", ltr(str(info["qty_left"])))]
        if self.session.can_see_cost():
            details += [("القيمة الدفترية", ltr(fmt(info["carried"]))),
                        ("التكلفة التاريخية للكمية الداخلة", ltr(fmt(info["hist_in"])))]
        details += [("الكمية الداخلة", ltr(str(info["qty_in"]))), ("تاريخ الدخول", ltr(info["received"])),
                    ("المستند الأصلي", ltr(info["reference"])), ("المورد", info["supplier"] or "—")]
        self.summary_details(details)
        self.record_feature_actions(self.allowed_actions(row_id, info), compact=True, spaced_icons=True)

    def allowed_actions(self, row_id: int, info: dict) -> list:
        """Actions the status, remaining limits and permissions allow for this segment."""
        specs = []
        if self.session.can("inventory.defective.classify"):
            specs.append(("inventory.defective.classify", "إعادة تصنيف" if info["status"] != "pending" else "تصنيف",
                          lambda: self.open_classify(row_id), "check"))
        if not self.session.can("inventory.defective.dispose"):
            return specs
        if info["impairable"] > 0:
            specs.append(("inventory.defective.impair", "تخفيض القيمة", lambda: self.open_value(row_id, "impair"), "edit"))
        if info["recoverable"] > 0:
            specs.append(("inventory.defective.recover", "استرداد انخفاض", lambda: self.open_value(row_id, "recover"),
                          "edit"))
        if info["status"] == "cosmetic":
            specs.append(("inventory.defective.repair", "إصلاح وإعادة للسليم",
                          lambda: self.run_dialog(RepairDialog(self.session, row_id, self), row_id,
                                                  "تمت إعادة القطع إلى المخزون السليم"), "edit"))
        if info["status"] != "pending":
            specs.append(("inventory.defective.sell", "بيع",
                          lambda: self.run_dialog(SellDialog(self.session, row_id, self), row_id,
                                                  "تم ترحيل فاتورة البيع"), "edit"))
        if info["supplier_id"]:
            specs.append(("inventory.defective.supplier_return", "إرجاع للمورد",
                          lambda: self.run_dialog(SupplierReturnDialog(self.session, row_id, self), row_id,
                                                  "تم ترحيل مرتجع المورد"), "edit"))
        return specs

    def open_classify(self, row_id: int) -> None:
        self.run_dialog(ClassifyDialog(self.session, row_id, self), row_id, "تم تسجيل التصنيف")

    def open_value(self, row_id: int, mode: str) -> None:
        self.run_dialog(ValueDialog(self.session, row_id, mode, self), row_id, "تم تسجيل تغيير القيمة")

    def run_dialog(self, dialog, row_id: int, message: str) -> None:
        try:
            if dialog.exec() == dialog.DialogCode.Accepted:
                self.reload(keep_id=row_id)
                notify(self, message)
        finally:
            dialog.deleteLater()

    def open_history(self) -> None:
        dialog = DefectiveHistoryDialog(self.session, self)
        dialog.exec()
        if dialog.changed:
            self.reload()
