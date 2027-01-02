"""Search a transient report list without changing the combo's navigation model."""
import sqlite3

from PySide6.QtCore import QEvent, QPoint, QSize, Qt
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QComboBox, QFrame, QHeaderView, QLineEdit, QTreeView, QVBoxLayout

from morv.core.text import norm_ar
from morv.infra import reports, settings
from morv.infra.db.connection import NestedTransaction
from morv.ui import icons, theme
from morv.ui.widgets import Notice


class ReportPicker(QComboBox):
    def __init__(self, session):
        super().__init__()
        self.session = session
        self.popup = QFrame(self, Qt.WindowType.Popup)
        self.popup.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(self.popup)
        self.query = QLineEdit()
        self.query.setPlaceholderText("بحث عن تقرير")
        self.query.setClearButtonEnabled(True)
        self.results = QTreeView()
        self.results.setRootIsDecorated(False)
        self.results.setHeaderHidden(True)
        self.results.setEditTriggers(QTreeView.EditTrigger.NoEditTriggers)
        self.results.setIconSize(QSize(20, 20))
        self.rows = QStandardItemModel(0, 2, self.results)
        self.results.setModel(self.rows)
        header = self.results.header()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(32)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.notice = Notice()
        layout.addWidget(self.query)
        layout.addWidget(self.results)
        layout.addWidget(self.notice)
        self.query.textChanged.connect(self._filter)
        self.results.clicked.connect(self._choose)
        for widget in (self.query, self.results):
            widget.installEventFilter(self)
        self.allowed = set()
        self.favorites = set()
        self.owner_id = None

    def wheelEvent(self, event):
        event.ignore()

    def keyPressEvent(self, event):
        # The base combo's type-ahead and arrows would commit a hidden catalogue entry.
        if event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab, Qt.Key.Key_Escape):
            event.ignore()
            return
        text = event.text()
        if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Home, Qt.Key.Key_End,
                           Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_F4) or text.isprintable() and text:
            self.showPopup()
            if text.isprintable() and text.strip():
                self.query.insert(text)
        else:
            event.ignore()

    def _saved(self):
        key = settings.report_favorites_key(self.session.user)
        return set(settings.get(self.session.con, key).split(",")) & set(reports.KEYS)

    def showPopup(self):
        self.owner_id = self.session.user.id
        self.popup.setLayoutDirection(self.layoutDirection())
        self.results.setColumnWidth(1, 44)
        self.notice.hide()
        self.query.clear()
        try:
            self.allowed = reports.available_keys(self.session.con, self.session.user)
            self.favorites = self._saved()
        except sqlite3.Error:
            self.allowed = set()
            self.notice.show_message("تعذر تحميل قائمة التقارير")
        self._filter()
        area = self.screen().availableGeometry()
        width = min(area.width(), max(390, self.width() + 92))
        height = min(440, area.height())
        pos = self.mapToGlobal(QPoint(0, self.height()))
        x = pos.x() + self.width() - width if self.isRightToLeft() else pos.x()
        y = pos.y() if pos.y() + height <= area.bottom() + 1 else pos.y() - self.height() - height
        self.popup.setGeometry(max(area.left(), min(x, area.right() + 1 - width)),
                               max(area.top(), y), width, height)
        self.popup.show()
        self.query.setFocus()

    def hidePopup(self):
        self.popup.hide()
        super().hidePopup()

    def refresh_access(self):
        if self.popup.isVisible():
            if self.owner_id != self.session.user.id:
                self.allowed.clear()
                self.hidePopup()
                return
            try:
                allowed = reports.available_keys(self.session.con, self.session.user)
            except sqlite3.Error:
                allowed = set()
            if allowed != self.allowed:
                self.allowed = allowed
                self._filter()

    def _filter(self):
        self.rows.removeRows(0, self.rows.rowCount())
        query = norm_ar(self.query.text())
        matches = {k for k in self.allowed if query in norm_ar(reports.TITLES[k])}
        colors = theme.current_colors()
        stars = (icons.icon("fa6-star-regular", colors["muted"]), icons.icon("fa6-star", colors["primary"]))
        groups = (("المفضلة", reports.KEYS), *reports.GROUPS)
        for i, (label, keys) in enumerate(groups):
            visible = [k for k in keys if k in matches and (k in self.favorites) == (i == 0)]
            if not visible:
                continue
            self._heading(label)
            for key in visible:
                title = QStandardItem(reports.TITLES[key])
                title.setData(key)
                title.setSizeHint(QSize(0, max(32, self.fontMetrics().height() + 8)))
                star = QStandardItem(stars[key in self.favorites], "")
                star.setToolTip("إزالة من المفضلة" if key in self.favorites else "إضافة إلى المفضلة")
                star.setAccessibleText(star.toolTip())
                self.rows.appendRow([title, star])
        if not matches:
            self._heading("لا توجد تقارير مطابقة")
        self.results.scrollToTop()

    def _heading(self, text):
        item = QStandardItem(text)
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        font = self.font()
        font.setBold(True)
        item.setFont(font)
        self.rows.appendRow(item)
        self.results.setFirstColumnSpanned(item.row(), self.results.rootIndex(), True)

    def _choose(self, index):
        if not index.isValid():
            return
        key = self.rows.item(index.row()).data()
        self.refresh_access()
        if not self.popup.isVisible() or key not in self.allowed:
            return
        if index.column() == 0:
            self.hidePopup()
            self.setCurrentIndex(self.findData(key))
            return
        actor = self.session.user
        try:
            saved = self._saved()
            updated = saved - {key} if key in self.favorites else saved | {key}
            settings.put_preference(self.session.con, settings.report_favorites_key(actor),
                                    ",".join(sorted(updated)), by=actor)
        except (sqlite3.Error, NestedTransaction):
            self.notice.show_message("تعذر حفظ المفضلة")
            return
        self.notice.hide()
        self.favorites = updated
        self._filter()
        if self.results.hasFocus():
            for row in range(self.rows.rowCount()):
                if self.rows.item(row).data() == key:
                    self.results.setCurrentIndex(self.rows.index(row, 0))
                    break

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key == Qt.Key.Key_Escape:
                self.hidePopup()
                return True
            if obj is self.query and key == Qt.Key.Key_Down:
                self.results.setFocus()
                self.results.setCurrentIndex(self.rows.index(1, 0))
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._choose(self.rows.index(1, 0) if obj is self.query else self.results.currentIndex())
                return True
            if obj is self.results and key == Qt.Key.Key_Space:
                self._choose(self.results.currentIndex().siblingAtColumn(1))
                return True
        return super().eventFilter(obj, event)
