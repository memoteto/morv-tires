"""Central RFQ document entry with stable revisions and a fixed line action toolbar."""
from dataclasses import replace
from datetime import date, timedelta
import uuid

from PySide6.QtCore import Qt, QTimer, QSignalBlocker
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QAbstractItemView, QFileDialog, QLineEdit, QPushButton, QComboBox, QLabel, QMenu

from morv.core import item_kinds
from morv.core.money import fmt
from morv.core.rfq import RequestLine, RfqError
from morv.core.text import ltr
from morv.infra import rfq, rfq_excel, settings, suppliers
from morv.ui.adaptive_layout import AdaptiveFields
from morv.ui.document_table import DocumentDraftDialog
from morv.ui.discount_input import AmountOrPercentRow
from morv.ui.rfq_line_model import QuoteDraftEditor, QuoteDraftModel
from morv.ui.modal import Modal, ask
from morv.ui.item_search import ItemSearch
from morv.ui.party_search import MultiPartySearch, PartySearch, create_party_from_search
from morv.ui.widgets import int_edit, whole_number, DateEdit, field, icon_button, ltr_edit, space_button_icon, action_row, section_card


class RequestDialog(DocumentDraftDialog):
    def __init__(self, session, request_id=None, parent=None):
        super().__init__("طلب عرض أسعار", parent)
        self.session, self.saved = session, None
        self.key = uuid.uuid4().hex
        self.original = rfq.get_request(session.con, session.user, request_id) if request_id else None
        self.lines = []
        self.names = {}
        self.selected_item = None
        self.editing = None
        self.issued = DateEdit()
        self.expires = DateEdit(allow_future=True)
        self.expires.setText((date.today() + timedelta(days=14)).isoformat())
        self.notes = QLineEdit()
        self.reason = QLineEdit(self)
        self.reason.setVisible(bool(self.original))
        self.parties = MultiPartySearch(self, label="المورد", lookup=lambda q, n: suppliers.search(
            session.con, q, limit=n), new=self._register_supplier,
            can_new=lambda: self.session.can("suppliers.manage") and self.session.can("purchases.rfq.manage"))
        self.draft_fields([("التاريخ", self.issued), ("انتهاء الطلب", self.expires)])
        self.summary_layout.insertWidget(1, field("الموردون المدعوون — بحث واختيار متعدد", self.parties))
        self.item = ItemSearch(self, lambda: item_kinds.STOCKED)
        self.qty = int_edit("الكمية")
        self.qty.setText("1")
        self.minimum_year = ltr_edit("اختياري")
        self.line_notes = QLineEdit()
        self.pin_entry([("الصنف", self.item), ("الكمية", self.qty)], column_weights=(4,1))
        optional = [("ملاحظات الطلب",self.notes),("أقدم سنة تصنيع مقبولة",self.minimum_year),
                    ("اشتراطات السطر",self.line_notes)]
        if self.original:
            optional.append(("سبب إصدار تعديل",self.reason))
        self.details_toggle,self.details_fields = self.optional_fields("تفاصيل واشتراطات إضافية",optional)
        # Keep the line action outside the form's conditional scrolling area.
        self.remove_button = icon_button("حذف السطر المحدد", "fa6-trash-can")
        self.remove_button.clicked.connect(self.remove_line)
        self.line_actions.addWidget(self.remove_button,0, Qt.AlignmentFlag.AlignLeading)
        self.line_actions.addStretch(1)
        self.add_draft_table([("الصنف", lambda r: r[0]), ("الكمية", lambda r: str(r[1])),
                              ("سنة التصنيع الدنيا", lambda r: r[2]), ("الاشتراطات", lambda r: r[3])])
        self.line_table.doubleClicked.connect(self.edit_line)
        self.preview_button.setText("مراجعة الطلب")
        self.save_button = self.add_footer("حفظ الطلب", self.save)
        self.save_button.setEnabled(session.can("purchases.rfq.manage") and
                                    (not self.original or self.original['state'] == 'open'))
        self.qty.returnPressed.connect(self.add_line)
        if self.original:
            self.issued.setText(self.original['issued'])
            self.expires.setText(self.original['expires'])
            self.notes.setText(self.original['notes'])
            for supplier_id in self.original['supplier_ids']:
                supplier = suppliers.get(session.con, supplier_id)
                self.parties.add_party((supplier.id, supplier.name, supplier.mobile))
            for line in self.original['lines']:
                self.lines.append(RequestLine(line['key'], line['item_id'], line['qty'],
                                              line['minimum_year'], line['notes']))
                self.names[line['item_id']] = line['item_snapshot']['name']
        self.refresh_lines()
        for button in self.findChildren(QPushButton):
            space_button_icon(button)

    def _add_row(self, item_id, _kind, name):
        self.selected_item = item_id
        self.names[item_id] = name
        self.item.setPlaceholderText(name)
        self.qty.setFocus()
        self.qty.selectAll()

    def add_line(self):
        try:
            if self.selected_item is None:
                raise RfqError("اختر الصنف من نتائج البحث")
            line = RequestLine(self.lines[self.editing].key if self.editing is not None else uuid.uuid4().hex,
                               self.selected_item, whole_number(self.qty.text()),
                               int(self.minimum_year.text()) if self.minimum_year.text().strip() else None,
                               self.line_notes.text())
            line.validate()
        except (RfqError, ValueError) as error:
            self.notice.show_message(str(error))
            return
        if self.editing is None:
            self.lines.append(line)
        else:
            self.lines[self.editing] = line
        self.editing = None
        self.selected_item = None
        self.item.setPlaceholderText("ابحث عن الصنف التالي")
        self.qty.setText("1")
        self.line_notes.clear()
        self.minimum_year.clear()
        self.refresh_lines()
        self.item.setFocus()

    def edit_line(self, index):
        self.editing = index.row()
        line = self.lines[self.editing]
        self.selected_item = line.item_id
        self.item.setPlaceholderText(self.names[line.item_id])
        self.qty.setText(str(line.qty))
        self.minimum_year.setText(str(line.minimum_year) if line.minimum_year else "")
        self.line_notes.setText(line.notes)
        self.qty.setFocus()
        self.qty.selectAll()

    def remove_line(self):
        index = self.line_table.currentIndex()
        if index.isValid():
            self.lines.pop(index.row())
            self.editing = None
            self.selected_item = None
            self.refresh_lines()

    def refresh_lines(self):
        self.line_model.reset_rows([(self.names[ln.item_id], ln.qty,
                                    str(ln.minimum_year) if ln.minimum_year else "—", ln.notes) for ln in self.lines])
        self.columns.schedule()
        self.summary.setText(f"{len(self.lines)} أصناف · إجمالي الكمية: {sum(ln.qty for ln in self.lines)} · بلا أثر محاسبي أو مخزني")

    def _register_supplier(self, query):
        if not self.session.can("purchases.rfq.manage"):
            return
        row = create_party_from_search(self.session, query, self, kind="supplier")
        if row is not None:
            self.parties.add_party(row)

    def review(self):
        self.refresh_lines()
        if not self.lines or not self.parties.selected_ids():
            self.notice.show_message("أضف صنفًا وموردًا واحدًا على الأقل")

    def save(self):
        if self.parties.search.pending and self.parties.search.text().strip():
            self.notice.show_message("اختر المورد الجاري البحث عنه أو امسح البحث قبل الحفظ")
            return
        if self.editing is not None or self.selected_item is not None or self.line_notes.text().strip() or self.minimum_year.text().strip():
            self.notice.show_message("أضف السطر الجاري أو أكمل تعديله قبل الحفظ")
            return
        try:
            self.saved = rfq.save_request(self.session.con, self.session.user, request_key=self.key,
                issued=self.issued.text(), expires=self.expires.text(), lines=tuple(self.lines),
                supplier_ids=self.parties.selected_ids(), notes=self.notes.text(),
                request_id=self.original['request_id'] if self.original else None,
                expected_revision=self.original['revision_id'] if self.original else None, reason=self.reason.text())
        except (RfqError, ValueError) as error:
            self.notice.show_message(str(error))
            return
        self.accept()


