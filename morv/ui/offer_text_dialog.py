"""Review pasted supplier text before appending validated lines to the offer draft."""
from dataclasses import dataclass, replace
import re
from uuid import uuid4

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPlainTextEdit, QVBoxLayout, QWidget

from morv.core import item_kinds
from morv.core.money import fmt, parse_money
from morv.core.offer_text import match_candidates, parse_offer_text
from morv.core.rfq import QuoteLine, QuoteTerms, RfqError, offer_content_key
from morv.core.text import ltr
from morv.infra import items
from morv.ui.adaptive_layout import AdaptiveFields
from morv.ui.document_table import DocumentTableDialog
from morv.ui.item_search import ItemSearch
from morv.ui.modal import ask
from morv.ui.table_model import TupleModel
from morv.ui.tokens import LAYOUT
from morv.ui.widgets import action_row, field, icon_button, int_edit, ltr_edit, muted, space_button_icon, whole_number


@dataclass
class ReviewRow:
    parsed: object
    candidate_count: int
    item: object
    price: str
    qty: str
    dot: str
    confirmed: bool
    excluded: bool = False
    duplicate: bool = False
    duplicate_confirmed: bool = False

    def status(self):
        if self.excluded:
            return 'عنوان المقاس' if self.parsed.status == 'context' else 'مستبعد'
        if self.duplicate:
            return 'مكرر — معتمد' if self.confirmed else 'سطر مكرر'
        if self.confirmed:
            return 'جاهز'
        if self.item is None:
            return 'مطابقات متعددة' if self.candidate_count > 1 else 'اختر الصنف'
        return 'راجع البيانات'

    def commercial_notes(self):
        notes = re.split(r'(?i)(?<!\w)(?:للتواصل|تليفون|موبايل|هاتف|واتساب|whatsapp|tel)(?!\w)',
                         self.parsed.notes, maxsplit=1)[0]
        return re.sub(r'(?<!\d)(?:(?:\+?20)?01[0125]\d{8}|(?:\+?966|0)5\d{8})(?!\d)',
                      '', notes).strip()

    def needs_price_review(self):
        return 'السعر متعدد أو مشروط، حدده يدويًا' in self.parsed.issues

    def line(self):
        if self.item is None:
            raise RfqError('اختر الصنف من القائمة')
        if not self.price.strip():
            raise RfqError('أدخل سعر الوحدة أو استبعد السطر')
        known = bool(self.qty.strip())
        result = QuoteLine(None, uuid4().hex, whole_number(self.qty) if known else 0,
                           unit_price=parse_money(self.price), offered_item_id=self.item.id,
                           dot=self.dot.strip() or None, notes=self.commercial_notes(), quantity_known=known)
        result.validate()
        return result


