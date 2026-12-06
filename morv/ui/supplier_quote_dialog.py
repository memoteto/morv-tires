"""Standalone supplier quotation editor, using the same invoice workspace as sales quotes."""
from dataclasses import replace
from datetime import date, timedelta
from uuid import uuid4

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from morv.core.money import fmt, parse_money
from morv.core.rfq import Discount, QuoteLine, QuoteTerms, RfqError
from morv.core.text import ltr
from morv.infra import rfq, settings, suppliers
from morv.infra.rfq_pricing import quote_amounts
from morv.ui.adaptive_layout import AdaptiveFields, InvoiceWorkspace
from morv.ui.invoice_lines import InvoiceLineTable, wrapping_line_label
from morv.ui.item_search import ItemSearch
from morv.ui.modal import Modal
from morv.ui.party_search import PartySearch, create_party_from_search, party_field
from morv.ui.rfq_dialogs import QuoteOptionsDialog, QuoteRevisionReasonDialog, TierDialog
from morv.ui.rfq_fields import PRICE_MODES, combo, read_terms, term_fields
from morv.ui.tokens import LAYOUT
from morv.ui.widgets import (DateEdit, InvoiceFooter, InvoiceTotal, field, icon_button, kv_row,
                             ltr_edit, muted, primary_button, section_card)


def _value(amount):
    return '' if amount is None else fmt(amount)


