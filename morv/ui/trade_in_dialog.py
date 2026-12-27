"""Old goods: the invoice-table row that receives them, and the dialogs that sell or reverse them."""
import uuid
from datetime import date

from PySide6.QtCore import QEvent, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QWidget)

from morv.core import old_goods as rules
from morv.core.money import MoneyError, fmt, parse_money
from morv.core.old_goods import OldGoodsError, TradeIn
from morv.core.text import ltr
from morv.infra import ledger, old_goods, settings
from morv.ui import icons
from morv.ui.modal import Modal
from morv.ui.qty_stepper import QtyStepper
from morv.ui.document_table import HistoryDialog, HistoryRecord
from morv.ui.widgets import DateEdit, ICON_MUTED, field, int_edit, ltr_edit, muted, whole_number

METHOD_LABELS = {"cash": "نقدًا", "card": "بطاقة", "transfer": "تحويل", "wallet": "محفظة"}
MAX_PIECES = 1000


def read_count(edit, label: str, maximum: int = MAX_PIECES) -> int:
    """A typed piece count; text that is not a whole number in range is refused whole, never reshaped."""
    try:
        count = whole_number(edit.text())
    except ValueError as e:
        raise OldGoodsError(f"{label}: {e}") from e
    if not 1 <= count <= maximum:
        raise OldGoodsError(f"{label}: العدد من 1 إلى {maximum}")
    return count


class _DescriptionSlot(QWidget):
    """Discount-column cell of an old-goods row: measures like an editor, may hold the description."""

    def __init__(self):
        super().__init__()
        self.setLayout(QHBoxLayout())
        self.layout().setContentsMargins(0, 0, 0, 0)

    @staticmethod
    def placeholderText() -> str:
        return ""

    @staticmethod
    def text() -> str:
        return ""


class _TitleAndDescription(QWidget):
    """Title and description share the row's line: beside the title when the name cell allows it,
    else in the row's own Discount cell; only a row with neither room stacks them."""

    MIN_DESCRIPTION = 150

    def __init__(self, title: QLabel, description: QWidget, slot: _DescriptionSlot):
        super().__init__()
        self._title, self._description, self._slot = title, description, slot
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(8)
        self._grid.setVerticalSpacing(2)
        self._grid.setColumnStretch(1, 1)
        self._mode = None
        slot.installEventFilter(self)
        self._arrange("inline")

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        return QSize(self._title.minimumSizeHint().width(), hint.height())

    def _arrange(self, mode: str) -> None:
        if mode == self._mode:
            return
        self._mode = mode
        self._slot.layout().removeWidget(self._description)
        self._grid.removeWidget(self._title)
        self._grid.removeWidget(self._description)
        self._grid.addWidget(self._title, 0, 0)
        if mode == "slot":
            self._slot.layout().addWidget(self._description)
        elif mode == "stacked":
            self._grid.addWidget(self._description, 1, 0, 1, 2)
        else:
            self._grid.addWidget(self._description, 0, 1)
        self._description.show()               # a re-parented widget starts hidden; it is never meant to stay so

    def _fit(self) -> None:
        room = self._title.sizeHint().width() + self._grid.horizontalSpacing() + self.MIN_DESCRIPTION
        if self.width() >= room:
            self._arrange("inline")
        elif not self._slot.isHidden():
            self._arrange("slot")
        else:
            self._arrange("stacked")

    def eventFilter(self, watched, event):
        if watched is self._slot and event.type() in (QEvent.Type.Show, QEvent.Type.Hide):
            self._fit()
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


