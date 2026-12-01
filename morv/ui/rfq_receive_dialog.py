"""Receive an approved RFQ basket as a purchase invoice, one supplier and one delivery at a time."""
from datetime import date
import uuid

from PySide6.QtCore import QAbstractTableModel, Qt
from PySide6.QtWidgets import QComboBox, QLineEdit, QSpinBox

from morv.core.text import ltr
from morv.infra import rfq_purchase
from morv.ui.document_table import DocumentEditor, DocumentTableDialog
from morv.ui.widgets import DateEdit, ltr_edit


class ReceiveModel(QAbstractTableModel):
    ITEM, DOT, REMAINING, QTY = range(4)
    HEADERS = ("الصنف", "DOT", "المتبقي", "المستلم الآن")

    def __init__(self, lines, parent=None):
        super().__init__(parent)
        self.load(lines)

    def load(self, lines):
        self.beginResetModel()
        self.lines = tuple(lines)
        self.quantities = [x["remaining"] for x in self.lines]
        self.dots = [x["dot"] or "" for x in self.lines]
        self.endResetModel()

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.lines)

    def columnCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.HEADERS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row, col = index.row(), index.column()
        if role == Qt.ItemDataRole.EditRole:
            return self.quantities[row] if col == self.QTY else self.dots[row]
        if role == Qt.ItemDataRole.TextAlignmentRole and col != self.ITEM:
            return int(Qt.AlignmentFlag.AlignCenter)
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        line = self.lines[row]
        return (line["item"], ltr(self.dots[row]) if self.dots[row] else "—", ltr(str(line["remaining"])),
                ltr(str(self.quantities[row])))[col]

    def flags(self, index):
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if index.isValid() and self.lines[index.row()]["remaining"] > 0:
            if index.column() == self.QTY or (index.column() == self.DOT and not self.lines[index.row()]["dot"]):
                flags |= Qt.ItemFlag.ItemIsEditable
        return flags

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.EditRole or not self.flags(index) & Qt.ItemFlag.ItemIsEditable:
            return False
        row = index.row()
        if index.column() == self.QTY:
            if type(value) is not int or not 0 <= value <= self.lines[row]["remaining"]:
                return False
            self.quantities[row] = value
        else:
            self.dots[row] = str(value).strip()
        self.dataChanged.emit(index, index, [])
        return True

    def receipts(self):
        return [(x["id"], q) for x, q in zip(self.lines, self.quantities, strict=True) if q]

    def typed_dots(self):
        return {x["id"]: d for x, d in zip(self.lines, self.dots, strict=True) if d and not x["dot"]}


class ReceiveEditor(DocumentEditor):
    def createEditor(self, parent, option, index):
        if index.column() == ReceiveModel.QTY:
            editor = self.quantity_editor(parent, index.model().lines[index.row()]["remaining"])
        else:
            editor = ltr_edit("WWYY")
            editor.setParent(parent)
        self.active_editor = editor
        return editor

    def setEditorData(self, editor, index):
        value = index.data(Qt.ItemDataRole.EditRole)
        if isinstance(editor, QSpinBox):
            editor.setValue(value)
        else:
            editor.setText(value)

    def setModelData(self, editor, model, index):
        if isinstance(editor, QSpinBox):
            editor.interpretText()
            model.setData(index, editor.value())
        else:
            model.setData(index, editor.text())


class ReceiveDialog(DocumentTableDialog):
    def __init__(self, session, award_id, parent=None):
        super().__init__("استلام بضاعة معتمدة وتحويلها لفاتورة شراء", parent)
        self.session, self.award_id, self.saved = session, award_id, None
        self._key = uuid.uuid4().hex
        self.baskets = rfq_purchase.receivable(session.con, session.user, award_id)
        self.supplier = QComboBox()
        for basket in self.baskets:
            self.supplier.addItem(basket["supplier"], basket["quote_id"])
        self.invoice_no = QLineEdit()
        self.invoice_date, self.received_date = DateEdit(), DateEdit()
        for edit in (self.invoice_date, self.received_date):
            edit.setText(date.today().isoformat())
        self.body.addWidget(self.fields([("المورد", self.supplier), ("رقم فاتورة المورد *", self.invoice_no),
                                         ("تاريخ الفاتورة *", self.invoice_date),
                                         ("تاريخ الاستلام *", self.received_date)]))
        self.terms = QLineEdit()
        self.terms.setReadOnly(True)
        self.body.addWidget(self.fields([("أجل السداد من تاريخ الاستلام", self.terms)]))
        self.model = ReceiveModel(self.baskets[0]["lines"] if self.baskets else [], self)
        self.view = self.add_document_table(self.model, ReceiveEditor, stretch_column=ReceiveModel.ITEM)
        self.post_button = self.add_footer("استلام وترحيل الفاتورة", self.save)
        self.post_button.setEnabled(bool(self.baskets) and session.can("purchases.post"))
        self.supplier.currentIndexChanged.connect(self._basket_changed)
        self._basket_changed()
        if not self.baskets:
            self.notice.show_message("لا توجد كميات متبقية للاستلام في هذا الاعتماد.")
        elif not session.can("purchases.post"):
            self.notice.show_message("ترحيل فواتير الشراء يحتاج صلاحية الشراء.")

    def _basket_changed(self, *_):
        if not self.baskets:
            return
        basket = self.baskets[max(self.supplier.currentIndex(), 0)]
        self.terms.setText(f"{basket['payment_days']} يومًا" if basket["payment_days"] else "فوري")
        self.model.load(basket["lines"])

    def save(self):
        self.editor.finish()
        basket = self.baskets[max(self.supplier.currentIndex(), 0)]
        try:
            self.saved = rfq_purchase.convert(
                self.session.con, self.session.user, award_id=self.award_id, quote_id=basket["quote_id"],
                request_key=self._key, supplier_invoice_no=self.invoice_no.text(),
                invoice_date=self.invoice_date.text().strip(), received_date=self.received_date.text().strip(),
                receipts=self.model.receipts(), dots=self.model.typed_dots())
        except ValueError as error:
            self.notice.show_message(str(error))
            return
        self.accept()
