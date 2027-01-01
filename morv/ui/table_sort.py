"""Explicit date-header ordering for views whose data source owns the complete result order."""
from PySide6.QtCore import QObject, Qt


class DateHeaderOrder(QObject):
    def __init__(self, view, columns, on_change, *, oldest=False):
        super().__init__(view)
        self.header = view.horizontalHeader()
        self.columns = tuple(columns)
        if not self.columns or any(not 0 <= col < self.header.count() for col in self.columns):
            raise ValueError("Invalid date columns")
        if view.isSortingEnabled():
            raise ValueError("Source ordering cannot share local model sorting")
        self.column = self.columns[0]
        self.oldest = oldest
        self.on_change = on_change
        self.header.setSectionsClickable(True)
        self._show_order()
        self.header.sectionClicked.connect(self._clicked)

    def _show_order(self):
        self.header.setSortIndicator(self.column, Qt.SortOrder.AscendingOrder if self.oldest
                                     else Qt.SortOrder.DescendingOrder)
        self.header.setSortIndicatorShown(True)

    def _clicked(self, section):
        # QHeaderView may change its indicator on any click even without model sorting.
        if section not in self.columns:
            self._show_order()
            return
        self.oldest = not self.oldest if section == self.column else False
        self.column = section
        self._show_order()
        self.on_change()
