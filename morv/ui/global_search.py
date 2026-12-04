"""Bounded keyboard-driven global search using the existing read worker and modal."""
from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import QLabel, QLineEdit, QListWidget, QListWidgetItem

from morv.core.text import ltr
from morv.infra import global_search
from morv.ui.modal import Modal
from morv.ui.widgets import muted_icon
from morv.ui.workers import run_async


GROUPS = {
    "customers": ("العملاء", "fa6-users"),
    "suppliers": ("الموردون", "fa6-truck"),
    "inventory": ("الأصناف", "fa6-boxes-stacked"),
    "sales": ("فواتير البيع", "fa6-cash-register"),
    "purchases": ("فواتير الشراء", "fa6-truck"),
    "installments": ("عقود التقسيط", "fa6-calendar"),
}


class GlobalSearchDialog(Modal):
    release_on_close = True

    def __init__(self, session, parent, *, blocked=None):
        super().__init__("البحث العام", parent, size="medium", table_mode=True, height=460)
        self.session = session
        self.blocked = blocked
        self.hit = None
        self._generation = 0
        self._running = False
        self._closing = False
        self.search = QLineEdit(self)
        self.search.setAccessibleName("البحث العام")
        self.search.setPlaceholderText("اسم، موبايل، كود، باركود أو رقم مستند")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(muted_icon("fa6-magnifying-glass"), QLineEdit.ActionPosition.LeadingPosition)
        self.body.addWidget(self.search)
        self.status = QLabel("ابحث عن عميل أو مورد أو صنف أو مستند.", self)
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        self.body.addWidget(self.status)
        self.results = QListWidget(self)
        self.results.setAccessibleName("نتائج البحث")
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.body.addWidget(self.results, 1)
        hint = QLabel("↑ ↓ للتنقل · Enter للفتح · Esc للإغلاق", self)
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        self.body.addWidget(hint)
        self._timer = QTimer(self, singleShot=True, interval=200)
        self._timer.timeout.connect(self._launch)
        self.search.textChanged.connect(self._changed)
        self.results.itemDoubleClicked.connect(self._activate)
        self.search.installEventFilter(self)
        self.results.installEventFilter(self)

    def showEvent(self, event):
        super().showEvent(event)
        self.search.setFocus()

    def _changed(self, _text):
        self._generation += 1
        self._timer.stop()
        self.results.clear()
        self.notice.show_message("")
        query = self.search.text().strip()
        if not query:
            self.status.setText("ابحث عن عميل أو مورد أو صنف أو مستند.")
        elif len(query) > global_search.MAX_QUERY_LENGTH:
            self.status.setText("اختصر عبارة البحث إلى 128 حرفًا أو أقل.")
        else:
            self.status.setText("جارٍ البحث…")
            self._timer.start()

    def _launch(self):
        query = self.search.text().strip()
        if self._closing or self._running or not query or len(query) > global_search.MAX_QUERY_LENGTH:
            return
        generation, by = self._generation, self.session.user
        self._running = True
        run_async(lambda con: global_search.search(con, by, query),
                  lambda hits, err: self._complete(generation, hits, err),
                  self, self.session.con)

    def _complete(self, generation, hits, err):
        self._running = False
        if self._closing:
            return
        if generation != self._generation:
            if not self._timer.isActive():
                self._launch()
            return
        if err:
            self.status.setText("تعذّر تحميل نتائج البحث. أعد المحاولة.")
            return
        # The worker snapshot may precede a permission change or record deactivation.
        current = [global_search.resolve(self.session.con, self.session.user, h.kind, h.record_id)
                   for h in (hits or ())]
        current = [h for h in current if h is not None]
        self.results.clear()
        for kind, (title, icon) in GROUPS.items():
            rows = [h for h in current if h.kind == kind]
            if not rows:
                continue
            heading = QListWidgetItem(muted_icon(icon), title)
            heading.setFlags(Qt.ItemFlag.NoItemFlags)
            font = heading.font()
            font.setBold(True)
            heading.setFont(font)
            self.results.addItem(heading)
            for hit in rows:
                label = ltr(hit.title) if kind in ("sales", "purchases", "installments") else hit.title
                detail = ltr(hit.detail) if kind in ("customers", "suppliers", "inventory") else hit.detail
                value = f"{label}   ·   {detail}" if hit.detail else label
                item = QListWidgetItem(value)
                item.setData(Qt.ItemDataRole.UserRole, hit)
                item.setToolTip(value)
                self.results.addItem(item)
        self.status.setText(f"{len(current)} نتيجة · حتى 6 لكل قسم" if current else "لا توجد نتائج مطابقة.")
        self._move(1)

    def _move(self, step):
        row = self.results.currentRow()
        if row < 0:
            row = -1 if step > 0 else self.results.count()
        for index in range(row + step, self.results.count() if step > 0 else -1, step):
            item = self.results.item(index)
            if item.data(Qt.ItemDataRole.UserRole) is not None:
                self.results.setCurrentRow(index)
                self.results.scrollToItem(item)
                return

    def eventFilter(self, watched, event):
        if watched in (self.search, self.results) and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                self._move(-1 if event.key() == Qt.Key.Key_Up else 1)
                return True
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._activate(self.results.currentItem())
                return True
        return super().eventFilter(watched, event)

    def _activate(self, item):
        if self._closing or item is None:
            return
        hit = item.data(Qt.ItemDataRole.UserRole)
        if hit is None:
            return
        hit = global_search.resolve(self.session.con, self.session.user, hit.kind, hit.record_id)
        if hit is None:
            self.results.clear()
            self.status.setText("السجل غير متاح أو تغيرت صلاحية الاطلاع.")
            return
        reason = self.blocked(hit.kind) if self.blocked is not None else ""
        if reason:
            self.notice.show_message(reason, "warn")
            return
        self.hit = hit
        self.accept()

    def done(self, result):
        self._closing = True
        self._generation += 1
        self._timer.stop()
        super().done(result)