class OfferTextDialog(DocumentTableDialog):
    release_on_close = True

    def __init__(self, session, parent=None, *, existing=(), default_tax=None):
        super().__init__('لصق عرض مورد', parent)
        self.session = session
        self.default_tax = default_tax
        self.existing_keys = {self.line_key(line) for line in existing}
        self.result_items = ()
        self.result_conditions = ()
        self.source_text = ''
        self.hint = muted('الصق نص المورد كما هو. لن يُحفظ شيء قبل مراجعة العرض وحفظه.')
        self.body.addWidget(self.hint)
        self.source = QPlainTextEdit()
        self.source.setPlaceholderText('الصق رسالة عرض الأسعار هنا')
        self.source.setAccessibleName('نص عرض المورد')
        self.body.addWidget(self.source, 1)
        self.clipboard_button = icon_button('لصق النص', 'fa6-download')
        self.clipboard_button.clicked.connect(self.source.paste)
        self.analyze_button = icon_button('تحليل النص', 'fa6-magnifying-glass')
        self.analyze_button.clicked.connect(self.analyze)
        self.edit_text_button = icon_button('تعديل النص', 'fa6-pen')
        self.edit_text_button.clicked.connect(self.edit_text)
        self.paste_actions = QWidget()
        self.paste_actions.setLayout(action_row(self.clipboard_button, self.analyze_button))
        self.body.addWidget(self.paste_actions)
        self.review = QWidget()
        layout = QVBoxLayout(self.review)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(LAYOUT['document_spacing'])
        self.summary = muted('')
        self.details = QLabel()
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setWordWrap(True)
        toolbar = QHBoxLayout()
        toolbar.addWidget(self.summary)
        toolbar.addWidget(self.details, 1)
        toolbar.addWidget(self.edit_text_button)
        layout.addLayout(toolbar)
        self.model = TupleModel([
            ('النص الأصلي', lambda r: r.parsed.source),
            ('الصنف', lambda r: r.item.name if r.item else '—'),
            ('السعر', lambda r: ltr(r.price) if r.price else 'غير محدد'),
            ('الكمية', lambda r: ltr(r.qty) if r.qty else 'غير محددة'),
            ('الحالة', lambda r: r.status()),
        ])
        self.table = self.read_only_table(self.model, layout, {0: 4, 1: 4, 2: 2, 3: 2, 4: 2}, multiline_rows=True)
        self.quantity = int_edit('غير محددة')
        self.price = ltr_edit('سعر الوحدة')
        self.dot = ltr_edit('WWYY')
        self.item_search = ItemSearch(self, lambda: item_kinds.STOCKED, on_pick=self.pick_item, allow_new=False)
        self.item_search.setPlaceholderText('ابحث عن الصنف الصحيح')
        self.confirm_button = icon_button('اعتماد السطر', 'fa6-check')
        self.exclude_button = icon_button('استبعاد السطر', 'fa6-trash-can')
        self.confirm_button.clicked.connect(self.confirm_row)
        self.exclude_button.clicked.connect(self.exclude_row)
        layout.addWidget(AdaptiveFields([field('الصنف', self.item_search), field('السعر', self.price),
                                         field('الكمية (اختيارية)', self.quantity), field('DOT', self.dot),
                                         field('', self.confirm_button), field('', self.exclude_button)],
                                        minimum_width=0, max_columns=6, column_weights=(2, 1, 1, 1, 1, 1),
                                        fit_individual_columns=True))
        self.body.addWidget(self.review, 1)
        self.review.hide()
        self.apply_button = self.add_footer('إضافة إلى العرض', self.apply)
        self.apply_button.setAutoDefault(False)
        self.apply_button.setDefault(False)
        self.apply_button.setEnabled(False)
        for button in (self.clipboard_button, self.analyze_button, self.edit_text_button,
                       self.confirm_button, self.exclude_button):
            space_button_icon(button)
        self.table.selectionModel().currentRowChanged.connect(self.select_row)
        for control in (self.price, self.quantity, self.dot):
            control.textChanged.connect(self.edit_row)
        self.source.textChanged.connect(lambda: self.analyze_button.setEnabled(bool(self.source.toPlainText().strip())))
        self.analyze_button.setEnabled(False)

    def analyze(self):
        if not self.session.can('purchases.rfq.quotes'):
            self.notice.show_message('لا توجد صلاحية لتسجيل عروض الموردين')
            return
        try:
            parsed_lines = parse_offer_text(self.source.toPlainText())
            cache = {}
            rows = []
            for parsed in parsed_lines:
                if parsed.status == 'blank':
                    continue
                key = parsed.kind, parsed.size or (str(parsed.ah) if parsed.ah is not None else '')
                if parsed.status == 'item' and key[0] and key[1] and key not in cache:
                    catalog, offset = [], 0
                    while True:
                        page = items.search(self.session.con, key[1], kind=key[0], limit=300, offset=offset)
                        catalog.extend(items.get(self.session.con, r[0]) for r in page)
                        if len(page) < 300:
                            break
                        offset += len(page)
                    cache[key] = catalog
                catalog = cache.get(key, ())
                matches = match_candidates(parsed, catalog) if parsed.status == 'item' else ()
                selected = next((i for i in catalog if len(matches) == 1 and i.id == matches[0]), None)
                row = ReviewRow(parsed, len(matches), selected,
                                '' if parsed.price is None else fmt(parsed.price),
                                '' if parsed.qty is None else str(parsed.qty),
                                parsed.dot or '', bool(selected and parsed.price is not None and not parsed.issues),
                                excluded=parsed.status == 'context')
                if row.confirmed:
                    try:
                        row.line()
                    except ValueError:
                        row.confirmed = False
                rows.append(row)
            if not rows:
                raise RfqError('لا يوجد نص قابل للمراجعة')
        except ValueError as error:
            self.notice.show_message(str(error))
            return
        self.source_text = self.source.toPlainText()
        self.review_duplicates(rows)
        self.model.reset_rows(rows)
        self.source.hide()
        self.hint.hide()
        self.paste_actions.hide()
        self.review.show()
        if len(rows) > 8:
            available = self.screen().availableGeometry()
            self.set_table_content_size(available.width(), available.height())
        self.table.setCurrentIndex(self.model.index(0, 0))
        self.update_summary()
        self.notice.show_message('')

    def edit_text(self):
        if self.model.rows and not ask(self, 'إعادة تحليل النص', 'ستُمسح تصحيحات المراجعة الحالية فقط. هل تريد تعديل النص؟'):
            return
        self.model.reset_rows([])
        self.review.hide()
        self.source.show()
        self.hint.show()
        self.paste_actions.show()
        self.set_table_content_size(LAYOUT['document_dialog_width'], LAYOUT['document_dialog_height'])
        self.apply_button.setEnabled(False)
        self.source.setFocus()

    def current(self):
        index = self.table.currentIndex()
        return self.model.rows[index.row()] if index.isValid() else None

    def select_row(self, *_):
        self.item_search.close_results()
        row = self.current()
        if row is None:
            return
        self.show_details(row)
        self.item_search.clear()
        for editor, value in ((self.price, row.price), (self.quantity, row.qty), (self.dot, row.dot)):
            with QSignalBlocker(editor):
                editor.setText(value)

    def line_key(self, line):
        if self.default_tax is not None and line.tax_rate_bp is None:
            line = replace(line, tax_rate_bp=self.default_tax)
        return offer_content_key(QuoteTerms(), (line,))[1][0]

    def review_duplicates(self, rows):
        seen = set(self.existing_keys)
        for row in rows:
            key = None
            if not row.excluded:
                try:
                    key = self.line_key(row.line())
                except ValueError:
                    pass
            duplicate = key is not None and key in seen
            if duplicate and not row.duplicate_confirmed:
                row.confirmed = False
            if not duplicate:
                row.duplicate_confirmed = False
            row.duplicate = duplicate
            if key is not None:
                seen.add(key)

    def show_details(self, row):
        extracted = [ltr(row.parsed.size) if row.parsed.size else
                     (f'{row.parsed.ah} أمبير' if row.parsed.ah else ''),
                     row.parsed.brand, row.parsed.origin]
        self.details.setText(' · '.join(str(v) for v in
                             [f'سطر {row.parsed.line_no}', row.status(), *extracted, *row.parsed.issues,
                              'سطر مكرر؛ اعتمد صراحة أو استبعد' if row.duplicate else ''] if v))

    def pick_item(self, item_id, _kind, _name):
        row = self.current()
        if row:
            row.item = items.get(self.session.con, item_id)
            row.confirmed = row.excluded = row.duplicate_confirmed = False
            self.refresh_row()

    def edit_row(self, *_):
        row = self.current()
        if row:
            row.price, row.qty, row.dot = self.price.text(), self.quantity.text(), self.dot.text()
            row.confirmed = row.excluded = row.duplicate_confirmed = False
            self.refresh_row()

    def confirm_row(self):
        row = self.current()
        if row:
            try:
                row.line()
            except ValueError as error:
                self.notice.show_message(str(error))
                return
            row.confirmed, row.excluded = True, False
            row.duplicate_confirmed = row.duplicate
            self.refresh_row()
            self.notice.show_message('')

    def exclude_row(self):
        row = self.current()
        if row:
            row.confirmed, row.excluded = False, True
            row.duplicate_confirmed = False
            self.refresh_row()

    def refresh_row(self):
        self.review_duplicates(self.model.rows)
        self.model.dataChanged.emit(self.model.index(0, 0), self.model.index(len(self.model.rows)-1, 4))
        self.show_details(self.current())
        self.update_summary()

    def update_summary(self):
        count = sum(row.confirmed for row in self.model.rows)
        excluded = sum(row.excluded for row in self.model.rows)
        pending = len(self.model.rows) - count - excluded
        self.summary.setText(f'جاهز: {count} · بحاجة إلى مراجعة: {pending} · مستبعد: {excluded}')
        self.apply_button.setEnabled(bool(count and not pending) and self.session.can('purchases.rfq.quotes'))

    def apply(self):
        if not self.session.can('purchases.rfq.quotes'):
            self.notice.show_message('لا توجد صلاحية لتسجيل عروض الموردين')
            return
        self.review_duplicates(self.model.rows)
        self.update_summary()
        if any(not (r.confirmed or r.excluded) for r in self.model.rows):
            self.notice.show_message('اعتمد أو استبعد كل سطر قبل الإضافة')
            return
        try:
            accepted = []
            conditions = []
            for row in self.model.rows:
                if row.confirmed:
                    item = items.get(self.session.con, row.item.id)
                    if not item.active:
                        raise RfqError('أحد الأصناف أصبح موقوفًا؛ اختر صنفًا نشطًا')
                    accepted.append((item.id, item.kind, item.name, row.line()))
                    if row.needs_price_review():
                        note = row.commercial_notes() or 'السعر يحتاج مراجعة'
                        conditions.append(f'{item.name}: {note}')
            if not accepted:
                return
            self.result_items = tuple(accepted)
            self.result_conditions = tuple(conditions)
        except ValueError as error:
            self.notice.show_message(str(error))
            return
        self.accept()