def _combo(entries):
    from PySide6.QtWidgets import QComboBox
    editor = QComboBox()
    for key, label in entries:
        editor.addItem(label, key)
    return editor


class QuoteOptionsDialog(Modal):
    """Own draft editors for the quote lifetime; cancel restores their pre-open state."""

    def __init__(self, title, groups, parent, *, collapse_extra=False):
        super().__init__(title, parent, size="large")
        self.editors = []
        for index,(caption, entries) in enumerate(groups):
            card, body, _ = section_card(caption, "fa6-percent", compact=True)
            body.addWidget(AdaptiveFields([field(label, editor) for label, editor in entries],
                                          max_columns=2))
            if collapse_extra and index:
                more = icon_button('خيارات متقدمة','fa6-chevron-left')
                more.setObjectName('choice')
                more.setCheckable(True)
                self.body.addWidget(more)
                card.hide()
                more.toggled.connect(card.setVisible)
            self.body.addWidget(card)
            self.editors.extend(editor for _, editor in entries)
        self.add_footer("تطبيق", self.accept)

    def edit(self):
        editors = [e.edit if isinstance(e, AmountOrPercentRow) else e for e in self.editors]
        values = [(editor, editor.currentIndex() if isinstance(editor, QComboBox) else editor.text())
                  for editor in editors if isinstance(editor, (QLineEdit, QComboBox))]
        units = [(e.unit_button, e.unit_button.isChecked()) for e in self.editors if isinstance(e, AmountOrPercentRow)]
        if self.exec():
            return True
        for editor, value in values:
            with QSignalBlocker(editor):
                if isinstance(editor, QComboBox):
                    editor.setCurrentIndex(value)
                else:
                    editor.setText(value)
        for button, checked in units:
            button.setChecked(checked)
        return False


class QuoteRevisionReasonDialog(Modal):
    release_on_close = True

    def __init__(self, parent, message, initial):
        super().__init__("سبب تعديل العرض", parent, size="small")
        self.value = None
        self.body.addWidget(QLabel(message, wordWrap=True))
        self.reason = QLineEdit(initial)
        self.body.addWidget(field("السبب — إلزامي", self.reason))
        self.add_footer("متابعة الحفظ", self.apply_reason)
        self.reason.setFocus()

    def apply_reason(self):
        from morv.core.rfq import text
        try:
            value = text(self.reason.text(), "سبب تعديل العرض", required=True)
            if len(value) < 3:
                raise RfqError("اكتب سببًا من ثلاثة أحرف على الأقل")
        except RfqError as error:
            self.notice.show_message(str(error))
            return
        self.value = value
        self.accept()


