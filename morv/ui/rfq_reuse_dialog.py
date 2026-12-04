"""Select catalog items from an earlier offer without copying supplier commercial terms."""
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit

from morv.core.rfq import RfqError, integer
from morv.infra import supplier_offers
from morv.infra.db.connection import DatabaseFailure
from morv.ui.document_table import DocumentTableDialog
from morv.ui.table_model import TupleModel
from morv.ui.widgets import action_row, field, icon_button, muted, space_button_icon


class ReuseOfferItemsDialog(DocumentTableDialog):
    release_on_close = True
    PAGE = 50

    def __init__(self, session, existing, parent=None, *, allow_quantities=False):
        super().__init__('استدعاء أصناف من عرض سابق', parent)
        self.session, self.existing = session, set(existing)
        self.allow_quantities = allow_quantities
        self.result_items = ()
        self.offset = 0
        self.query = ''
        self.search = QLineEdit()
        self.search.setPlaceholderText('المورد أو رقم العرض أو الصنف')
        self.search.returnPressed.connect(self.search_offers)
        search_button = icon_button('بحث', 'fa6-eye')
        search_button.clicked.connect(self.search_offers)
        self.body.addWidget(field('البحث في العروض', self.search))
        self.previous_button = icon_button('السابق', 'fa6-chevron-right')
        self.next_button = icon_button('التالي', 'fa6-chevron-left')
        self.previous_button.clicked.connect(lambda: self.change_page(-1))
        self.next_button.clicked.connect(lambda: self.change_page(1))
        self.body.addLayout(action_row(search_button, self.previous_button, self.next_button))
        self.offer = QComboBox()
        self.offer.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.offer.setMinimumContentsLength(20)
        self.body.addWidget(field('العرض المصدر', self.offer))
        self.info = muted('اختر عرضًا لاستدعاء أصنافه.')
        self.body.addWidget(self.info)
        self.model = TupleModel([('الصنف', lambda r: r[1]), ('كمية العرض السابق', lambda r: str(r[2]))])
        self.model.checked_ids = set()
        self.table = self.read_only_table(self.model, self.body, {0: 3, 1: 1})
        self.copy_quantities = QCheckBox('نقل الكميات فقط بعد تأكيدها من المورد الجديد')
        self.copy_quantities.setToolTip('بدون هذا الاختيار تبدأ الكميات بصفر. لا تنقل الأسعار أو بيانات الدفعات.')
        self.body.addWidget(self.copy_quantities)
        self.apply_button = self.add_footer('استدعاء المحدد', self.apply_selection)
        self.offer.currentIndexChanged.connect(self.load_items)
        self.model.checkedChanged.connect(lambda *_: self.update_actions())
        for button in (search_button, self.previous_button, self.next_button):
            space_button_icon(button)
        self.reload_offers()

    def search_offers(self):
        self.query = self.search.text()
        self.offset = 0
        self.reload_offers()

    def change_page(self, direction):
        self.offset = max(0, self.offset + direction * self.PAGE)
        self.reload_offers()

    def reload_offers(self):
        self.notice.show_message('')
        try:
            rows = supplier_offers.list_offers(self.session.con, self.session.user, query=self.query,
                                               state='all', limit=self.PAGE + 1, offset=self.offset,
                                               include_totals=False)
        except (ValueError, DatabaseFailure) as error:
            rows = []
            self.notice.show_message(str(error))
        with QSignalBlocker(self.offer):
            self.offer.clear()
            self.offer.addItem('اختر العرض السابق', None)
            for row in rows[:self.PAGE]:
                label = f'{row[0]} · {row[1]} · {row[2] or "—"} · {row[3]}'
                self.offer.addItem(label, (row[0], row[6]))
        self.previous_button.setEnabled(self.offset > 0)
        self.next_button.setEnabled(len(rows) > self.PAGE)
        self.load_items()

    def load_items(self, *_):
        self.copy_quantities.setChecked(False)
        self.model.checked_ids.clear()
        rows = ()
        source = self.offer.currentData()
        self.info.setText('اختر عرضًا لاستدعاء أصنافه.')
        if source is not None:
            try:
                rows = supplier_offers.reuse_items(self.session.con, self.session.user, *source)
            except (ValueError, DatabaseFailure) as error:
                self.notice.show_message(str(error))
            excluded = sum(not row[3] or row[0] in self.existing for row in rows)
            rows = tuple(row for row in rows if row[3] and row[0] not in self.existing)
            self.info.setText(f'{len(rows)} أصناف قابلة للاستدعاء · {excluded} موقوفة أو موجودة بالفعل')
            self.model.checked_ids.update(row[0] for row in rows)
        self.model.reset_rows(list(rows))
        self.table.columns.schedule()
        self.update_actions()

    def update_actions(self):
        selected = bool(self.model.checked_ids)
        self.apply_button.setEnabled(selected)
        self.copy_quantities.setEnabled(selected and self.allow_quantities)

    def apply_selection(self):
        source = self.offer.currentData()
        wanted = tuple(row for row in self.model.rows if row[0] in self.model.checked_ids)
        if source is None or not wanted:
            return
        try:
            current = {row[0]: row for row in supplier_offers.reuse_items(
                self.session.con, self.session.user, *source)}
            if any(current.get(row[0]) != row for row in wanted):
                raise RfqError('تغيرت بيانات الأصناف؛ أعد اختيار العرض')
            copy = self.allow_quantities and self.copy_quantities.isChecked()
            self.result_items = tuple((iid, name, integer(qty, 'الكمية المتاحة') if copy else 0)
                                      for iid, name, qty, _ in wanted)
        except (ValueError, DatabaseFailure) as error:
            self.notice.show_message(str(error))
            return
        self.accept()
