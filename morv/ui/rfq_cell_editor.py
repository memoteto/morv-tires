"""Transient RFQ cell editors with sequential keyboard entry and preserved invalid input."""
from PySide6.QtCore import QEvent, QModelIndex, QPersistentModelIndex, Qt, QTimer
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QApplication, QLineEdit, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from morv.ui import theme

STOCK_ROLE = int(Qt.ItemDataRole.UserRole)+1


class RfqCellEditor(QStyledItemDelegate):
    def __init__(self, view, controller):
        super().__init__(view)
        self.controller = controller
        self.part = 0
        self.active_editor = None

    def editorEvent(self, event, model, option, index):
        if event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            self.part = min(2, max(0, (event.position().toPoint().y()-option.rect.y())//27))
        return super().editorEvent(event, model, option, index)

    def createEditor(self, parent, option, index):
        if not self.controller.prepare_cell():
            return None
        source = self.controller.source(index)
        if source.column() >= 3 and len(self.controller.lines(source)) > 1:
            self.controller.show_line(source)
            return None
        editor = QLineEdit(parent)
        editor.setMaxLength(40)
        editor.rfq_part = self.part if source.column() >= 3 else 0
        editor.rfq_index = index
        editor.setProperty('rfqCellEditor', True)
        self.active_editor = editor
        for view in (self.controller.w.table.view, self.controller.w.table.fixed):
            view.setRowHeight(index.row(), 120)
        return editor

    def setEditorData(self, editor, index):
        editor.setText(self.controller.cell_text(self.controller.source(index), editor.rfq_part))
        editor.selectAll()

    def setModelData(self, editor, model, index):
        model.setData(index, (editor.rfq_part, editor.text()), Qt.ItemDataRole.EditRole)

    def updateEditorGeometry(self, editor, option, index):
        rect = self.parent().visualRect(index)
        rect.setY(rect.y()+editor.rfq_part*40+2)
        rect.setHeight(38)
        editor.setGeometry(rect.adjusted(3, 0, -3, 0))

    def eventFilter(self, editor, event):
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            source = self.controller.source(editor.rfq_index)
            step = -1 if event.key() == Qt.Key.Key_Backtab else 1
            part = editor.rfq_part+step
            if source.column() >= 3 and 0 <= part <= 2:
                index = editor.rfq_index
                self.commitData.emit(editor)
                self.closeEditor.emit(editor, QStyledItemDelegate.EndEditHint.NoHint)
                self.part = part
                self._queue_edit(index)
                return True
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            index = editor.rfq_index
            self.commitData.emit(editor)
            self.closeEditor.emit(editor, QStyledItemDelegate.EndEditHint.NoHint)
            view = self.parent()
            row = index.row()+1
            if row < index.model().rowCount():
                next_index = index.model().index(row, index.column())
                self.part = 0
                view.setCurrentIndex(next_index)
                self._queue_edit(next_index)
            return True
        return super().eventFilter(editor, event)

    def _queue_edit(self, index):
        view = self.parent()
        pending = QPersistentModelIndex(index)
        QTimer.singleShot(0, view, lambda: view.edit(QModelIndex(pending)) if pending.isValid() else None)

    def finish(self):
        editor = self.active_editor
        if editor is not None:
            self.commitData.emit(editor)
            if self.active_editor is editor:
                self.closeEditor.emit(editor, QStyledItemDelegate.EndEditHint.NoHint)

    def destroyEditor(self, editor, index):
        from shiboken6 import isValid
        for view in (self.controller.w.table.view, self.controller.w.table.fixed):
            if isValid(view):
                view.setRowHeight(index.row(), view.verticalHeader().defaultSectionSize())
        if self.active_editor is editor:
            self.active_editor = None
        super().destroyEditor(editor, index)


class RfqReferenceDelegate(QStyledItemDelegate):
    @staticmethod
    def stock_font(font):
        font = QFont(font)
        if font.pixelSize() > 0:
            font.setPixelSize(max(8,font.pixelSize()-2))
        else:
            font.setPointSize(max(8,font.pointSize()-1))
        return font

    @staticmethod
    def stock_color(index):
        return QColor(theme.current_colors()['warn' if index.data(STOCK_ROLE)==0 else 'muted'])

    def paint(self, painter, option, index):
        box = QStyleOptionViewItem(option)
        self.initStyleOption(box,index)
        parts = box.text.splitlines()
        box.text = ''
        style = box.widget.style() if box.widget else QApplication.style()
        painter.save()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem,box,painter,box.widget)
        from PySide6.QtGui import QFontMetrics
        from PySide6.QtCore import QRect
        small = self.stock_font(box.font)
        top_h, lower_h = QFontMetrics(box.font).height(), QFontMetrics(small).height()
        y = box.rect.center().y()-(top_h+lower_h+2)//2
        rect = QRect(box.rect.x()+4,y,box.rect.width()-8,top_h)
        painter.setFont(box.font)
        painter.setPen(box.palette.text().color())
        painter.drawText(rect,Qt.AlignmentFlag.AlignCenter,parts[0])
        painter.setFont(small)
        painter.setPen(self.stock_color(index))
        rect.setY(y+top_h+2)
        rect.setHeight(lower_h)
        painter.drawText(rect,Qt.AlignmentFlag.AlignCenter,parts[1] if len(parts)>1 else '—')
        painter.restore()
