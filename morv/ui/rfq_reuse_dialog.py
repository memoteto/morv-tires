"""Select catalog items from an earlier offer without copying supplier commercial terms."""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QCheckBox, QLineEdit

from morv.core.rfq import RfqError, integer
from morv.infra import supplier_offers
from morv.infra.db.connection import DatabaseFailure
from morv.ui.document_table import DocumentTableDialog
from morv.ui.table_model import TupleModel
from morv.ui.widgets import action_row, icon_button, muted, muted_icon, space_button_icon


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
        self.search.setPlaceholderText('ابحث باسم المورد أو رقم العرض أو الصنف أو الكود')
        self.search.setClearButtonEnabled(True)
        self.search.addAction(muted_icon('search'), QLineEdit.ActionPosition.LeadingPosition)
        self.search_timer = QTimer(self,singleShot=True,interval=200)
        self.search_timer.timeout.connect(self.search_offers)
        self.search.textChanged.connect(lambda *_:self.search_timer.start())
        self.search.returnPressed.connect(self.search_offers)
        self.body.addWidget(self.search)
        self.source_model = TupleModel([('المورد',lambda r:r[1]),('رقم العرض',lambda r:str(r[0])),
            ('مرجع المورد',lambda r:r[2] or '—'),('التاريخ',lambda r:r[3])])
        self.source_table = self.read_only_table(self.source_model,self.body,{0:3,1:1,2:2,3:2})
        self.more_button = icon_button('عرض المزيد','fa6-chevron-left')
        self.more_button.clicked.connect(self.load_more)
        self.body.addLayout(action_row(self.more_button))
        self.info = muted('اختر عرضًا لاستدعاء أصنافه.')
        self.body.addWidget(self.info)
        self.model = TupleModel([('الصنف', lambda r: r[1]), ('كمية العرض السابق', lambda r: str(r[2]))])
        self.model.checked_ids = set()
        self.table = self.read_only_table(self.model, self.body, {0: 3, 1: 1})
        self.copy_quantities = QCheckBox('نقل الكميات السابقة أيضًا بعد تأكيدها من المورد')
        self.copy_quantities.setToolTip('لا تنقل الأسعار أو شروط العرض أو بيانات الدفعات. بدونه تبدأ الكميات بصفر.')
        self.body.addWidget(self.copy_quantities)
        self.quantity_hint = muted('')
        self.body.addWidget(self.quantity_hint)
        self.apply_button = self.add_footer('استدعاء المحدد', self.apply_selection)
        self.source_table.selectionModel().currentRowChanged.connect(self.load_items)
        self.model.checkedChanged.connect(lambda *_: self.update_actions())
        space_button_icon(self.more_button)
        self.reload_offers()

    def search_offers(self):
        self.search_timer.stop()
        self.query = self.search.text()
        self.offset = 0
        self.reload_offers()

    def load_more(self):
        self.offset += self.PAGE
        self.reload_offers(append=True)

    def selected_source(self):
        index = self.source_table.currentIndex()
        if not index.isValid():
            return None
        row = self.source_model.rows[index.row()]
        return row[0],row[6]

    def reload_offers(self, *, append=False):
        self.notice.show_message('')
        try:
            rows = supplier_offers.list_offers(self.session.con, self.session.user, query=self.query,
                                               state='all', limit=self.PAGE + 1, offset=self.offset,
                                               include_totals=False)
        except (ValueError, DatabaseFailure) as error:
            rows = []
            self.notice.show_message(str(error))
        if append:
            self.source_model.append_rows(rows[:self.PAGE])
        else:
            self.source_model.reset_rows(rows[:self.PAGE])
            self.load_items()
        self.source_table.columns.schedule()
        self.more_button.setVisible(len(rows)>self.PAGE)

    def load_items(self, *_):
        self.copy_quantities.setChecked(False)
        self.model.checked_ids.clear()
        rows = ()
        source = self.selected_source()
        self.info.setText('اختر عرضًا من الجدول أعلاه لاستدعاء أصنافه.' if self.source_model.rows else 'لا توجد عروض مطابقة للبحث.')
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
        self.quantity_hint.setText('اختر المورد الجديد في نافذة العرض أولًا لتفعيل نقل الكميات.'
            if not self.allow_quantities else 'اختر الأصناف ثم فعّل نقل الكميات إذا أكدها المورد الجديد.'
            if not selected else 'يمكن نقل الأصناف فقط أو نقل كمياتها أيضًا؛ الأسعار تبقى فارغة.')

    def apply_selection(self):
        source = self.selected_source()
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