class OldGoodsRow(QFrame):
    """Old goods received as an invoice-table row: kind, description, count, unit value; many may coexist."""

    changed = Signal()
    removed = Signal(object)
    # category -> (row title, default description, count tooltip)
    TEXTS = {
        "battery": ("استلام بطارية قديمة", "بطارية قديمة", "عدد البطاريات القديمة المستلمة"),
        "tire": ("استلام إطار قديم", "إطار قديم", "عدد الإطارات القديمة المستلمة"),
    }

    def __init__(self, line_table, category="battery", parent=None):
        super().__init__(parent)
        self.setObjectName("oldBatteryRow")
        h = line_table.sale_row_layout(self)
        top = Qt.AlignmentFlag.AlignTop
        self.number = muted("")
        h.addWidget(self.number, 0, top)
        self.kind = QComboBox()                          # The kind is chosen here, in the row itself
        self.kind.setObjectName("oldGoodsKind")
        self.kind.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        for key, texts in self.TEXTS.items():
            self.kind.addItem(texts[0], key)
        self.kind.setCurrentIndex(max(self.kind.findData(category), 0))
        self.description = QLineEdit()
        self.description.setPlaceholderText("وصف (اختياري)")
        self.description.setMaxLength(120)
        discount_cell = _DescriptionSlot()               # Discount column: a valuation is not a discount
        h.addWidget(_TitleAndDescription(self.kind, self.description, discount_cell), 1, top)
        dot_cell = QLabel("")                            # DOT column: old goods carry no DOT
        h.addWidget(dot_cell, 0, top)
        self.qty = int_edit("1")
        self.qty.setText("1")
        self.qty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stepper = QtyStepper(self.qty, self._step)
        h.addWidget(self.stepper, 1, top)
        self.unit_value = ltr_edit("0.00")
        self.unit_value.setToolTip("قيمة القطعة الواحدة")
        h.addWidget(self.unit_value, 1, top)
        h.addWidget(discount_cell, 1, top)
        self.tax_label = QLabel("—", self)
        self.tax_label.hide()
        self.total_label = QLabel("—")
        self.total_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute
                                      | Qt.AlignmentFlag.AlignVCenter)
        h.addWidget(self.total_label, 1, top)
        self.clear_btn = QPushButton()
        self.clear_btn.setFlat(True)
        self.clear_btn.setIcon(icons.icon("trash", ICON_MUTED, 16))
        self.clear_btn.setFixedSize(30, 30)
        self.clear_btn.setToolTip("حذف سطر القديم")
        h.addWidget(self.clear_btn, 0, top)
        line_table.register_sale_row(self, self.tax_label)
        self._invoice_blank_cells = (dot_cell, discount_cell)
        self.clear_btn.clicked.connect(lambda: self.removed.emit(self))
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self.qty.textChanged.connect(self._edited)
        self.unit_value.textChanged.connect(self._edited)
        self.description.textChanged.connect(self._edited)
        self.description.textChanged.connect(lambda text: self.description.setToolTip(text))
        self._kind_changed()

    @property
    def category(self) -> str:
        return self.kind.currentData()

    @property
    def TITLE(self) -> str:
        return self.TEXTS[self.category][0]

    @property
    def DEFAULT_DESCRIPTION(self) -> str:
        return self.TEXTS[self.category][1]

    def _kind_changed(self, *_args) -> None:
        self.qty.setToolTip(self.TEXTS[self.category][2])
        self._edited()

    def _step(self, delta: int) -> None:
        """Minus and plus move a valid count within its limits; text that is not a count is left as typed."""
        try:
            count = whole_number(self.qty.text())
        except ValueError:
            return
        self.qty.setText(str(min(max(count + delta, 1), MAX_PIECES)))

    def is_empty(self) -> bool:
        return not (self.unit_value.text().strip() or self.description.text().strip()) and self.qty.text().strip() == "1"

    def read(self) -> TradeIn | None:
        """The received line, None when the row is empty; a half-filled row raises a fit-to-show error."""
        if self.is_empty():
            return None
        count = read_count(self.qty, self.TITLE)
        try:
            unit = parse_money(self.unit_value.text())
        except MoneyError as e:
            raise OldGoodsError(f"{self.TITLE}: قيمة القطعة: {e}") from e
        if unit <= 0:
            raise OldGoodsError(f"{self.TITLE}: قيمة القطعة يجب أن تكون أكبر من صفر")
        return TradeIn(self.category, self.description.text().strip() or self.DEFAULT_DESCRIPTION,
                       count, unit * count)

    def item(self) -> TradeIn | None:
        try:
            return self.read()
        except OldGoodsError:
            return None

    def items(self) -> list[TradeIn]:
        item = self.item()
        return [item] if item else []

    def _edited(self, *_args) -> None:
        item = self.item()
        self.total_label.setText(ltr(fmt(item.value)) if item else "—")
        self.changed.emit()

    def clear(self) -> None:
        with QSignalBlocker(self.description), QSignalBlocker(self.unit_value), QSignalBlocker(self.qty):
            self.description.clear()
            self.unit_value.clear()
            self.qty.setText("1")
        self._edited()


class ForgottenOldBatteryDialog(Modal):
    """Asked when a battery is sold with no old battery recorded; closing or cancelling keeps CANCEL."""

    REGISTER, NONE, CANCEL = "register", "none", "cancel"

    def __init__(self, parent=None):
        super().__init__("بطارية قديمة", parent, size="small")
        self.choice = self.CANCEL
        label = QLabel("هل توجد بطارية قديمة نسيت تسجيلها؟")
        label.setWordWrap(True)
        self.body.addWidget(label)
        register = self.add_footer("نعم، تسجيل القديم", lambda: self._pick(self.REGISTER), "إلغاء")
        none = QPushButton("لا يوجد قديم")
        none.clicked.connect(lambda: self._pick(self.NONE))
        self.add_footer_widget(none)
        register.setDefault(True)

    def _pick(self, choice: str) -> None:
        self.choice = choice
        self.accept()


