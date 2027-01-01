"""Read-only supplier price history: quotes and actual purchases side by side, never averaged."""
from PySide6.QtCore import QEvent, QTimer, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QPushButton, QVBoxLayout, QWidget

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import rfq_prices, suppliers
from morv.ui.document_table import DocumentTableDialog
from morv.ui.table_model import TupleModel
from morv.ui.tokens import LAYOUT
from morv.ui.widgets import DateEdit, muted, muted_icon
from morv.ui.workers import run_async

PRICE_HISTORY_TITLE = "العروض السابقة"
PAGE = 100
SOURCES = (("الكل", None), ("عروض الموردين", "quote"), ("فواتير الشراء الفعلية", "invoice"))


class _PriceHistoryContent:
    def _build_history(self, session, *, item_id=None, item_name='', source=None):
        self.session, self.page, self._serial = session, 0, 0
        self.item_id = item_id
        self.item = QLineEdit()
        self.item.setPlaceholderText("اسم الصنف أو كوده")
        self.item.setClearButtonEnabled(item_id is None)
        self.item.addAction(muted_icon('search'),QLineEdit.ActionPosition.LeadingPosition)
        self.search_timer = QTimer(self,singleShot=True,interval=200)
        self.search_timer.timeout.connect(lambda:self.load(0))
        if item_id is not None:
            self.item.setText(item_name)
            self.item.setReadOnly(True)
        self.supplier = QComboBox()
        self.supplier.addItem("كل الموردين", None)
        for row in suppliers.search(session.con, include_inactive=True):
            self.supplier.addItem(row[1], row[0])
        self.source = QComboBox()
        for label, value in SOURCES:
            self.source.addItem(label, value)
        self.source.setCurrentIndex(self.source.findData(source))
        self.start, self.end = DateEdit(optional=True), DateEdit(optional=True)
        period = QWidget()
        row = QHBoxLayout(period)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.start)
        row.addWidget(self.end)
        self.body.addWidget(DocumentTableDialog.fields([("الصنف", self.item), ("المورد", self.supplier), ("المصدر", self.source),
                                         ("الفترة: من — إلى", period)]))
        self.note = muted("")
        self.body.addWidget(self.note)
        self.model = TupleModel([
            ("التاريخ", lambda p: ltr(p.day)), ("المصدر", lambda p: "عرض" if p.kind == "quote" else "فاتورة"),
            ("المورد", lambda p: p.supplier), ("الصنف", lambda p: p.item), ("الكمية", lambda p: ltr(str(p.qty)) if p.qty is not None else 'غير محددة'),
            ("سعر الوحدة", lambda p: ltr(fmt(p.unit_price)) if p.unit_price is not None else "غير مقدم"),
            ("أساس السعر", lambda p: p.basis), ("DOT", lambda p: ltr(p.dot) if p.dot else "—"),
            ("الحالة", lambda p: p.status), ("المرجع", lambda p: ltr(p.ref))])
        self.view = DocumentTableDialog.read_only_table(self.model, self.body, {0: 2, 1: 1, 2: 3, 3: 4, 4: 1, 5: 2, 6: 2, 7: 1, 8: 2, 9: 2})
        self.view.setWordWrap(True)
        self.view.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.view.columns.multiline_rows = True
        self.view.viewport().installEventFilter(self)
        paging = QHBoxLayout()
        self.previous, self.next = QPushButton("السابق"), QPushButton("التالي")
        self.label = muted("")
        for widget in (self.previous, self.label, self.next):
            paging.addWidget(widget)
        paging.addStretch(1)
        self.body.addLayout(paging)
        self.previous.clicked.connect(lambda: self.load(self.page - 1))
        self.next.clicked.connect(lambda: self.load(self.page + 1))
        self.item.textChanged.connect(lambda *_:self.search_timer.start())
        self.item.returnPressed.connect(lambda:self.load(0))
        for combo in (self.supplier, self.source):
            combo.currentIndexChanged.connect(lambda *_: self.load(0))
        for edit in (self.start, self.end):
            edit.textChanged.connect(lambda *_: self.load(0))
        self.load(0)

    def load(self, page):
        self.search_timer.stop()
        self.page, self._serial = max(page, 0), self._serial + 1
        serial, user, offset = self._serial, self.session.user, self.page * PAGE
        filters = dict(item_id=self.item_id, item_text=self.item.text() if self.item_id is None else None,
                       supplier_id=self.supplier.currentData(),
                       source=self.source.currentData(), start=self.start.text().strip() or None,
                       end=self.end.text().strip() or None)
        self.previous.setEnabled(False)
        self.next.setEnabled(False)
        self.note.setText("جارٍ التحميل…")
        run_async(lambda con: rfq_prices.history(con, user, limit=PAGE + 1, offset=offset, **filters),
                  lambda rows, error: self._loaded(serial, rows, error), self, self.session.con)

    def _loaded(self, serial, rows, error):
        if serial != self._serial:
            return
        if error:
            self.model.reset_rows([])
            self.note.setText(error)
            self.label.setText("")
            return
        rows = self._visible_rows(rows)
        more = len(rows) > PAGE
        self.model.reset_rows(rows[:PAGE])
        self.view.columns.schedule()
        self.previous.setEnabled(self.page > 0)
        self.next.setEnabled(more)
        paged = self.page > 0 or more
        for widget in (self.previous,self.next,self.label):
            widget.setVisible(paged)
        self.label.setText(f"الصفحة {self.page + 1}")
        self.note.setText(f"النتائج المعروضة: {self.page*PAGE+1}–{self.page*PAGE+min(len(rows),PAGE)}"
                          if rows else "لا توجد أسعار مطابقة.")
        if not self.session.can("purchases.rfq.view"):
            self.note.setText("لا تملك صلاحية عرض العروض السابقة.")
        elif not rfq_prices.can_see_purchases(self.session.con,self.session.user):
            self.note.setText("أسعار الشراء الفعلية تتطلب صلاحية الشراء أو رؤية التكلفة؛ المعروض عروض الموردين فقط.")


    def _visible_rows(self, rows):
        if not self.session.can('purchases.rfq.view'):
            return []
        if not rfq_prices.can_see_purchases(self.session.con,self.session.user):
            return [point for point in rows if point.kind!='invoice']
        return rows

    def eventFilter(self, watched, event):
        protected = event.type()==QEvent.Type.ToolTip or (
            event.type()==QEvent.Type.KeyPress and event.matches(QKeySequence.StandardKey.Copy))
        if protected:
            visible = self._visible_rows(self.model.rows)
            if len(visible)!=len(self.model.rows):
                self.model.reset_rows(visible)
                self.note.setText('تغيرت صلاحية العرض؛ حُجبت البيانات غير المسموح بها.')
        return False


class PriceHistoryPanel(_PriceHistoryContent, QWidget):
    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(LAYOUT['document_spacing'])
        self._build_history(session)


class PriceHistoryDialog(_PriceHistoryContent, DocumentTableDialog):
    def __init__(self, session, parent=None, *, item_id=None, item_name='', source=None):
        super().__init__(PRICE_HISTORY_TITLE, parent)
        self._build_history(session, item_id=item_id, item_name=item_name, source=source)
        self.add_close_footer()
