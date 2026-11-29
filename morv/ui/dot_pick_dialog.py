"""Compact menu for choosing the DOT batch one sale row hands over, without touching FIFO cost."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QAbstractItemView, QHBoxLayout, QHeaderView, QPushButton, QTableView, QWidget

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import inventory
from morv.ui import icons
from morv.ui.modal import Modal
from morv.ui.tokens import ICON_PRIMARY
from morv.ui.widgets import field_label, ltr_edit, muted

PERMISSION = "stock.pick_lot"
_LOT, _DOT, _AVAILABLE, _PRICE = range(4)


class DotPickDialog(Modal):
    """One batch per row; anything but the automatic (oldest) batch needs the permission and a reason."""

    def __init__(self, session, lots: list, avail: dict, current: int | None, auto: int | None,
                 price_of, reason: str | None = None, parent=None):
        super().__init__("اختيار دفعة DOT", parent, width=460)
        self.auto, self.avail = auto, avail
        self.result_lot: int | None = None
        self.result_reason: str | None = None
        self.allowed = session.can(PERMISSION)

        self.model = QStandardItemModel(0, 4, self)
        self.model.setHorizontalHeaderLabels(["", "DOT", "المتاح", "سعر البيع"])
        selected = current if current is not None else auto
        self._chosen_lot = selected if avail.get(selected, 0) > 0 and self.allowed else None
        for lot_id, _ref, dot, _received, _on_hand in lots:
            free = avail.get(lot_id, 0)
            cells = [QStandardItem(""), QStandardItem(ltr(dot or "—")), QStandardItem(ltr(str(free))),
                     QStandardItem(ltr(fmt(price_of(lot_id))))]
            cells[_LOT].setData(lot_id, Qt.ItemDataRole.UserRole)
            for cell in cells:
                cell.setEditable(False)
                cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if free <= 0 or not self.allowed:
                    cell.setEnabled(free > 0 and self.allowed)
                if lot_id == selected:
                    bold = QFont(cell.font())
                    bold.setBold(True)
                    cell.setFont(bold)
            if lot_id == selected:
                cells[_LOT].setIcon(icons.icon("check", ICON_PRIMARY, 16))
            self.model.appendRow(cells)

        self.view = QTableView()
        self.view.setModel(self.model)
        self.view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.view.verticalHeader().hide()
        header = self.view.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(_LOT, QHeaderView.ResizeMode.Fixed)
        self.view.setColumnWidth(_LOT, 32)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.setMinimumHeight(min(60 + 32 * max(len(lots), 1), 260))
        for row in range(self.model.rowCount()):
            if self.model.item(row, _LOT).data(Qt.ItemDataRole.UserRole) == selected:
                self.view.selectRow(row)
        self.view.selectionModel().selectionChanged.connect(self._on_selected)
        self.view.activated.connect(lambda _index: self.save())
        self.body.addWidget(self.view)

        self.reason_row = QWidget()
        rl = QHBoxLayout(self.reason_row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(field_label("سبب مخالفة الأقدم *"))
        self.reason = ltr_edit("مثال: طلب العميل DOT محدد")
        self.reason.setText(reason or "")
        rl.addWidget(self.reason, 1)
        self.body.addWidget(self.reason_row)
        if not self.allowed:
            self.body.addWidget(muted("لا تملك صلاحية اختيار دفعة غير الأقدم؛ العرض للاطلاع فقط."))
        self.save_btn: QPushButton = self.add_footer("اعتماد الدفعة", self.save, "إلغاء")
        self._refresh()

    def _on_selected(self) -> None:
        rows = self.view.selectionModel().selectedRows()
        if rows:
            self._chosen_lot = self.model.item(rows[0].row(), _LOT).data(Qt.ItemDataRole.UserRole)
        self._refresh()

    def _chosen(self) -> int | None:
        return self._chosen_lot

    def _refresh(self) -> None:
        chosen = self._chosen()
        self.reason_row.setVisible(self.allowed and chosen is not None and chosen != self.auto)
        self.save_btn.setEnabled(self.allowed and chosen is not None)

    def save(self) -> None:
        chosen = self._chosen()
        if not self.allowed or chosen is None:       # Ctrl+S bypasses the disabled button, so check here
            return
        if chosen == self.auto:                      # Back on the automatic batch: store nothing
            self.result_lot, self.result_reason = None, None
            self.accept()
            return
        if len(self.reason.text().strip()) < 3:
            self.notice.show_message("اختيار دفعة غير الأقدم يحتاج سببًا مسجلًا")
            return
        self.result_lot, self.result_reason = chosen, self.reason.text().strip()
        self.accept()


def pick_lot(session, item_id: int, avail: dict, current: int | None, auto: int | None, price_of,
             reason: str | None, parent=None):
    """Returns (lot_id or None for automatic, reason), or None when nothing was confirmed."""
    lots = [lot for lot in inventory.available_lots(session.con, item_id) if lot[0] in avail]
    dlg = DotPickDialog(session, lots, avail, current, auto, price_of, reason, parent)
    if dlg.exec():
        return dlg.result_lot, dlg.result_reason
    return None


def opener_button(text: str):
    """Built here so the sale page gets a focusable control from a shared component, not its own button."""
    btn = QPushButton(text)                          # Standard styling: no new object name, no theme rule
    btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    return btn
