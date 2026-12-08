"""Generic tuple-backed Qt table model shared by lists and summary tables."""
from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal

from morv.ui import tokens


class TupleModel(QAbstractTableModel):
    checkedChanged = Signal(object, bool)
    def __init__(self, columns: list, icon_for=None, *, column_alignments=None):
        super().__init__()
        self.columns = columns
        if column_alignments is not None and len(column_alignments) != len(columns):
            raise ValueError("Column alignments do not match table columns")
        self.column_alignments = tuple(column_alignments) if column_alignments is not None else None
        self.icon_for = icon_for
        self.icon_color = tokens.ICON_MUTED
        self._icon_cache: dict = {}
        self.rows: list = []
        self.checked_ids = None
        self.cell_icons = {}

    def reset_rows(self, rows: list) -> None:
        self.beginResetModel()
        self.rows = list(rows)
        self.endResetModel()

    def append_rows(self, rows: list) -> None:
        if not rows:
            return
        self.beginInsertRows(QModelIndex(), len(self.rows), len(self.rows) + len(rows) - 1)
        self.rows.extend(rows)
        self.endInsertRows()

    def rowCount(self, parent=None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def columnCount(self, parent=None) -> int:
        return len(self.columns)

    def flags(self, index):
        flags = super().flags(index)
        if index.isValid() and index.column() == 0 and self.checked_ids is not None:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if not index.isValid() or index.column() != 0 or role != Qt.ItemDataRole.CheckStateRole or self.checked_ids is None:
            return False
        row = self.rows[index.row()]
        checked = value == Qt.CheckState.Checked or value == Qt.CheckState.Checked.value
        if checked:
            self.checked_ids.add(row[0])
        else:
            self.checked_ids.discard(row[0])
        self.dataChanged.emit(index,index,[Qt.ItemDataRole.CheckStateRole])
        self.checkedChanged.emit(row,checked)
        return True

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        if role == Qt.ItemDataRole.CheckStateRole and index.column() == 0 and self.checked_ids is not None:
            return Qt.CheckState.Checked if self.rows[index.row()][0] in self.checked_ids else Qt.CheckState.Unchecked
        if index.column() in self.cell_icons:
            if role == Qt.ItemDataRole.DecorationRole:
                from morv.ui import icons
                name = self.cell_icons[index.column()]
                if name not in self._icon_cache:
                    self._icon_cache[name] = icons.icon(name,self.icon_color,18)
                return self._icon_cache[name]
            if role in (Qt.ItemDataRole.ToolTipRole,Qt.ItemDataRole.AccessibleTextRole):
                return self.columns[index.column()][0]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return self.columns[index.column()][1](self.rows[index.row()])
        if role == Qt.ItemDataRole.TextAlignmentRole and self.column_alignments is not None:
            return self.column_alignments[index.column()]
        if role == Qt.ItemDataRole.DecorationRole and index.column() == 0 and self.icon_for:
            name = self.icon_for(self.rows[index.row()])
            if name not in self._icon_cache:
                from morv.ui import icons
                self._icon_cache[name] = icons.icon(name, self.icon_color, 18)
            return self._icon_cache[name]
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                return self.columns[section][0]
            if role == Qt.ItemDataRole.TextAlignmentRole and self.column_alignments is not None:
                return self.column_alignments[section]
        return None