class QuoteDialog(DocumentDraftDialog):
    def __init__(self, session, request_id=None, quote_id=None, parent=None, *, advisory=False):
        self.advisory = advisory and request_id is None
        from morv.core.rfq import QuoteTerms
        super().__init__("عرض أسعار المورد", parent, prioritize_form=True)
        self.session, self.saved = session, None
        self.key = uuid.uuid4().hex
        self.original = rfq.get_quote(session.con, session.user, quote_id) if quote_id else None
        self.request = rfq.get_request(session.con, session.user, request_id,
            revision_id=self.original['rfq_revision_id'] if self.original else None) if request_id is not None else None
        self.terms = self.original['terms'] if self.original else QuoteTerms()
        self.lines = list(self.original['lines']) if self.original else []
        self.editing = None
        self.offer_id = None
        self.selected_item = None
        self.item_names = {}
        self.original_balances = {}
        self.reconfirmed = set()
        self.confirmed_updates = None
        try:
            rate = int(settings.get(session.con, "tax.rate", ""))
            self.default_tax_rate = rate if 0 <= rate <= 10000 else None
        except ValueError:
            self.default_tax_rate = None
        if self.request is None:
            from morv.infra import supplier_offers
            if self.original:
                self.offer_id = self.original_identity(quote_id)
                detail = supplier_offers.get_offer(session.con,session.user,self.offer_id,revision_id=quote_id)
                self.item_names = {ln.offered_item_id:row['item']['name'] for ln,row in zip(self.lines,detail['line_details'],strict=True)}
                self.original_balances = {self.line_identity(ln):(ln.available_qty,row['balance'],ln.quantity_known)
                    for ln,row in zip(self.lines,detail['line_details'],strict=True)}
            self.supplier_id = self.original['supplier_id'] if self.original else None
            self.supplier = PartySearch(self,label='المورد',
                lookup=lambda q,limit:suppliers.search(session.con,q,limit=limit),pick=self.pick_supplier,
                new=self._register_supplier,can_new=lambda:self.session.can("suppliers.manage")
                and self.session.can("purchases.rfq.manage"))
            if self.original:
                self.supplier.commit_text(suppliers.get(session.con,self.supplier_id).name)
                self.supplier.setEnabled(False)
            candidates = [True]
        else:
            quoted = {row[1] for row in rfq.list_quotes(session.con, session.user, self.request['revision_id'])}
            candidates = self.request['supplier_ids'] if self.original else [
                sid for sid in self.request['supplier_ids'] if sid not in quoted]
            self.supplier = _combo([(sid, suppliers.get(session.con, sid).name) for sid in candidates])
            if self.original:
                self.supplier.setCurrentIndex(self.supplier.findData(self.original['supplier_id']))
                self.supplier.setEnabled(False)
        self.reference = QLineEdit(self.original['reference'] if self.original else "")
        self.issued = DateEdit()
        self.expires = DateEdit(allow_future=True)
        self.issued.setText(self.original['issued'] if self.original else date.today().isoformat())
        self.expires.setText(self.original['expires'] if self.original else self.request['expires'] if self.request else (date.today()+timedelta(days=14)).isoformat())
        self.price_mode = _combo([('unknown', 'غير محدد'), ('none', 'دون ضريبة'),
                                  ('exclusive', 'الأسعار غير شاملة'), ('inclusive', 'الأسعار شاملة')])
        self.price_mode.setCurrentIndex(self.price_mode.findData(self.terms.price_mode))
        self.draft_fields([("المورد", self.supplier), ("تاريخ العرض", self.issued),
                           ("الصلاحية", self.expires),("أساس الضريبة", self.price_mode)])
        self.reason = QLineEdit(self)
        self.reason.setVisible(bool(self.original))
        from morv.ui.rfq_fields import term_fields
        self.term_editors, term_entries = term_fields(self.terms)
        entries = [("رقم عرض المورد", self.reference)]
        if self.original:
            if self.request is None:
                self.reason.setToolTip("اختياري قبل الاعتماد، وإلزامي عند وجود اعتماد سابق أو إعادة إصدار عرض مسحوب")
            entries.append(("سبب تعديل العرض — عند الحاجة" if self.request is None else "سبب تعديل العرض", self.reason))
        if self.request is None:
            self.independence = QLineEdit(detail['independence_reference'] or '' if self.original else '')
            self.independence.setEnabled(self.original is None)
            self.independence.setToolTip('مرجع يؤكد أن هذه الكميات مستقلة عن عروض المورد الأخرى؛ لا تملأه بالتخمين')
            if not self.advisory:
                entries.append(('دليل استقلال الكميات — إن وُجد', self.independence))
            else:
                self.independence.setParent(self)
                self.independence.hide()
        entries.extend(term_entries)
        self.bulk_deduction = None
        if self.request is None:
            self.bulk_deduction = _combo([(None,'لا تغيير'),(True,'قابلة للخصم'),(False,'غير قابلة للخصم')])
            entries.append(('تأكيد قابلية الخصم لجميع الأصناف المسجلة', self.bulk_deduction))
        self.order_tiers_button = icon_button("شرائح خصم السلة", "fa6-percent")
        self.order_tiers_button.clicked.connect(self.edit_order_tiers)
        entries.append(("الخصومات المشروطة", self.order_tiers_button))
        financial = {'freight_amount', 'invoice_discount', 'payment_method', 'payment_days',
                     'invoice_discount_kind'}
        financial_editors = {self.term_editors[name][0] for name in financial}
        if self.bulk_deduction is not None:
            financial_editors.add(self.bulk_deduction)
        if self.advisory:
            basic = {self.reference, self.term_editors['invoice_discount'][0],
                     self.term_editors['invoice_discount_kind'][0], self.term_editors['freight_amount'][0]}
            self.draft_fields([entry for entry in entries if entry[1] in basic])
            entries = [entry for entry in entries if entry[1] not in basic]
        financial_entries = [entry for entry in entries if entry[1] in financial_editors]
        other_entries = [entry for entry in entries if entry[1] not in financial_editors]
        self.terms_dialog = QuoteOptionsDialog("شروط العرض", [
            ("الشروط المالية", financial_entries), ("التوريد والشروط الإضافية", other_entries)], self,
            collapse_extra=self.request is None)
        self.terms_button = icon_button('شروط إضافية' if self.advisory else 'شروط العرض', 'fa6-truck')
        self.terms_button.clicked.connect(self.edit_terms)
        self.terms_summary = QLabel()
        self.terms_summary.setWordWrap(True)
        row = action_row(self.terms_button)
        row.insertWidget(1, self.terms_summary, 1)
        self.form.addLayout(row)
        self.tax_row = row
        self.line_tiers = ()
        self.line_tier_mode = 'all_units'
        self.offered_item_id = None
        if self.request is not None:
            self.request_line = _combo([(ln['id'], ln['item_snapshot']['name']) for ln in self.request['lines']])
        else:
            self.item_search = ItemSearch(self,lambda: item_kinds.STOCKED,on_pick=self.pick_item)
            self.request_line = self.item_search
            self.item_search.textEdited.connect(self.clear_item_selection)
            QShortcut(QKeySequence('Alt+A'), self, activated=self.item_search.setFocus)
        self.lot_key = QLineEdit()
        self.lot_key.setPlaceholderText("هوية الدفعة — تلقائية إن تركت فارغة")
        self.qty = int_edit()
        self.price = ltr_edit(submit=True)
        self.price.setToolTip("اترك السعر فارغًا إذا لم يقدمه المورد")
        self.dot = ltr_edit("WWYY",submit=True)
        self.pin_entry([("الصنف المطلوب" if self.request else "الصنف المعروض", self.request_line),
                           ("الكمية المتاحة" if self.request else "الكمية", self.qty),
                           ("سعر الوحدة", self.price), ("DOT", self.dot)], column_weights=(4,1,2,1))
        self.line_discount = ltr_edit()
        self.discount_kind = _combo([('amount','مبلغ'),('percent','نسبة %')])
        self.tax_rate = ltr_edit("النسبة %")
        if self.request is None:
            self.tax_rate.setReadOnly(True)
            self.tax_rate.setToolTip('النسبة من إعدادات البرنامج؛ تُحفظ النسبة التاريخية مع إصدار العرض')
        self.deductible = _combo([(None,'غير محدد'),(True,'قابلة للخصم'),(False,'غير قابلة للخصم')])
        self.conformity = _combo([('unknown','لم تؤكد المطابقة'),('match','مطابق'),('different','مختلف')])
        self.freight_share = ltr_edit("للشحن اليدوي فقط")
        self.line_notes = QLineEdit()
        self.offered_item = ItemSearch(self, lambda: item_kinds.STOCKED, on_pick=self.pick_alternative)
        self.line_tiers_button = icon_button("أسعار حسب الكمية", "fa6-percent")
        self.line_tiers_button.setToolTip('اختياري: عندما يتغير سعر الوحدة عند شراء كمية أكبر.')
        self.line_tiers_button.clicked.connect(self.edit_line_tiers)
        detail_entries = [('هوية الدفعة', self.lot_key),
            ('الخصم', self.line_discount),('نوع الخصم', self.discount_kind),
            ('المطابقة', self.conformity),('نصيب الشحن اليدوي', self.freight_share),
            ('ملاحظات', self.line_notes),('صنف بديل اختياري',self.offered_item),
            ('أسعار الكميات',self.line_tiers_button)]
        self.details_dialog = QuoteOptionsDialog("تفاصيل الضريبة والخصم" if self.request else "خيارات الصنف", [
            ("الخصم", detail_entries[1:3]),
            ("تفاصيل إضافية", [detail_entries[0], *detail_entries[3:]] if self.request else detail_entries[3:])], self)
        if self.request is None:
            self.lot_key.setParent(self.details_dialog)
            self.lot_key.hide()
        self.tax_fields = AdaptiveFields([field('نسبة الضريبة %', self.tax_rate),
                                          field('قابلية خصم الضريبة', self.deductible)], max_columns=2)
        self.details_dialog.body.insertWidget(0, self.tax_fields)
        self.details_dialog.editors.extend((self.tax_rate, self.deductible))
        self.sync_tax_fields()
        self.details_button = icon_button("تفاصيل الضريبة والخصم" if self.request else "خيارات الصنف المحدد", "fa6-percent")
        self.details_button.clicked.connect(self.edit_details if self.request else self.open_line_options)
        self.line_actions.addWidget(self.details_button, 0, Qt.AlignmentFlag.AlignLeading)
        self.remove_button = icon_button("حذف المحدد", "fa6-trash-can")
        self.remove_button.clicked.connect(self.remove_line)
        self.remove_button.setVisible(self.request is not None)
        self.line_actions.addWidget(self.remove_button,0, Qt.AlignmentFlag.AlignLeading)
        self.import_button = icon_button("استيراد من Excel", "fa6-boxes-stacked")
        self.import_button.clicked.connect(self.import_excel)
        self.import_button.setEnabled(session.can('purchases.rfq.quotes') and bool(candidates))
        self.import_button.setVisible(self.request is not None)
        self.line_actions.addWidget(self.import_button,0, Qt.AlignmentFlag.AlignLeading)
        self.reuse_button = icon_button("استدعاء أصناف", "fa6-boxes-stacked")
        self.reuse_button.clicked.connect(self.reuse_offer_items)
        self.reuse_button.setVisible(self.request is None and self.original is None)
        self.reuse_button.setEnabled(session.can('purchases.rfq.view') and session.can('purchases.rfq.quotes'))
        self.line_actions.addWidget(self.reuse_button, 0, Qt.AlignmentFlag.AlignLeading)
        if self.request is not None:
            self.line_actions.removeWidget(self.remove_button)
            self.line_actions.removeWidget(self.import_button)
            self.lines_layout.addLayout(action_row(self.remove_button, self.import_button))
        self.line_actions.addStretch(1)
        columns = [('الصنف', lambda r:r[0]),('الكمية',lambda r:r[1]),
                   ('السعر',lambda r:r[2]),('DOT',lambda r:r[3])]
        self.line_editor = None
        if self.request is None:
            self.add_draft_table(columns, remove_row=self.remove_line,
                                 model_factory=lambda cols:QuoteDraftModel(self,cols))
            self.line_editor = QuoteDraftEditor(self.line_table,consume_return=True)
            self.line_table.setItemDelegate(self.line_editor)
            self.line_table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked |
                                            QAbstractItemView.EditTrigger.EditKeyPressed)
            self.line_table.setToolTip('انقر مرتين على الكمية أو السعر للتعديل؛ زر الفأرة الأيمن لخيارات الصنف')
            self.line_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            self.line_table.customContextMenuRequested.connect(self.line_menu)
            self.line_table.selectionModel().currentChanged.connect(self.sync_details_action)
            self.line_table.doubleClicked.connect(self.table_edit_line)
            self.sync_details_action()
        else:
            self.add_draft_table(columns)
            self.line_table.doubleClicked.connect(self.edit_line)
        self.preview_button.hide()
        self.add_footer("حفظ العرض" if self.request is None else "حفظ إصدار العرض", self.save).setEnabled(session.can('purchases.rfq.quotes') and bool(candidates))
        if not candidates:
            self.notice.show_message('لكل مورد مدعو عرض مسجل؛ اختر العرض الموجود من قائمة الإصدارات لتعديله')
        self.price.returnPressed.connect(self.add_line)
        self.dot.returnPressed.connect(self.add_line)
        if self.request is not None:
            self.request_line.currentIndexChanged.connect(self.suggest_qty)
        self.add_button.setText("إضافة")
        self.summary_labels = self.add_totals(['الإجمالي قبل الخصومات','الخصومات','الشحن',
            'الإجمالي قبل الضريبة','ضريبة القيمة المضافة',
            'الإجمالي المستحق للمورد' if self.request is None else 'الإجمالي شامل الضريبة'],
            strong_last=self.request is None)
        self._price_timer = QTimer(self, singleShot=True, interval=0)
        self._price_timer.timeout.connect(self.review)
        for editor, kind in self.term_editors.values():
            signal = editor.currentIndexChanged if kind=='combo' else editor.textChanged
            signal.connect(self.schedule_price)
        self.price_mode.currentIndexChanged.connect(self.sync_tax_fields)
        self.price_mode.currentIndexChanged.connect(self.schedule_price)
        self.update_terms_summary()
        self.suggest_qty()
        self.refresh_lines()
        for button in self.findChildren(QPushButton):
            space_button_icon(button)

    def sync_tax_fields(self, *_args):
        taxable = self.price_mode.currentData() in ('inclusive', 'exclusive')
        if self.request is None:
            self.tax_fields.setVisible(self.price_mode.currentData() != 'none')
            self.bulk_deduction.setEnabled(taxable)
            self.tax_rate.setPlaceholderText(fmt(self.default_tax_rate) if self.default_tax_rate is not None
                                             else 'النسبة غير محددة في الإعدادات')
            if taxable:
                self.lines = [self.with_default_tax(line) for line in self.lines]
            return
        inline = self.tax_row.indexOf(self.tax_fields) >= 0
        if taxable == inline:
            return
        tax_editors = (self.tax_rate, self.deductible)
        if taxable:
            self.details_dialog.body.removeWidget(self.tax_fields)
            self.tax_row.insertWidget(2, self.tax_fields, 2)
            for editor in tax_editors:
                self.details_dialog.editors.remove(editor)
        else:
            self.tax_row.removeWidget(self.tax_fields)
            self.details_dialog.body.insertWidget(0, self.tax_fields)
            self.details_dialog.editors.extend(tax_editors)
        self.tax_fields.show()
        self._form_fit.start()

    def edit_terms(self):
        previous = self.terms
        if not self.terms_dialog.edit():
            self.terms = previous
        elif self.bulk_deduction is not None and self.price_mode.currentData() in ('inclusive','exclusive'):
            value = self.bulk_deduction.currentData()
            if value is not None:
                self.lines = [replace(line,deductible=value) for line in self.lines]
                self.bulk_deduction.setCurrentIndex(0)
        self.update_terms_summary()
        self.schedule_price()

    def with_default_tax(self, line):
        if (self.request is None and self.price_mode.currentData() in ('inclusive','exclusive')
                and line.tax_rate_bp is None and self.default_tax_rate is not None):
            return replace(line,tax_rate_bp=self.default_tax_rate)
        return line

    @staticmethod
    def line_identity(line):
        return line.lot_key,line.offered_item_id,line.dot_key()

    def sync_details_action(self, *_args):
        if self.request is None and hasattr(self,'details_button'):
            current = hasattr(self,'line_table') and self.line_table.currentIndex().isValid()
            self.details_button.setVisible(self.selected_item is not None or self.editing is not None or current)

    def table_edit_line(self, index):
        if index.column() not in (0,3):
            return
        if self.has_pending_line():
            self.notice.show_message('أضف السطر الجاري أو طبّق تعديله أولًا')
            return
        self.edit_line(index)

    def open_line_options(self):
        if self.line_editor is not None:
            self.line_editor.finish()
        if self.has_pending_line():
            self.edit_details()
            return
        index = self.line_table.currentIndex()
        if index.isValid():
            self.edit_line(index)
            if self.edit_details():
                self.add_line()
            else:
                self.reset_line_entry()
                self.refresh_lines()

    def line_menu(self, point):
        index = self.line_table.indexAt(point)
        if not index.isValid() or not self.session.can('purchases.rfq.quotes'):
            return
        self.line_editor.finish()
        if self.has_pending_line():
            self.notice.show_message('أضف السطر الجاري أو طبّق تعديله أولًا')
            return
        self.line_table.setCurrentIndex(index)
        line = self.lines[index.row()]
        menu = QMenu(self.line_table)
        details = menu.addAction('خيارات الصنف')
        confirm = menu.addAction('تأكيد الكمية الحالية') if not self.advisory and self.line_identity(line) in self.original_balances else None
        try:
            chosen = menu.exec(self.line_table.viewport().mapToGlobal(point))
        finally:
            menu.deleteLater()
        if chosen is details:
            self.open_line_options()
        elif confirm is not None and chosen is confirm:
            self.reconfirmed.add(self.line_identity(line))
            self.notice.show_message('سيُطلب تأكيد الكمية مع المورد عند حفظ العرض')

    def availability_updates(self):
        if self.advisory:
            return ()
        updates = []
        for line in self.lines:
            identity = self.line_identity(line)
            old = self.original_balances.get(identity)
            if old is not None and line.quantity_known and (
                    line.available_qty != old[0] or not old[2] or identity in self.reconfirmed):
                updates.append((old[1]['lot_id'],old[1]['token'],line.available_qty))
        return tuple(sorted(updates))

    def update_terms_summary(self):
        values = []
        for name, caption in (('freight_amount', 'شحن'), ('invoice_discount', 'خصم'),
                              ('payment_method', 'الدفع'), ('payment_days', 'أجل'),
                              ('warranty', 'ضمان')):
            if self.advisory and name in ('freight_amount','invoice_discount'):
                continue
            value = self.term_editors[name][0].text().strip()
            if value and value not in ('0', '0.00'):
                if name == 'freight_amount':
                    value = ltr(value) + ' ج.م'
                elif name == 'invoice_discount':
                    suffix = ' %' if self.term_editors['invoice_discount_kind'][0].currentData() == 'percent' else ' ج.م'
                    value = ltr(value) + suffix
                elif name == 'payment_days':
                    value = ltr(value) + ' يوم'
                values.append(f'{caption}: {value}')
        text = ' · '.join(values)
        self.terms_summary.setToolTip(text)
        self.terms_summary.setText(text or ('شروط التوريد والدفع — اختياري' if self.advisory else
                                           'خصومات وشحن وشروط التوريد — اختياري'))

    def edit_details(self):
        previous = self.line_tiers, self.line_tier_mode, self.offered_item_id, dict(self.item_names)
        placeholder = self.offered_item.placeholderText()
        if not self.details_dialog.edit():
            self.line_tiers, self.line_tier_mode, self.offered_item_id, self.item_names = previous
            self.offered_item.setPlaceholderText(placeholder)
            return False
        return True

    def pick_alternative(self, item_id, _kind, name):
        self.item_names[item_id] = name
        self.offered_item_id = item_id
        self.offered_item.setPlaceholderText(name)
        self.offered_item.clear()
        self.conformity.setCurrentIndex(self.conformity.findData('different'))

    def clear_item_selection(self, _text):
        self.selected_item = None
        self.offered_item_id = None
        self.sync_details_action()


    def original_identity(self, quote_id):
        from morv.infra import supplier_offers
        return supplier_offers.identity_for_revision(self.session.con,self.session.user,quote_id)

    def pick_supplier(self, row):
        self.supplier_id = row[0]
        self.supplier.commit_text(row[1])

    def _register_supplier(self, query):
        if self.request is not None or self.original is not None or not self.session.can("purchases.rfq.manage"):
            return
        row = create_party_from_search(self.session, query, self, kind="supplier")
        if row is not None:
            self.pick_supplier(row)

    def pick_item(self, item_id, _kind, name):
        self.selected_item = item_id
        self.offered_item_id = None
        self.item_names[item_id] = name
        with QSignalBlocker(self.item_search):
            self.item_search.setText(name)
        self.item_search.close_results()
        self.qty.setFocus()
        self.sync_details_action()

    def reuse_offer_items(self):
        if self.request is not None or self.original is not None:
            return
        if self.has_pending_line():
            self.notice.show_message("أضف السطر الجاري أو طبّق تعديله أولًا")
            return
        from morv.core.rfq import QuoteLine
        from morv.ui.rfq_reuse_dialog import ReuseOfferItemsDialog
        existing = {line.offered_item_id for line in self.lines}
        dialog = ReuseOfferItemsDialog(self.session, existing, self)
        if not dialog.exec():
            return
        try:
            additions = [self.with_default_tax(QuoteLine(None, uuid.uuid4().hex, qty if qty is not None else 0,
                                                             offered_item_id=iid, quantity_known=qty is not None))
                         for iid, _, qty in dialog.result_items]
            for line in additions:
                line.validate()
        except RfqError as error:
            self.notice.show_message(str(error))
            return
        self.item_names.update({iid: name for iid, name, _ in dialog.result_items})
        self.lines.extend(additions)
        self.refresh_lines()
        self.notice.show_message(f"تم استدعاء {len(additions)} أصناف؛ راجع الكميات والأسعار قبل الحفظ", "success")

    def import_excel(self):
        from morv.core.money import fmt
        path, _ = QFileDialog.getOpenFileName(self, "استيراد عرض من قالب Excel", "", "Excel (*.xlsx)")
        if not path:
            return
        try:
            data = rfq_excel.read_quote(self.session.con, self.session.user, self.request['request_id'], path)
        except RfqError as error:
            self.notice.show_message(str(error))
            return
        head = data.header
        if head['reference']:
            self.reference.setText(head['reference'])
        if head['price_mode']:
            self.price_mode.setCurrentIndex(self.price_mode.findData(head['price_mode']))
        for name, key in (('freight_amount', 'freight'), ('payment_days', 'payment_days'),
                          ('lead_days', 'lead_days'), ('warranty', 'warranty')):
            if head[key] not in (None, ''):
                self.term_editors[name][0].setText(fmt(head[key]) if key == 'freight' else str(head[key]))
        self.lines, self.editing = list(data.lines), None
        self.refresh_lines()
        self.notice.show_message(f"تم استيراد {len(data.lines)} أسطر و{data.skipped} غير مقدمة؛ "
                                 "راجعها ثم احفظ — لم يُحفظ شيء بعد", "success")

    def schedule_price(self, *_args):
        if hasattr(self,'_price_timer'):
            self._price_timer.start()

    def _add_row(self, item_id, _kind, name):
        if self.request is None:
            self.pick_item(item_id,_kind,name)
        self.offered_item_id = item_id
        self.offered_item.setPlaceholderText(name)
        self.conformity.setCurrentIndex(self.conformity.findData('different'))

    def edit_order_tiers(self):
        dialog = TierDialog(self.terms.order_tiers, quantity=False, mode=self.terms.tier_basis, parent=self)
        if dialog.exec():
            self.terms = replace(self.terms, order_tiers=tuple(dialog.tiers), tier_basis=dialog.mode.currentData())
            self.schedule_price()

    def edit_line_tiers(self):
        dialog = TierDialog(self.line_tiers, quantity=True, mode=self.line_tier_mode, parent=self)
        if dialog.exec():
            self.line_tiers = tuple(dialog.tiers)
            self.line_tier_mode = dialog.mode.currentData()

    def suggest_qty(self):
        if self.request is None:
            self.qty.setText('1')
            return
        line = next((ln for ln in self.request['lines'] if ln['id'] == self.request_line.currentData()), None)
        if line:
            self.qty.setText(str(line['qty']))

    def read_terms(self):
        from morv.ui.rfq_fields import read_terms
        return read_terms(self.terms, self.price_mode.currentData(), self.term_editors)

    def add_line(self):
        from morv.core.money import parse_money
        from morv.core.rfq import Discount, QuoteLine
        try:
            original = self.lines[self.editing] if self.editing is not None else QuoteLine(
                self.request_line.currentData() if self.request else None, self.lot_key.text().strip() or uuid.uuid4().hex, 0)
            line = replace(original, request_line_id=self.request_line.currentData() if self.request else None,
                lot_key=self.lot_key.text().strip() or original.lot_key, available_qty=whole_number(self.qty.text()) if self.qty.text().strip() or original.quantity_known else 0,
                quantity_known=original.quantity_known or bool(self.qty.text().strip()),
                unit_price=parse_money(self.price.text()) if self.price.text().strip() else None,
                offered_item_id=self.offered_item_id or (self.selected_item if self.request is None else None), tiers=tuple(self.line_tiers), tier_mode=self.line_tier_mode,
                dot=self.dot.text().strip() or None, discount=Discount(self.discount_kind.currentData(),
                parse_money(self.line_discount.text() or '0')), tax_rate_bp=parse_money(self.tax_rate.text())
                if self.tax_rate.text().strip() else None, deductible=self.deductible.currentData(),
                conformity=self.conformity.currentData(), freight_share=parse_money(self.freight_share.text())
                if self.freight_share.text().strip() else None, notes=self.line_notes.text())
            line = self.with_default_tax(line)
            line.validate()
            if any((ln.request_line_id,ln.lot_key)==(line.request_line_id,line.lot_key)
                   for i, ln in enumerate(self.lines) if i != self.editing):
                raise RfqError("هوية دفعة مكررة؛ عدّل السطر الموجود")
        except (RfqError, ValueError) as error:
            self.notice.show_message(str(error))
            return
        if self.editing is None:
            self.lines.append(line)
        else:
            self.lines[self.editing] = line
        self.reset_line_entry()
        self.refresh_lines()
        if self.request is None:
            self.item_search.setFocus()
        else:
            self.price.setFocus()

    def reset_line_entry(self):
        self.editing = None
        self.line_tiers = ()
        self.line_tier_mode = 'all_units'
        self.offered_item_id = None
        self.offered_item.setPlaceholderText("صنف بديل اختياري")
        self.lot_key.clear()
        self.price.clear()
        self.dot.clear()
        self.line_discount.clear()
        self.tax_rate.clear()
        self.freight_share.clear()
        self.line_notes.clear()
        self.discount_kind.setCurrentIndex(0)
        self.deductible.setCurrentIndex(0)
        self.conformity.setCurrentIndex(0)
        if self.request is None:
            self.selected_item = None
            self.request_line.clear()
        elif self.request_line.currentIndex() + 1 < self.request_line.count():
            self.request_line.setCurrentIndex(self.request_line.currentIndex() + 1)
        self.suggest_qty()
        self.sync_details_action()

    def edit_line(self, index):
        from morv.core.money import fmt
        self.editing = index.row()
        self.add_button.setText("تطبيق التعديل")
        ln = self.lines[self.editing]
        self.line_tiers, self.line_tier_mode = ln.tiers, ln.tier_mode
        self.offered_item_id = ln.offered_item_id
        if self.request is None:
            self.pick_item(ln.offered_item_id,None,self.item_names[ln.offered_item_id])
        else:
            self.request_line.setCurrentIndex(self.request_line.findData(ln.request_line_id))
        self.qty.setText(str(ln.available_qty) if ln.quantity_known else '')
        self.lot_key.setText(ln.lot_key)
        self.price.setText('' if ln.unit_price is None else fmt(ln.unit_price))
        self.dot.setText(ln.dot or '')
        self.line_discount.setText(fmt(ln.discount.value))
        self.discount_kind.setCurrentIndex(self.discount_kind.findData(ln.discount.kind))
        self.tax_rate.setText('' if ln.tax_rate_bp is None else fmt(ln.tax_rate_bp))
        self.deductible.setCurrentIndex(self.deductible.findData(ln.deductible))
        self.conformity.setCurrentIndex(self.conformity.findData(ln.conformity))
        self.freight_share.setText('' if ln.freight_share is None else fmt(ln.freight_share))
        self.line_notes.setText(ln.notes)
        self.price.setFocus()
        self.price.selectAll()
        self.sync_details_action()

    def remove_line(self):
        if self.line_editor is not None:
            self.line_editor.finish()
        index = self.line_table.currentIndex()
        if index.isValid():
            row = index.row()
            self.lines.pop(row)
            if self.editing == row:
                self.reset_line_entry()
            elif self.editing is not None and self.editing > row:
                self.editing -= 1
            self.refresh_lines()

    def refresh_lines(self):
        from morv.core.money import fmt
        self.add_button.setText("إضافة" if self.editing is None else "تطبيق التعديل")
        names = {ln['id']:ln['item_snapshot']['name'] for ln in self.request['lines']} if self.request else self.item_names
        self.line_model.reset_rows([(names[ln.request_line_id if self.request else ln.offered_item_id],(str(ln.available_qty) if ln.quantity_known else 'غير محددة'),
                                    fmt(ln.unit_price) if ln.unit_price is not None else 'غير مقدم', ln.dot or 'غير محدد')
                                   for ln in self.lines])
        self.columns.schedule()
        self.summary.setText(f"{len(self.lines)} أسطر · عرض تجاري بلا قيد محاسبي")
        self.sync_details_action()
        self.schedule_price()

    def missing_tax_fields(self):
        names = ({ln['id']: ln['item_snapshot']['name'] for ln in self.request['lines']}
                 if self.request else self.item_names)
        missing = []
        for index, line in enumerate(self.lines, 1):
            if not line.available_qty:
                continue
            fields = []
            if line.tax_rate_bp is None:
                fields.append('نسبة الضريبة')
            if line.deductible is None:
                fields.append('قابلية خصم الضريبة')
            if fields:
                item_id = line.request_line_id if self.request else line.offered_item_id
                name = names.get(item_id, '')
                missing.append(f'السطر {ltr(str(index))} {name}: مطلوب ' + ' و'.join(fields))
        return missing

    def review(self):
        from morv.infra.rfq_pricing import price_basket, quote_amounts
        from morv.core.money import fmt
        self.summary.setToolTip('')
        try:
            if any(ln.unit_price is None for ln in self.lines):
                raise RfqError("سعر غير مقدم؛ لا يعامل كصفر")
            terms = self.read_terms()
            if self.request is not None and terms.price_mode in ('inclusive', 'exclusive'):
                missing = self.missing_tax_fields()
                if missing:
                    self.summary.setToolTip('\n'.join(missing))
                    extra = f' (+{ltr(str(len(missing) - 1))})' if len(missing) > 1 else ''
                    raise RfqError(missing[0] + extra + '\nانقر مرتين على السطر وأكمل بيانات الضريبة ثم طبّق التعديل.')
            if self.request is None and terms.price_mode in ('inclusive','exclusive') and any(
                    ln.available_qty and ln.tax_rate_bp is None for ln in self.lines):
                raise RfqError('نسبة الضريبة غير محددة؛ راجع إعدادات البرنامج ثم أعد فتح العرض')
            calculate = quote_amounts if self.request is None else price_basket
            result = calculate(tuple(self.lines), terms, tuple(ln.available_qty for ln in self.lines))
        except ValueError as error:
            self.totals.hide()
            self.summary.setText("الحساب غير مكتمل: " + str(error))
            return
        if terms.unmodeled_conditions.strip():
            self.totals.hide()
            self.summary.setText("الحساب غير مكتمل: توجد شروط تحتاج مراجعة منفصلة")
            return
        values = (result.gross,result.discounts,result.freight,result.before_tax,result.tax,result.payable)
        for index,(label,value) in enumerate(zip(self.summary_labels,values,strict=True)):
            label.setText(ltr(fmt(value))+" ج.م" if self.request is None else fmt(value))
            if self.request is None:
                show = index in (0,5) or value != 0
                if index==3 and result.before_tax==result.gross and not result.discounts and not result.freight:
                    show = False
                label.parentWidget().setVisible(show)
        self.totals.show()
        supplied = {}
        for line in self.lines:
            supplied[line.request_line_id] = supplied.get(line.request_line_id,0)+line.available_qty
        partial = bool(self.request) and any(supplied.get(line['id'],0)<line['qty'] for line in self.request['lines'])
        messages = []
        if partial:
            messages.append('عرض جزئي — إجمالي الأسطر المعروضة فقط')
        if self.request is None:
            messages.append('ملخص العرض')
        if result.economic is None:
            self.summary.setToolTip('المستحق محسوب؛ أكد قابلية خصم الضريبة لحساب التكلفة الاقتصادية.')
        else:
            messages.append(f"التكلفة الاقتصادية: {ltr(fmt(result.economic))} ج.م")
        if terms.price_mode == 'inclusive':
            messages.append('الأسعار المدخلة شاملة الضريبة')
        self.summary.setText('\n'.join([*messages, *result.warnings]))

    def has_pending_line(self):
        requested = next(ln['qty'] for ln in self.request['lines'] if ln['id']==self.request_line.currentData()) if self.request else 1
        return bool(self.editing is not None or self.line_tiers or self.offered_item_id is not None or self.selected_item is not None or
                    self.conformity.currentData()!='unknown' or self.deductible.currentData() is not None or
                    self.qty.text().strip()!=str(requested) or any(editor.text().strip() for editor in (
                    self.price,self.dot,self.lot_key,self.line_discount,self.tax_rate,self.freight_share,self.line_notes)))

    def save(self):
        if self.line_editor is not None:
            self.line_editor.finish()
            if self.line_model.has_invalid():
                self.notice.show_message('صحح الخلايا غير الصالحة قبل حفظ العرض')
                return
        if self.has_pending_line():
            self.notice.show_message("اضغط تطبيق التعديل أولًا، ثم احفظ العرض" if self.editing is not None
                                     else "أضف السطر الجاري أولًا ثم احفظ العرض")
            return
        try:
            if self.request is None and (self.supplier_id is None or self.supplier.pending):
                raise RfqError('اختر المورد من نتائج البحث قبل الحفظ')
            updates = self.availability_updates()
            if updates and updates != self.confirmed_updates:
                if not ask(self,'تأكيد الكميات الجديدة',
                    f'تغيرت أو أُعيد تأكيد كميات {len(updates)} دفعات. '
                    'هل أكد المورد أن الكميات المدخلة متاحة الآن خارج الكميات المعتمدة والمستلمة؟ '
                    'يتأثر الرصيد المشترك لعروض المورد لنفس الصنف، ولا تتغير الاعتمادات أو الفواتير السابقة.'):
                    return
                self.confirmed_updates = updates
            self.saved = rfq.save_quote(self.session.con, self.session.user, request_key=self.key,
                rfq_revision_id=self.request['revision_id'] if self.request else None,
                supplier_id=self.supplier.currentData() if self.request else self.supplier_id,
                offer_id=self.offer_id,
                independence_reference=(self.independence.text().strip() or None) if self.request is None else None,
                reference=self.reference.text(), issued=self.issued.text(), expires=self.expires.text(),
                terms=self.read_terms(), lines=tuple(self.lines),
                expected_quote=self.original['id'] if self.original else None, reason=self.reason.text(),
                availability_updates=updates)
        except rfq.QuoteRevisionReasonRequired as error:
            dialog = QuoteRevisionReasonDialog(self, str(error), self.reason.text())
            if dialog.exec():
                self.reason.setText(dialog.value)
                self.save()
            return
        except ValueError as error:
            self.notice.show_message(str(error))
            return
        self.accept()


