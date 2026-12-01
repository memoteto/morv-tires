"""Read-only supplier price history: quotes and actual purchases side by side, never averaged."""
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QPushButton, QWidget

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import rfq_prices, suppliers
from morv.ui.document_table import DocumentTableDialog
from morv.ui.table_model import TupleModel
from morv.ui.widgets import DateEdit, muted
from morv.ui.workers import run_async

PAGE = 100
SOURCES = (("الكل", None), ("عروض الموردين", "quote"), ("فواتير الشراء الفعلية", "invoice"))


class PriceHistoryDialog(DocumentTableDialog):
    def __init__(self, session, parent=None):
        super().__init__("تاريخ أسعار الموردين — للقراءة", parent)
        self.session, self.page, self._serial = session, 0, 0
        self.item = QLineEdit()
        self.item.setPlaceholderText("اسم الصنف أو كوده")
        self.supplier = QComboBox()
        self.supplier.addItem("كل الموردين", None)
        for row in suppliers.search(session.con, include_inactive=True):
            self.supplier.addItem(row[1], row[0])
        self.source = QComboBox()
        for label, value in SOURCES:
            self.source.addItem(label, value)
        self.start, self.end = DateEdit(optional=True), DateEdit(optional=True)
        period = QWidget()
        row = QHBoxLayout(period)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.start)
        row.addWidget(self.end)
        self.body.addWidget(self.fields([("الصنف", self.item), ("المورد", self.supplier), ("المصدر", self.source),
                                         ("الفترة: من — إلى", period)]))
        self.note = muted("")
        self.body.addWidget(self.note)
        self.model = TupleModel([
            ("التاريخ", lambda p: ltr(p.day)), ("المصدر", lambda p: "عرض" if p.kind == "quote" else "فاتورة"),
            ("المورد", lambda p: p.supplier), ("الصنف", lambda p: p.item), ("الكمية", lambda p: ltr(str(p.qty))),
            ("سعر الوحدة", lambda p: ltr(fmt(p.unit_price)) if p.unit_price is not None else "غير مقدم"),
            ("أساس السعر", lambda p: p.basis), ("DOT", lambda p: ltr(p.dot) if p.dot else "—"),
            ("الحالة", lambda p: p.status), ("المرجع", lambda p: ltr(p.ref))])
        self.view = self.read_only_table(self.model, self.body, {0: 2, 1: 1, 2: 3, 3: 4, 4: 1, 5: 2, 6: 2, 7: 1, 8: 2, 9: 2})
        paging = QHBoxLayout()
        self.previous, self.next = QPushButton("السابق"), QPushButton("التالي")
        self.label = muted("")
        for widget in (self.previous, self.label, self.next):
            paging.addWidget(widget)
        paging.addStretch(1)
        self.body.addLayout(paging)
        self.add_close_footer()
        self.previous.clicked.connect(lambda: self.load(self.page - 1))
        self.next.clicked.connect(lambda: self.load(self.page + 1))
        self.item.editingFinished.connect(lambda: self.load(0))
        for combo in (self.supplier, self.source):
            combo.currentIndexChanged.connect(lambda *_: self.load(0))
        for edit in (self.start, self.end):
            edit.textChanged.connect(lambda *_: self.load(0))
        self.load(0)

    def load(self, page):
        self.page, self._serial = max(page, 0), self._serial + 1
        serial, user, offset = self._serial, self.session.user, self.page * PAGE
        filters = dict(item_text=self.item.text(), supplier_id=self.supplier.currentData(),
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
        more = len(rows) > PAGE
        self.model.reset_rows(rows[:PAGE])
        self.previous.setEnabled(self.page > 0)
        self.next.setEnabled(more)
        self.label.setText(f"الصفحة {self.page + 1}")
        self.note.setText("" if rows else "لا توجد أسعار مطابقة.")
        if not self.session.can("purchases.post") and not self.session.can("items.cost_view"):
            self.note.setText("أسعار الشراء الفعلية تتطلب صلاحية الشراء أو رؤية التكلفة؛ المعروض عروض الموردين فقط.")
