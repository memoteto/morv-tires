"""Editable quantity and price cells for a supplier offer draft."""
from dataclasses import replace

from PySide6.QtCore import Qt

from morv.core.money import fmt, parse_money
from morv.ui.document_table import DocumentEditor
from morv.ui.table_model import TupleModel
from morv.ui.widgets import ltr_edit, whole_number


class QuoteDraftModel(TupleModel):
    def __init__(self, window, columns):
        super().__init__(columns)
        self.window = window
        self.invalid = set()

    def flags(self, index):
        flags = super().flags(index)
        if (index.isValid() and index.column() in (1, 2) and not self.window.has_pending_line()
                and self.window.session.can('purchases.rfq.quotes')):
            flags |= Qt.ItemFlag.ItemIsEditable
        return flags

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and index.column() in (1, 2) and role == Qt.ItemDataRole.EditRole:
            line = self.window.lines[index.row()]
            return (str(line.available_qty) if line.quantity_known else '') if index.column()==1 else (
                '' if line.unit_price is None else fmt(line.unit_price))
        if index.isValid() and index.column() in (1, 2) and role == Qt.ItemDataRole.ToolTipRole:
            return 'انقر مرتين لتعديل الكمية أو السعر؛ لا يُحفظ التغيير إلا بحفظ العرض'
        return super().data(index, role)

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.EditRole or not self.flags(index) & Qt.ItemFlag.ItemIsEditable:
            return False
        row, column = index.row(), index.column()
        line = self.window.lines[row]
        key = (line.lot_key, column)
        try:
            value = str(value).strip()
            if column == 1:
                edited = line if not value and not line.quantity_known else replace(
                    line, available_qty=whole_number(value), quantity_known=True)
            else:
                edited = replace(line, unit_price=parse_money(value) if value else None)
            edited.validate()
        except ValueError as error:
            self.invalid.add(key)
            self.window.notice.show_message('قيمة غير صالحة؛ صحح الخلية قبل الحفظ: '+str(error))
            return False
        self.invalid.discard(key)
        self.window.lines[row] = edited
        cells = list(self.rows[row])
        cells[1] = str(edited.available_qty) if edited.quantity_known else 'غير محددة'
        cells[2] = fmt(edited.unit_price) if edited.unit_price is not None else 'غير مقدم'
        self.rows[row] = tuple(cells)
        self.dataChanged.emit(index, index, [])
        self.window.schedule_price()
        self.window.notice.show_message('')
        return True

    def has_invalid(self):
        keys = {line.lot_key for line in self.window.lines}
        return any(key in keys for key, _ in self.invalid)


class QuoteDraftEditor(DocumentEditor):
    def createEditor(self, parent, option, index):
        self.active_editor = ltr_edit()
        self.active_editor.setParent(parent)
        return self.active_editor

    def setEditorData(self, editor, index):
        editor.setText(index.data(Qt.ItemDataRole.EditRole))
        editor.selectAll()

    def setModelData(self, editor, model, index):
        model.setData(index, editor.text(), Qt.ItemDataRole.EditRole)
