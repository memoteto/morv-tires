"""Standalone supplier quotation editor, using the same invoice workspace as sales quotes."""
from dataclasses import replace
from datetime import date, timedelta
from uuid import uuid4

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QVBoxLayout, QWidget

from morv.core import item_kinds
from morv.core.money import fmt, parse_money
from morv.core.rfq import Discount, QuoteLine, QuoteTerms, RfqError
from morv.core.text import ltr
from morv.infra import rfq, settings, supplier_offers, suppliers
from morv.infra.rfq_pricing import quote_amounts
from morv.ui.adaptive_layout import AdaptiveFields, InvoiceWorkspace
from morv.ui.discount_input import amount_or_percent_row
from morv.ui.invoice_lines import InvoiceLineTable, wrapping_line_label
from morv.ui.item_search import ItemSearch
from morv.ui.modal import Modal, ask
from morv.ui.party_search import PartySearch, create_party_from_search, party_field
from morv.ui.rfq_dialogs import QuoteOptionsDialog, QuoteRevisionReasonDialog
from morv.ui.rfq_fields import PRICE_MODES, combo, order_tier_rows, read_terms, term_fields
from morv.ui.tokens import LAYOUT
from morv.ui.widgets import (int_edit, whole_number, DateEdit, InvoiceFooter, InvoiceTotal, field, icon_button, kv_row,
                             ltr_edit, muted, primary_button, card)


def _value(amount):
    return '' if amount is None else fmt(amount)


