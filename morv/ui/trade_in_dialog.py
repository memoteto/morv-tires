"""Old goods dialogs: receiving them on a sale invoice, the invoice control, and selling them later."""
import uuid
from datetime import date

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLineEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget

from morv.core import old_goods as rules
from morv.core.money import MoneyError, fmt, parse_money
from morv.core.old_goods import OldGoodsError, TradeIn
from morv.core.text import ltr
from morv.infra import ledger, old_goods, settings
from morv.ui.modal import Modal
from morv.ui.widgets import DateEdit, field, ltr_edit, muted

METHOD_LABELS = {"cash": "نقدًا", "card": "بطاقة", "transfer": "تحويل", "wallet": "محفظة"}


class TradeInDialog(Modal):
    """Valuation of old goods taken as part payment; the agreed value never changes the invoice total."""

    def __init__(self, invoice_total: int, items: list[TradeIn], parent=None):
        super().__init__("استلام القديم", parent)
        self.invoice_total = invoice_total
        self.items: list[TradeIn] = []
        self._rows: list[dict] = []
        self.body.addWidget(muted(f"إجمالي الفاتورة {ltr(fmt(invoice_total))} ج.م — قيمة القديم تُسدَّد من المستحق "
                                  "ولا تُخصم من الإجمالي"))
        self.rows_box = QVBoxLayout()
        self.body.addLayout(self.rows_box)
        self.add_btn = QPushButton("إضافة سطر")
        self.add_btn.setObjectName("link")
        self.add_btn.clicked.connect(lambda: self._add_row())
        self.body.addWidget(self.add_btn)
        self.summary = muted("")
        self.body.addWidget(self.summary)
        for it in items or [None]:
            self._add_row(it)
        self.add_footer("اعتماد القديم", self.save)
        if items:
            cancel = QPushButton("إلغاء استلام القديم")
            cancel.setObjectName("link")
            cancel.clicked.connect(self.drop_all)
            self.add_footer_widget(cancel)

    def _add_row(self, item: TradeIn | None = None) -> None:
        if len(self._rows) >= rules.MAX_LINES:
            return
        box = QWidget()
        h = QHBoxLayout(box)
        h.setContentsMargins(0, 0, 0, 0)
        category = QComboBox()
        for key, label in rules.CATEGORIES.items():
            category.addItem(label, key)
        description = QLineEdit()
        description.setPlaceholderText("الوصف (مثال: بطارية 65 أمبير)")
        description.setMaxLength(120)
        qty = QSpinBox()
        qty.setRange(1, 1000)
        value = ltr_edit("0.00")
        remove = QPushButton("حذف")
        remove.setObjectName("link")
        row = {"box": box, "category": category, "description": description, "qty": qty, "value": value}
        remove.clicked.connect(lambda: self._remove_row(row))
        for w in (category, description, qty, value, remove):
            h.addWidget(w, 3 if w is description else 1)
        if item:
            category.setCurrentIndex(max(category.findData(item.category), 0))
            description.setText(item.description)
            qty.setValue(item.qty)
            value.setText(f"{item.value // 100}.{item.value % 100:02d}")
        value.textChanged.connect(self._refresh)
        self._rows.append(row)
        self.rows_box.addWidget(box)
        self.add_btn.setVisible(len(self._rows) < rules.MAX_LINES)
        self._refresh()

    def _remove_row(self, row: dict) -> None:
        if len(self._rows) == 1:
            return
        self._rows.remove(row)
        row["box"].deleteLater()
        self.add_btn.setVisible(True)
        self._refresh()

    def _read(self) -> list[TradeIn]:
        out = []
        for no, r in enumerate(self._rows, start=1):
            try:
                value = parse_money(r["value"].text())
            except MoneyError as e:
                raise OldGoodsError(f"القديم {no}: {e}") from e
            out.append(TradeIn(r["category"].currentData(), r["description"].text(), r["qty"].value(), value))
        return out

    def _refresh(self, *_args) -> None:
        try:
            value = sum(i.value for i in self._read())
        except OldGoodsError:
            self.summary.setText("")
            return
        self.summary.setText(f"قيمة القديم: {ltr(fmt(value))} · المطلوب بعد القديم: "
                             f"{ltr(fmt(self.invoice_total - value))} ج.م")

    def drop_all(self) -> None:
        """Take the old goods off the invoice; the invoice itself is untouched."""
        self.items = []
        self.accept()

    def save(self) -> None:
        try:
            items = self._read()
            rules.check_trade_ins(items, self.invoice_total)
        except OldGoodsError as e:
            self.notice.show_message(str(e))
            return
        self.items = items
        self.accept()


class TradeInControl(QWidget):
    """Small control beside the payment method: opens the dialog and shows value and amount still due."""

    changed = Signal()

    def __init__(self, total_provider, parent=None):
        super().__init__(parent)
        self._total = total_provider
        self.items: list[TradeIn] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.button = QPushButton("استلام القديم")
        self.button.setObjectName("link")
        self.button.clicked.connect(self.open_dialog)
        self.label = muted("")
        self.label.setWordWrap(True)
        self.label.setVisible(False)
        row = QHBoxLayout()
        row.addWidget(self.button)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(self.label)

    def value(self) -> int:
        return sum(i.value for i in self.items)

    def open_dialog(self) -> None:
        total = self._total()
        dialog = TradeInDialog(total, self.items, self)
        try:
            if dialog.exec() == dialog.DialogCode.Accepted:
                self.items = dialog.items
                self.refresh()
                self.changed.emit()
        finally:
            dialog.deleteLater()

    def clear(self) -> None:
        self.items = []
        self.refresh()

    def refresh(self) -> None:
        if not self.items:
            self.label.setVisible(False)
            self.button.setText("استلام القديم")
            return
        self.button.setText("تعديل القديم")
        self.label.setText(f"قديم مستلم: {ltr(fmt(self.value()))} ج.م · المطلوب سداده: "
                           f"{ltr(fmt(max(self._total() - self.value(), 0)))} ج.م")
        self.label.setVisible(True)


class OldGoodsSellDialog(Modal):
    """Sell part or all of a held old-goods line; cost and profit come from the recorded value."""

    def __init__(self, session, row: old_goods.StockRow, parent=None):
        super().__init__("بيع القديم", parent)
        self.session, self.row, self.posted = session, row, None
        self._key = uuid.uuid4().hex
        self.body.addWidget(muted(f"{row.description} · المتاح {ltr(str(row.qty))} · "
                                  f"تكلفة المتاح {ltr(fmt(row.value))} ج.م"))
        self.qty = QSpinBox()
        self.qty.setRange(1, row.qty)
        self.qty.setValue(row.qty)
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
            price = parse_money(self.price.text())
        except MoneyError as e:
            self.price_field.set_error(str(e))
            return
        try:
            self.posted = old_goods.sell(
                self.session.con, self.session.user, request_key=self._key,
                lines=[(self.row.id, self.qty.value(), price)], method=self.method.currentData(),
                sale_date=self.date.text().strip(), reference=self.reference.text(),
                prices_tax_inclusive=self.inclusive.isChecked())
        except (OldGoodsError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()