class TierDialog(DocumentDraftDialog):
    def __init__(self, tiers, *, quantity, mode, parent):
        super().__init__('أسعار حسب الكمية' if quantity else 'شرائح خصم السلة', parent)
        self.quantity = quantity
        self.tiers = list(tiers)
        self.editing = None
        self.minimum_qty = int_edit()
        self.minimum_value = ltr_edit()
        self.minimum_value.setParent(self)
        self.minimum_value.setVisible(not quantity)
        self.amount = ltr_edit()
        self.discount_kind = _combo([('amount','مبلغ'),('percent','نسبة %')])
        self.discount_kind.setParent(self)
        self.discount_kind.setVisible(not quantity)
        self.mode = _combo([('all_units','سعر لكل الوحدات عند بلوغ الحد'),('graduated','سعر للوحدات داخل الشريحة')]
                           if quantity else [('after_line_price','السعر بعد خصم السطر'),
                                             ('after_line_ex_vat','الصافي دون الضريبة بعد خصم السطر')])
        self.mode.setCurrentIndex(self.mode.findData(mode))
        self.draft_fields([('أسلوب الشرائح' if quantity else 'أساس حد الخصم', self.mode),
                           ('حد الكمية', self.minimum_qty),('سعر الوحدة' if quantity else 'قيمة الخصم', self.amount)])
        if not quantity:
            self.draft_fields([('حد قيمة السلة',self.minimum_value),('نوع الخصم',self.discount_kind)])
        self.line_actions.addWidget(self.add_button,0, Qt.AlignmentFlag.AlignLeading)
        remove = icon_button('حذف المحدد','fa6-trash-can')
        remove.clicked.connect(self.remove_line)
        self.line_actions.addWidget(remove)
        columns = [('من كمية',lambda r:r[0]),('سعر الوحدة',lambda r:r[1])] if quantity else [
            ('حد الكمية',lambda r:r[0]),('حد القيمة',lambda r:r[1]),('السعر / الخصم',lambda r:r[2])]
        self.add_draft_table(columns)
        self.line_table.doubleClicked.connect(self.edit_line)
        self.preview_button.hide()
        self.add_footer('حفظ الأسعار' if quantity else 'حفظ الشرائح', self.save)
        self.mode.currentIndexChanged.connect(self.review)
        self.refresh_lines()
        for button in self.findChildren(QPushButton):
            space_button_icon(button)

    def add_line(self):
        from morv.core.money import parse_money
        from morv.core.rfq import QuantityPrice, OrderDiscount, Discount
        try:
            qty, value = whole_number(self.minimum_qty.text()), parse_money(self.amount.text())
            tier = QuantityPrice(qty,value) if self.quantity else OrderDiscount(
                parse_money(self.minimum_value.text() or '0'),qty,Discount(self.discount_kind.currentData(),value))
            proposed = list(self.tiers)
            if self.editing is None:
                proposed.append(tier)
            else:
                proposed[self.editing] = tier
            self.validate_tiers(proposed)
        except ValueError as error:
            self.notice.show_message(str(error))
            return
        self.tiers = proposed
        self.editing = None
        self.minimum_qty.clear()
        self.minimum_value.clear()
        self.amount.clear()
        self.refresh_lines()
        self.minimum_qty.setFocus()

    def review(self):
        self.refresh_lines()

    def validate_tiers(self, tiers):
        from morv.core.rfq import QuoteTerms, QuoteLine
        if self.quantity:
            QuoteLine(1,'validation',0,tier_mode=self.mode.currentData(),tiers=tuple(tiers)).validate()
        else:
            QuoteTerms(order_tiers=tuple(tiers), tier_basis=self.mode.currentData()).validate()

    def edit_line(self, index):
        from morv.core.money import fmt
        self.editing = index.row()
        tier = self.tiers[self.editing]
        self.minimum_qty.setText(str(tier.minimum if self.quantity else tier.minimum_qty))
        self.amount.setText(fmt(tier.unit_price if self.quantity else tier.discount.value))
        if not self.quantity:
            self.minimum_value.setText(fmt(tier.minimum_value))
            self.discount_kind.setCurrentIndex(self.discount_kind.findData(tier.discount.kind))

    def remove_line(self):
        index = self.line_table.currentIndex()
        if index.isValid():
            self.tiers.pop(index.row())
            self.editing = None
            self.refresh_lines()

    def refresh_lines(self):
        from morv.core.money import fmt
        self.line_model.reset_rows([(str(t.minimum),fmt(t.unit_price)) if self.quantity else
            (str(t.minimum_qty),fmt(t.minimum_value),fmt(t.discount.value)+(' %' if t.discount.kind=='percent' else ''))
            for t in self.tiers])
        self.columns.schedule()
        if self.quantity:
            if self.mode.currentData() == 'all_units':
                self.summary.setText('مثال: السعر الأساسي 100 ج.م، ومن 10 وحدات 90 ج.م. '
                                     'عند شراء 12 وحدة يصبح سعر كل الوحدات 90 ج.م والإجمالي 1,080 ج.م.')
            else:
                self.summary.setText('مثال: السعر الأساسي 100 ج.م، ومن الوحدة العاشرة 90 ج.م. '
                                     'عند شراء 12 وحدة تحسب 9 × 100 و3 × 90، والإجمالي 1,170 ج.م.')
        else:
            self.summary.setText('الشرائح مرتبة؛ خصم السلة المؤهل يستبدل الأساسي ولا يتراكم معه.')

    def save(self):
        if self.editing is not None or self.minimum_qty.text().strip() or self.amount.text().strip():
            self.notice.show_message('أضف الشريحة الجارية أولًا')
            return
        try:
            self.validate_tiers(self.tiers)
        except ValueError as error:
            self.notice.show_message(str(error))
            return
        self.accept()