class SupplierQuoteDialog(Modal):
    """Capture a commercial snapshot; never confirm availability or post a purchase."""

    release_on_close = True

    def __init__(self, session, quote=None, parent=None):
        super().__init__('تعديل عرض السعر' if quote else 'عرض سعر جديد', parent, size='table')
        self.session, self.quote = session, quote
        self.saved = None
        self.key = uuid4().hex
        self.supplier_id = quote['supplier_id'] if quote else None
        self.terms = quote['terms'] if quote else QuoteTerms()
        self._rows = []
        self._pasted_text = set()
        self._confirmed_updates = None
        self._confirmed_duplicate = None
        self._loading = True
        self._busy = False
        self._timer = QTimer(self, singleShot=True, interval=0)
        self._timer.timeout.connect(self.refresh)
        try:
            rate = int(settings.get(session.con, 'tax.rate', ''))
            self.default_tax = rate if 0 <= rate <= 10000 else None
        except ValueError:
            self.default_tax = None
        primary = QWidget()
        layout = QVBoxLayout(primary)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(LAYOUT['compact_card_spacing'])
        layout.addWidget(self._supplier_card())
        layout.addWidget(self._items_card(), 1)
        summary = self._summary_card()
        self.workspace = InvoiceWorkspace(primary, summary, self.summary_footer,
                                          spacing=LAYOUT['compact_card_spacing'], line_table=self.line_table, full_width=True)
        self.body.addWidget(self.workspace, 1)
        if quote:
            for line, detail in zip(quote['lines'], quote['line_details'], strict=True):
                self._add_row(line.offered_item_id, detail['item']['kind'], detail['item']['name'], saved=line)
        self._loading = False
        self.refresh()

    def _supplier_card(self):
        box, body = card(compact=True)
        box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.terms_button = icon_button('شروط إضافية', 'fa6-percent')
        self.terms_button.clicked.connect(self.edit_terms)
        self.supplier = None
        if self.quote:
            self.supplier_name = QLabel(self.quote['supplier_name'])
            self.supplier_name.setTextFormat(Qt.TextFormat.PlainText)
            self.supplier_name.setWordWrap(True)
            supplier_field = field('المورد', self.supplier_name)
        else:
            self.supplier = PartySearch(self, label='المورد',
                lookup=lambda q, limit: suppliers.search(self.session.con, q, limit=limit),
                pick=self._pick_supplier, new=self._new_supplier,
                can_new=lambda: self.session.can('suppliers.manage') and self.session.can('purchases.rfq.manage'))
            supplier_field = party_field(self.supplier, required=True)
        self.issued = DateEdit()
        self.expires = DateEdit(allow_future=True)
        self.issued.setText(self.quote['issued'] if self.quote else date.today().isoformat())
        self.expires.setText(self.quote['expires'] if self.quote else (date.today()+timedelta(days=14)).isoformat())
        self.reference = QLineEdit(self.quote['reference'] if self.quote else '')
        self.reference.setPlaceholderText('اختياري')
        self.mode = combo(PRICE_MODES)
        self.mode.setCurrentIndex(self.mode.findData(self.terms.price_mode))
        fields = AdaptiveFields([supplier_field, field('تاريخ العرض', self.issued),
                                 field('صالح حتى', self.expires), field('أساس الضريبة', self.mode)],
                                max_columns=4, minimum_width=0, column_weights=(2, 1, 1, 1),
                                fit_individual_columns=True)
        toolbar = QHBoxLayout()
        toolbar.addWidget(fields, 1)
        toolbar.addWidget(self.terms_button, 0, Qt.AlignmentFlag.AlignBottom)
        body.addLayout(toolbar)
        self.reason = ''
        return box

    def _pick_supplier(self, row):
        if self.quote:
            return
        if self._pasted_text and self.supplier_id is not None and self.supplier_id != row[0]:
            if not ask(self, 'تغيير المورد', 'هل تنقل الأصناف المستوردة إلى المورد الذي اخترته الآن؟'):
                self.supplier.commit_text(suppliers.get(self.session.con, self.supplier_id).name)
                return
            self._pasted_text = {(row[0], text) for _, text in self._pasted_text}
        self.supplier_id = row[0]
        self.supplier.commit_text(row[1])

    def _new_supplier(self, query):
        row = create_party_from_search(self.session, query, self, kind='supplier')
        if row is not None:
            self._pick_supplier(row)

    def _items_card(self):
        box, body = card(compact=True)
        toolbar = QHBoxLayout()
        self.item_search = ItemSearch(self, lambda: item_kinds.STOCKED, on_pick=self._add_row)
        toolbar.addWidget(self.item_search, 1)
        if not self.quote:
            reuse = icon_button('استدعاء أصناف', 'fa6-boxes-stacked')
            reuse.clicked.connect(self.reuse_items)
            toolbar.addWidget(reuse)
            self.paste_button = icon_button('لصق عرض مورد', 'fa6-download')
            self.paste_button.clicked.connect(self.paste_offer)
            self.paste_button.setEnabled(self.session.can('purchases.rfq.quotes'))
            toolbar.addWidget(self.paste_button)
        self.discount_toggle = icon_button('خصم الأصناف', 'fa6-percent')
        self.discount_toggle.setCheckable(True)
        self.discount_toggle.toggled.connect(self.show_line_discounts)
        toolbar.addWidget(self.discount_toggle)
        body.addLayout(toolbar)
        self.line_table = InvoiceLineTable(('#', 'الصنف', 'DOT', 'الكمية', 'السعر', 'الخصم', 'الإجمالي', ''),
                                           dot_column=True, measured_numeric=True, scroll_rows=True)
        self.line_table.set_sale_discount_visible(False)
        self.empty = muted('ابحث عن صنف.')
        self.line_table.rows.addWidget(self.empty)
        self.line_table.rows.addStretch(1)
        body.addWidget(self.line_table, 1)
        return box

    def _summary_card(self):
        box = QWidget()
        box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        body = QVBoxLayout(box)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(LAYOUT['compact_card_spacing'])
        self.term_editors, entries = term_fields(self.terms, symbol_discount=True)
        freight_basis = self.term_editors['freight_basis'][0]
        manual_index = freight_basis.findData('manual')
        if self.terms.freight_basis == 'manual':
            freight_basis.setItemText(manual_index, 'حصص يدوية محفوظة')
        else:
            freight_basis.removeItem(manual_index)
        self.subtotal, self.discount_total, self.before_tax, self.tax_value = (QLabel('—') for _ in range(4))
        self.economic = QLabel('—')
        self.subtotal_row = kv_row('الإجمالي قبل الخصم', self.subtotal, pad=0)
        self.discount_total_row = kv_row('إجمالي الخصم', self.discount_total, pad=0)
        self.before_tax_row = kv_row('الإجمالي قبل الضريبة', self.before_tax, pad=0)
        self.tax_row = kv_row('الضريبة', self.tax_value, pad=0)
        self.economic_row = kv_row('التكلفة بعد خصم الضريبة', self.economic, pad=0)
        body.addWidget(AdaptiveFields([self.subtotal_row, self.discount_total_row, self.before_tax_row,
                                       self.tax_row, self.economic_row], max_columns=3,
                                      minimum_width=0, fit_individual_columns=True))
        self.terms_hint = muted('')
        self.terms_hint.setWordWrap(True)
        body.addWidget(self.terms_hint)
        self.extra_hint = muted('')
        self.extra_hint.setWordWrap(True)
        body.addWidget(self.extra_hint)
        basic = {self.term_editors['invoice_discount'][0].parentWidget(), self.term_editors['freight_amount'][0]}
        everyday = {self.term_editors[k][0] for k in ('payment_method','payment_days','lead_days','warranty','notes',
                                                     'unmodeled_conditions')}
        ordinary = [('رقم عرض المورد', self.reference)] + [entry for entry in entries if entry[1] in basic | everyday]
        advanced = [entry for entry in entries if entry[1] not in basic and entry[1] not in everyday]
        if self.terms.order_tiers:
            tiers = QLabel('\n'.join(f'{caption}: {value}' for caption, value in order_tier_rows(self.terms)))
            tiers.setTextFormat(Qt.TextFormat.PlainText)
            tiers.setWordWrap(True)
            advanced.append(('شرائح خصم محفوظة — للقراءة', tiers))
        self.terms_dialog = QuoteOptionsDialog('شروط إضافية',
            [('بيانات العرض وشروط التوريد والدفع', ordinary), ('شروط متقدمة', advanced)], self, collapse_extra=True)
        self.summary_footer = InvoiceFooter()
        self.total = InvoiceTotal('إجمالي العرض', compact=True)
        self.summary_footer.layout().addWidget(self.total)
        self.save_btn = primary_button('حفظ عرض السعر', 'save')
        self.save_btn.clicked.connect(self.save)
        self.summary_footer.add_action(self.save_btn)
        self.cancel_btn = icon_button('إلغاء', 'close')
        self.cancel_btn.clicked.connect(self.reject)
        self.summary_footer.add_action(self.cancel_btn)
        self.mode.currentIndexChanged.connect(self.schedule)
        self.mode.currentIndexChanged.connect(self.update_term_visibility)
        self.reference.textChanged.connect(self.schedule)
        for key in ('freight_amount', 'free_freight_at', 'invoice_discount', 'payment_days', 'minimum_order'):
            self.term_editors[key][0].textChanged.connect(self.update_term_visibility)
        self.update_term_visibility()
        for editor, kind in self.term_editors.values():
            signal = editor.currentIndexChanged if kind == 'combo' else (
                editor.toggled if kind == 'toggle' else editor.textChanged)
            signal.connect(self.schedule)
        return box

    def _add_row(self, item_id, _kind, name, saved=None, *, imported=False):
        line = saved if saved is not None else QuoteLine(None, uuid4().hex, 1, offered_item_id=item_id)
        widget = QWidget()
        layout = self.line_table.sale_row_layout(widget)
        number = muted(str(len(self._rows)+1))
        layout.addWidget(number)
        layout.addWidget(wrapping_line_label(name), 1)
        dot = ltr_edit('WWYY')
        dot.setText(line.dot or '')
        layout.addWidget(dot)
        # Keep the exact RFQ quantity; validate against the core domain rather than a spinbox limit.
        qty = int_edit('غير محددة' if imported or not line.quantity_known else '')
        qty.setText(str(line.available_qty) if line.quantity_known else '')
        layout.addWidget(qty)
        price = ltr_edit('غير مقدم')
        price.setText(_value(line.unit_price))
        layout.addWidget(price)
        discount_controls, discount, discount_unit = amount_or_percent_row()
        discount.setText(_value(line.discount.value))
        discount_unit.setChecked(line.discount.kind == 'percent')
        layout.addWidget(discount_controls)
        tax = QLabel('—', widget)
        tax.hide()
        total = QLabel('—')
        layout.addWidget(total)
        remove = icon_button('', 'trash')
        remove.setAccessibleName('حذف الصنف')
        layout.addWidget(remove)
        row = dict(widget=widget, number=number, line=line, name=name, dot=dot, qty=qty, price=price,
                   discount=discount, discount_unit=discount_unit, tax=tax, total=total, imported=imported)
        self._rows.append(row)
        self.line_table.register_sale_row(widget, tax)
        self.line_table.rows.insertWidget(self.line_table.rows.count()-1, widget)
        if len(self._rows) == 5:
            available = self.screen().availableGeometry()
            self.set_table_content_size(max(self.width(), LAYOUT["document_dialog_width"]), available.height())
        remove.clicked.connect(lambda _checked=False: self.remove_row(row))
        for control in (dot, price, discount):
            control.textChanged.connect(self.schedule)
        qty.textChanged.connect(self.schedule)
        discount_unit.toggled.connect(self.schedule)
        self.schedule()

    def show_line_discounts(self, shown):
        if not shown and any(self._nonzero_discount(row) for row in self._rows):
            self.discount_toggle.setChecked(True)
            return
        self.line_table.set_sale_discount_visible(shown)

    @staticmethod
    def _nonzero_discount(row):
        try:
            return bool(parse_money(row['discount'].text() or '0'))
        except ValueError:
            return True

    def remove_row(self, row):
        self._rows.remove(row)
        self.line_table.rows.removeWidget(row['widget'])
        row['widget'].hide()
        row['widget'].deleteLater()
        for i, other in enumerate(self._rows, 1):
            other['number'].setText(str(i))
        self.schedule()

    def reuse_items(self):
        from morv.ui.rfq_reuse_dialog import ReuseOfferItemsDialog
        dialog = ReuseOfferItemsDialog(self.session, {r['line'].offered_item_id for r in self._rows}, self)
        if dialog.exec():
            for iid, name, qty in dialog.result_items:
                self._add_row(iid, '', name, saved=QuoteLine(None, uuid4().hex, qty if qty is not None else 0,
                                               offered_item_id=iid, quantity_known=qty is not None))

    def paste_offer(self):
        if not self.session.can('purchases.rfq.quotes'):
            self.notice.show_message('لا توجد صلاحية لتسجيل عروض الموردين')
            return
        if self.supplier_id is None or (self.supplier is not None and self.supplier.pending):
            self.notice.show_message('اختر المورد قبل لصق عرضه')
            return
        from morv.ui.offer_text_dialog import CONDITIONS_LIMIT, OfferTextDialog, joined_conditions
        try:
            existing = self.lines() + tuple(row['line'] for row in self._rows if row['imported'])
        except ValueError:
            self.notice.show_message('راجع الأصناف الموجودة قبل إضافة عرض آخر')
            return
        rate = self.default_tax if self.mode.currentData() in ('inclusive', 'exclusive') else None
        dialog = OfferTextDialog(self.session, self, existing=existing, default_tax=rate,
                                 existing_conditions=self.term_editors['unmodeled_conditions'][0].text())
        if not dialog.exec():
            return
        # The transient dialog releases its widgets; retain only the reviewed data.
        if not self.session.can('purchases.rfq.quotes'):
            self.notice.show_message('لا توجد صلاحية لتسجيل عروض الموردين')
            return
        text_key = self.supplier_id, ' '.join(dialog.source_text.split())
        if text_key in self._pasted_text and not ask(self, 'عرض مكرر في المسودة',
                'سبق لصق هذا النص في المسودة. هل تريد إضافة الأصناف المعتمدة مرة أخرى؟'):
            return
        conditions_editor = self.term_editors['unmodeled_conditions'][0]
        combined = joined_conditions(conditions_editor.text(), dialog.result_conditions)
        if len(combined) > CONDITIONS_LIMIT:
            self.notice.show_message('شروط العرض أطول من الحد المسموح؛ عدّل الشروط أو قسّم عرض المورد')
            return
        if dialog.result_conditions:
            conditions_editor.setText(combined)
        self._pasted_text.add(text_key)
        for iid, kind, name, line in dialog.result_items:
            self._add_row(iid, kind, name, saved=line, imported=True)
        message = f'تمت إضافة {len(dialog.result_items)} أصناف للمراجعة؛ راجع التواريخ والشروط ثم احفظ'
        if dialog.result_conditions:
            message += '. أسعار مشروطة؛ راجع «شروط إضافية» قبل حساب الإجمالي أو التوصية.'
        self.notice.show_message(message, 'warn' if dialog.result_conditions else 'success')

    def update_term_visibility(self):
        def active(key):
            value = self.term_editors[key][0].text().strip()
            try:
                return bool(parse_money(value or '0'))
            except ValueError:
                return True

        shipping = active('freight_amount')
        free_shipping = bool(self.term_editors['free_freight_at'][0].text().strip())
        visible = {
            'freight_basis': shipping, 'freight_scope': shipping,
            'freight_taxable': shipping and self.mode.currentData() in ('inclusive', 'exclusive'),
            'free_freight_at': shipping or free_shipping,
            'freight_threshold_basis': free_shipping,
            'discount_basis': active('invoice_discount'),
            'payment_from': active('payment_days'),
            'minimum_order_basis': active('minimum_order'),
        }
        for key, shown in visible.items():
            self.term_editors[key][0].parentWidget().setVisible(shown)

    def edit_terms(self):
        self.update_term_visibility()
        self.terms_dialog.edit()
        self.update_term_visibility()
        self.schedule()

    def lines(self):
        result = []
        for row in self._rows:
            old = row['line']
            raw_qty = row['qty'].text().strip()
            known = bool(raw_qty) or (old.quantity_known and not row['imported'])
            line = replace(old, available_qty=whole_number(raw_qty) if known else 0,
                quantity_known=known,
                unit_price=parse_money(row['price'].text()) if row['price'].text().strip() else None,
                dot=row['dot'].text().strip() or None,
                discount=Discount('percent' if row['discount_unit'].isChecked() else 'amount',
                                  parse_money(row['discount'].text() or '0')))
            if self.mode.currentData() in ('inclusive', 'exclusive') and line.tax_rate_bp is None:
                line = replace(line, tax_rate_bp=self.default_tax)
            line.validate()
            result.append(line)
        return tuple(result)

    def read_terms(self):
        return read_terms(self.terms, self.mode.currentData(), self.term_editors)

    def schedule(self, *_):
        if not self._loading:
            self._timer.start()

    def refresh(self):
        self.empty.setVisible(not self._rows)
        if any(self._nonzero_discount(row) for row in self._rows):
            self.discount_toggle.setChecked(True)
        self.show_line_discounts(self.discount_toggle.isChecked())
        try:
            terms = self.read_terms()
            extra = []
            if terms.freight_amount:
                extra.append(f'الشحن: {ltr(fmt(terms.freight_amount))}')
            if terms.invoice_discount.value:
                suffix = '%' if terms.invoice_discount.kind == 'percent' else ' ج.م'
                extra.append(f'خصم العرض: {ltr(fmt(terms.invoice_discount.value) + suffix)}')
            if terms.unmodeled_conditions.strip():
                extra.append('شروط تحتاج مراجعة')
            has_terms = replace(terms, price_mode='unknown') != QuoteTerms() or bool(self.reference.text().strip())
            self.extra_hint.setText(' · '.join(extra))
        except ValueError:
            has_terms = True
            self.extra_hint.setText('راجع الشروط الإضافية')
        self.extra_hint.setVisible(bool(self.extra_hint.text()))
        self.terms_button.setText('شروط إضافية •' if has_terms else 'شروط إضافية')
        taxable = self.mode.currentData() in ('inclusive', 'exclusive')
        self.line_table.set_sale_tax_visible(False, ((r['widget'], r['tax']) for r in self._rows))
        self.before_tax_row.setVisible(taxable)
        self.tax_row.setVisible(taxable)
        self.subtotal_row.hide()
        self.discount_total_row.hide()
        self.economic_row.hide()
        for label in (self.subtotal, self.discount_total, self.before_tax, self.tax_value, self.total.value):
            label.setText('—')
        for row in self._rows:
            row['total'].setText('—')
        self.terms_hint.setText('')
        if self._rows:
            try:
                lines, terms = self.lines(), self.read_terms()
                if any(not line.quantity_known for line in lines):
                    raise RfqError('الكمية غير محددة؛ إجمالي العرض غير معلوم')
                result = quote_amounts(lines, terms, tuple(line.available_qty for line in lines))
                if terms.unmodeled_conditions.strip():
                    raise RfqError('توجد شروط تحتاج مراجعة منفصلة')
                for label, amount in ((self.subtotal, result.gross), (self.discount_total, result.discounts),
                                      (self.before_tax, result.before_tax), (self.tax_value, result.tax),
                                      (self.total.value, result.payable)):
                    label.setText(ltr(fmt(amount)))
                self.subtotal_row.setVisible(result.gross != result.payable and
                    (not taxable or result.gross != result.before_tax))
                self.discount_total_row.setVisible(bool(result.discounts))
                for row, amount in zip(self._rows, result.line_payables, strict=True):
                    row['total'].setText(ltr(fmt(amount)))
                if result.economic is not None and result.economic != result.payable:
                    self.economic.setText(ltr(fmt(result.economic)))
                    self.economic_row.show()
                messages = list(result.warnings)
                if result.economic is None:
                    messages.append('المقارنة حسب المبلغ المستحق؛ قابلية خصم الضريبة غير محددة')
                self.terms_hint.setText('\n'.join(messages))
            except ValueError as error:
                self.terms_hint.setText(str(error))
        self.terms_hint.setVisible(bool(self.terms_hint.text()))
        self.line_table.sync_columns()
        self.save_btn.setEnabled(bool(self._rows) and not self._busy and self.session.can('purchases.rfq.quotes'))

    def save(self):
        if self._busy:
            return
        if self.supplier_id is None or (self.supplier is not None and self.supplier.pending):
            self.notice.show_message('اختر المورد أو سجله قبل الحفظ')
            return
        self._busy = True
        try:
            lines, terms = self.lines(), self.read_terms()
            updates = ()
            if self.quote:
                old = {line.lot_key: (line, detail) for line, detail in
                       zip(self.quote['lines'], self.quote['line_details'], strict=True)}
                updates = tuple((old[line.lot_key][1]['lot_id'], old[line.lot_key][1]['balance']['token'],
                                 line.available_qty) for line in lines if line.lot_key in old
                                and not old[line.lot_key][0].quantity_known and line.quantity_known
                                and old[line.lot_key][0].offered_item_id == line.offered_item_id
                                and old[line.lot_key][0].dot_key() == line.dot_key())
                if updates and updates != self._confirmed_updates:
                    if not ask(self, 'تأكيد الكمية', 'هل أكد المورد أن الكمية المدخلة متاحة الآن؟'):
                        return
                    self._confirmed_updates = updates
            if self._pasted_text:
                duplicate = supplier_offers.duplicate_candidates(self.session.con, self.session.user,
                                                                self.supplier_id, terms, lines)
                signature = (self.supplier_id, duplicate, terms, lines)
                if duplicate and signature != self._confirmed_duplicate:
                    if not ask(self, 'عرض مشابه محفوظ', f'يوجد {len(duplicate)} عرض سابق لنفس المورد بنفس البيانات. هل تريد حفظ عرض مستقل؟'):
                        return
                    self._confirmed_duplicate = signature
            self.saved = rfq.save_quote(self.session.con, self.session.user, request_key=self.key,
                rfq_revision_id=None, supplier_id=self.supplier_id, reference=self.reference.text(),
                issued=self.issued.text(), expires=self.expires.text(), terms=terms, lines=lines,
                offer_id=self.quote['offer_id'] if self.quote else None,
                expected_quote=self.quote['id'] if self.quote else None,
                independence_reference=self.quote['independence_reference'] if self.quote else None,
                reason=self.reason, availability_updates=updates)
        except rfq.QuoteRevisionReasonRequired as error:
            dialog = QuoteRevisionReasonDialog(self, str(error), self.reason)
            if dialog.exec():
                self.reason = dialog.value
                self._busy = False
                self.save()
            return
        except ValueError as error:
            self.notice.show_message(str(error))
            return
        finally:
            self._busy = False
        self.accept()