class SupplierQuoteDialog(Modal):
    """Capture a commercial snapshot; never confirm availability or post a purchase."""

    def __init__(self, session, quote=None, parent=None):
        super().__init__('تعديل عرض السعر' if quote else 'عرض سعر جديد', parent, size='table')
        self.session, self.quote = session, quote
        self.saved = None
        self.key = uuid4().hex
        self.supplier_id = quote['supplier_id'] if quote else None
        self.terms = quote['terms'] if quote else QuoteTerms()
        self._rows = []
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
        layout.setSpacing(LAYOUT['pane_gap'])
        layout.addWidget(self._supplier_card())
        layout.addWidget(self._items_card(), 1)
        summary = self._summary_card()
        self.workspace = InvoiceWorkspace(primary, summary, self.summary_footer,
                                          spacing=LAYOUT['pane_gap'], line_table=self.line_table)
        self.body.addWidget(self.workspace, 1)
        if quote:
            for line, detail in zip(quote['lines'], quote['line_details'], strict=True):
                self._add_row(line.offered_item_id, detail['item']['kind'], detail['item']['name'], saved=line)
        self._loading = False
        self.refresh()

    def _supplier_card(self):
        box, body, head = section_card('بيانات المورد والعرض', 'fa6-truck')
        self.supplier = None
        if self.quote:
            self.supplier_name = QLabel(self.quote['supplier_name'])
            self.supplier_name.setTextFormat(Qt.TextFormat.PlainText)
            self.supplier_name.setWordWrap(True)
            supplier_field = field('المورد', self.supplier_name)
        else:
            head.addWidget(muted('مسودة'))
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
        body.addWidget(AdaptiveFields([supplier_field,
            field('رقم عرض المورد', self.reference), field('تاريخ العرض', self.issued),
            field('صالح حتى', self.expires)]))
        self.reason = ''
        return box

    def _pick_supplier(self, row):
        if self.quote:
            return
        self.supplier_id = row[0]
        self.supplier.commit_text(row[1])

    def _new_supplier(self, query):
        row = create_party_from_search(self.session, query, self, kind='supplier')
        if row is not None:
            self._pick_supplier(row)

    def _items_card(self):
        box, body, head = section_card('الأصناف', 'tire')
        if not self.quote:
            reuse = icon_button('استدعاء أصناف', 'fa6-boxes-stacked')
            reuse.clicked.connect(self.reuse_items)
            head.addWidget(reuse)
        self.item_search = ItemSearch(self, lambda: ('tire', 'battery'), on_pick=self._add_row)
        body.addWidget(self.item_search)
        self.line_table = InvoiceLineTable(('#', 'الصنف', 'DOT', 'الكمية', 'السعر', 'الخصم', 'الإجمالي', ''),
                                           dot_column=True)
        self.empty = muted('ابحث عن صنف لإضافته إلى عرض السعر.')
        self.line_table.rows.addWidget(self.empty)
        self.line_table.rows.addStretch(1)
        body.addWidget(self.line_table, 1)
        return box

    def _summary_card(self):
        box, body, _head = section_card('ملخص العرض', 'fa6-cash-register', compact=True)
        self.mode = combo(PRICE_MODES)
        self.mode.setCurrentIndex(self.mode.findData(self.terms.price_mode))
        body.addWidget(field('أساس الضريبة', self.mode))
        self.term_editors, entries = term_fields(self.terms)
        self.subtotal, self.discount_total, self.before_tax, self.tax_value = (QLabel('—') for _ in range(4))
        self.subtotal_row = kv_row('الإجمالي قبل الخصم', self.subtotal)
        body.addWidget(self.subtotal_row)
        discount_kind = self.term_editors['invoice_discount_kind'][0]
        for value, label in (('amount', 'مبلغ'), ('percent', 'نسبة %')):
            discount_kind.setItemText(discount_kind.findData(value), label)
        discount_controls = QWidget()
        discount_layout = QHBoxLayout(discount_controls)
        discount_layout.setContentsMargins(0, 0, 0, 0)
        discount_layout.setSpacing(LAYOUT['document_metric_gap'])
        discount_layout.addWidget(discount_kind)
        discount_layout.addWidget(self.term_editors['invoice_discount'][0], 1)
        body.addWidget(field('خصم العرض', discount_controls))
        body.addWidget(kv_row('الشحن', self.term_editors['freight_amount'][0]))
        self.discount_total_row = kv_row('إجمالي الخصم', self.discount_total)
        body.addWidget(self.discount_total_row)
        self.before_tax_row = kv_row('الإجمالي قبل الضريبة', self.before_tax)
        self.tax_row = kv_row('الضريبة', self.tax_value)
        body.addWidget(self.before_tax_row)
        body.addWidget(self.tax_row)
        self.economic = QLabel('—')
        self.economic_row = kv_row('التكلفة بعد خصم الضريبة', self.economic)
        body.addWidget(self.economic_row)
        self.terms_button = icon_button('شروط إضافية', 'fa6-percent')
        self.terms_button.clicked.connect(self.edit_terms)
        body.addWidget(self.terms_button)
        self.terms_hint = muted('')
        self.terms_hint.setWordWrap(True)
        body.addWidget(self.terms_hint)
        basic = {self.term_editors[k][0] for k in ('invoice_discount_kind', 'invoice_discount', 'freight_amount')}
        self.order_tiers_button = icon_button('شرائح خصم العرض', 'fa6-percent')
        self.order_tiers_button.clicked.connect(self.edit_order_tiers)
        self.terms_dialog = QuoteOptionsDialog('شروط إضافية',
            [('شروط التوريد والدفع', [entry for entry in entries if entry[1] not in basic and
                entry[1] in {self.term_editors[k][0] for k in ('payment_method','payment_days','lead_days','warranty','notes')}]),
             ('شروط متقدمة', [entry for entry in entries if entry[1] not in basic and
                entry[1] not in {self.term_editors[k][0] for k in ('payment_method','payment_days','lead_days','warranty','notes')}] +
                [('خصومات الكمية والقيمة', self.order_tiers_button)])], self, collapse_extra=True)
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
        for editor, kind in self.term_editors.values():
            (editor.currentIndexChanged if kind == 'combo' else editor.textChanged).connect(self.schedule)
        return box

    def _add_row(self, item_id, _kind, name, saved=None):
        line = saved if saved is not None else QuoteLine(None, uuid4().hex, 1, offered_item_id=item_id)
        widget = QWidget()
        layout = self.line_table.sale_row_layout(widget)
        number = muted(str(len(self._rows)+1))
        layout.addWidget(number)
        name_box = QWidget()
        name_layout = QVBoxLayout(name_box)
        name_layout.setContentsMargins(0, 0, 0, 0)
        name_row = QHBoxLayout()
        name_row.addWidget(wrapping_line_label(name), 1)
        options = icon_button('', 'fa6-circle-info')
        options.setToolTip('تفاصيل الصنف')
        name_row.addWidget(options)
        name_layout.addLayout(name_row)
        layout.addWidget(name_box, 1)
        dot = ltr_edit('WWYY')
        dot.setText(line.dot or '')
        layout.addWidget(dot)
        # Keep the exact RFQ quantity; validate against the core domain rather than a spinbox limit.
        qty = ltr_edit()
        qty.setText(str(line.available_qty))
        layout.addWidget(qty)
        price = ltr_edit('غير مقدم')
        price.setText(_value(line.unit_price))
        layout.addWidget(price)
        discount = ltr_edit('0.00')
        discount.setText(_value(line.discount.value))
        layout.addWidget(discount)
        tax = QLabel('—', widget)
        tax.hide()
        total = QLabel('—')
        layout.addWidget(total)
        remove = icon_button('', 'trash')
        remove.setToolTip('حذف السطر')
        layout.addWidget(remove)
        row = dict(widget=widget, number=number, line=line, name=name, dot=dot, qty=qty, price=price,
                   discount=discount, tax=tax, total=total, options=options)
        self._rows.append(row)
        self.line_table.register_sale_row(widget, tax)
        self.line_table.rows.insertWidget(self.line_table.rows.count()-1, widget)
        options.clicked.connect(lambda _checked=False: self.edit_line(row))
        remove.clicked.connect(lambda _checked=False: self.remove_row(row))
        for control in (dot, price, discount):
            control.textChanged.connect(self.schedule)
        qty.textChanged.connect(self.schedule)
        self._row_hint(row)
        self.schedule()

    def _row_hint(self, row):
        line = row['line']
        row['discount'].setToolTip('نسبة %' if line.discount.kind == 'percent' else 'مبلغ بالجنيه')
        row['options'].setText('شرائح' if line.tiers else '%' if line.discount.kind == 'percent' else '')
        row['options'].setToolTip('شرائح الكمية والضريبة ونوع الخصم وشروط الصنف')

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
        dialog = ReuseOfferItemsDialog(self.session, {r['line'].offered_item_id for r in self._rows},
                                       self, allow_quantities=self.supplier_id is not None and
                                       (self.supplier is None or not self.supplier.pending))
        if dialog.exec():
            for iid, name, qty in dialog.result_items:
                self._add_row(iid, '', name, saved=QuoteLine(None, uuid4().hex, qty, offered_item_id=iid))

    def edit_line(self, row):
        line = row['line']
        discount_kind = combo([('amount', 'مبلغ'), ('percent', 'نسبة %')])
        discount_kind.setCurrentIndex(discount_kind.findData(line.discount.kind))
        deduction = combo([(None, 'غير محددة'), (True, 'قابلة للخصم'), (False, 'غير قابلة للخصم')])
        deduction.setCurrentIndex(deduction.findData(line.deductible))
        rate = ltr_edit()
        rate.setText(_value(line.tax_rate_bp if line.tax_rate_bp is not None else self.default_tax))
        notes = QLineEdit(line.notes)
        share = ltr_edit()
        share.setText(_value(line.freight_share))
        conformity = combo([('unknown', 'غير محددة'), ('match', 'مطابق'), ('different', 'مختلف')])
        conformity.setCurrentIndex(conformity.findData(line.conformity))
        tier = icon_button('أسعار حسب الكمية', 'fa6-percent')
        staged = [line.tiers, line.tier_mode]

        def edit_tiers():
            dialog = TierDialog(staged[0], quantity=True, mode=staged[1], parent=self)
            if dialog.exec():
                staged[:] = [tuple(dialog.tiers), dialog.mode.currentData()]
        tier.clicked.connect(edit_tiers)
        dialog = QuoteOptionsDialog('تفاصيل الصنف', [('الخصم والضريبة', [
            ('نوع الخصم', discount_kind), ('نسبة الضريبة %', rate), ('قابلية خصم الضريبة', deduction)]),
            ('شروط إضافية', [('شرائح الأسعار', tier), ('المطابقة', conformity),
                             ('حصة الشحن اليدوي', share), ('ملاحظات', notes)])], self)
        try:
            if dialog.exec():
                try:
                    updated = replace(line, discount=Discount(discount_kind.currentData(), line.discount.value),
                        tax_rate_bp=parse_money(rate.text()) if rate.text().strip() else None,
                        deductible=deduction.currentData(), conformity=conformity.currentData(),
                        freight_share=parse_money(share.text()) if share.text().strip() else None,
                        notes=notes.text(), tiers=staged[0], tier_mode=staged[1])
                    updated.validate()
                    row['line'] = updated
                    self._row_hint(row)
                    self.schedule()
                except ValueError as error:
                    self.notice.show_message(str(error))
        finally:
            dialog.deleteLater()

    def edit_order_tiers(self):
        dialog = TierDialog(self.terms.order_tiers, quantity=False, mode=self.terms.tier_basis, parent=self.terms_dialog)
        if dialog.exec():
            self.terms = replace(self.terms, order_tiers=tuple(dialog.tiers), tier_basis=dialog.mode.currentData())

    def edit_terms(self):
        previous = self.terms
        if not self.terms_dialog.edit():
            self.terms = previous
        self.schedule()

    def lines(self):
        result = []
        for row in self._rows:
            old = row['line']
            line = replace(old, available_qty=int(row['qty'].text()),
                unit_price=parse_money(row['price'].text()) if row['price'].text().strip() else None,
                dot=row['dot'].text().strip() or None,
                discount=Discount(old.discount.kind, parse_money(row['discount'].text() or '0')))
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
                    messages.append('حدد قابلية خصم الضريبة للمقارنة الاقتصادية')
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
            self.saved = rfq.save_quote(self.session.con, self.session.user, request_key=self.key,
                rfq_revision_id=None, supplier_id=self.supplier_id, reference=self.reference.text(),
                issued=self.issued.text(), expires=self.expires.text(), terms=self.read_terms(), lines=self.lines(),
                offer_id=self.quote['offer_id'] if self.quote else None,
                expected_quote=self.quote['id'] if self.quote else None,
                independence_reference=self.quote['independence_reference'] if self.quote else None,
                reason=self.reason)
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