def ask_forgotten_old_battery(parent) -> str:
    dialog = ForgottenOldBatteryDialog(parent)
    try:
        dialog.exec()
        return dialog.choice
    finally:
        dialog.deleteLater()


class OldGoodsSellDialog(Modal):
    """Sell part or all of a held old-goods line; cost and profit come from the recorded value."""

    def __init__(self, session, row: old_goods.StockRow, parent=None):
        super().__init__("بيع القديم", parent)
        self.session, self.row, self.posted = session, row, None
        self._key = uuid.uuid4().hex
        self.body.addWidget(muted(f"{row.description} · المتاح {ltr(str(row.qty))} · "
                                  f"تكلفة المتاح {ltr(fmt(row.value))} ج.م"))
        self.qty = int_edit()
        self.qty.setText(str(row.qty))
        self.price = ltr_edit("0.00")
        self.method = QComboBox()
        for key in rules.SALE_METHODS:
            self.method.addItem(METHOD_LABELS[key], key)
        self.reference = QLineEdit()
        self.reference.setPlaceholderText("رقم المرجع لغير النقدي")
        self.date = DateEdit()
        self.date.setText(max(date.today().isoformat(), row.sale_date))
        self.inclusive = QCheckBox("السعر شامل الضريبة")
        self.inclusive.setChecked(True)
        self.inclusive.setVisible(settings.get(session.con, "tax.enabled", "0") == "1")
        self.price_field = field("سعر بيع الكمية المحددة *", self.price)
        for w in (field("الكمية المباعة *", self.qty), self.price_field, field("طريقة القبض *", self.method),
                  field("المرجع", self.reference), field("التاريخ *", self.date)):
            self.body.addWidget(w)
        self.body.addWidget(self.inclusive)
        self.add_footer("اعتماد بيع القديم", self.save)

    def save(self) -> None:
        try:
            count = read_count(self.qty, "الكمية المباعة", self.row.qty)
        except OldGoodsError as e:
            self.notice.show_message(str(e))
            return
        try:
            price = parse_money(self.price.text())
        except MoneyError as e:
            self.price_field.set_error(str(e))
            return
        try:
            self.posted = old_goods.sell(
                self.session.con, self.session.user, request_key=self._key,
                lines=[(self.row.id, count, price)], method=self.method.currentData(),
                sale_date=self.date.text().strip(), reference=self.reference.text(),
                prices_tax_inclusive=self.inclusive.isChecked())
        except (OldGoodsError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()


class ReverseOldGoodsSaleDialog(Modal):
    def __init__(self, session, sale_id: int, parent=None):
        super().__init__("عكس بيع قديم", parent, size="small")
        self.session, self.sale_id, self.saved = session, sale_id, None
        self._key = uuid.uuid4().hex
        self.body.addWidget(muted("يُسجَّل مستند عكس بتاريخ اليوم ويعود القديم إلى مخزونه، ويبقى مستند البيع كما هو."))
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("اكتب السبب")
        self.body.addWidget(field("سبب العكس *", self.reason))
        self.add_footer("عكس البيع", self.save, danger=True)
        self.reason.setFocus()

    def save(self) -> None:
        try:
            self.saved = old_goods.reverse_sale(self.session.con, self.session.user, request_key=self._key,
                                                sale_id=self.sale_id, reason=self.reason.text())
        except (OldGoodsError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()


class OldGoodsHistoryDialog(HistoryDialog):
    """Resales of old goods newest first; an unreversed one can be reversed."""

    def __init__(self, session, parent=None):
        super().__init__("سجل بيع القديم", parent,
                         headings=("الرقم", "التاريخ", "النوع", "الإجمالي", "المرجع", "الحالة"),
                         money_columns=(3,), reverse_text="عكس البيع المحدد")
        self.session, self.changed = session, False
        self._fill()

    def _fill(self) -> None:
        self.reload_records(self._records, self.session.con, empty_text="لا توجد مبيعات للقديم.")

    def _records(self, con):
        allowed = old_goods.can_use(con, self.session.user)
        records = []
        for kind, key, number, day, total, reference, reversed_, detail in old_goods.history(con):
            reversible = kind == "sale" and not reversed_ and allowed
            label = "بيع قديم" if kind == "sale" else "عكس بيع قديم"
            state = ("معكوس" if reversed_ else "مستند عكس" if kind == "reversal" else "غير معكوس")
            records.append(HistoryRecord(key, (number, day, label, total, reference, state), reversible, detail))
        return records

    def reverse_selected(self) -> None:
        self.reverse_with(lambda key: ReverseOldGoodsSaleDialog(self.session, key, self), "تم عكس بيع القديم")
