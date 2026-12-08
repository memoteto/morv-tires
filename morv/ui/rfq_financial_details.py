"""Shared read-only financial details for a priced RFQ plan or receipt preview."""
from morv.core.money import fmt
from morv.core.text import ltr
from morv.ui.document_table import DocumentTableDialog
from morv.ui.summary_widgets import read_only_table
from morv.ui.table_model import TupleModel
from PySide6.QtWidgets import QLabel
from morv.ui.modal import Modal
from morv.ui.widgets import InvoiceTotal, kv_row, muted, section_card


def _amount(value):
    return f'{ltr(fmt(value))} ج.م'


class FinancialDetailsDialog(DocumentTableDialog):
    """Keep tier segments distinct and show their existing calculator results on row selection."""
    release_on_close = True

    def __init__(self, title, rows, economic, payable, parent=None, *, advisory=False, payable_only=False):
        if advisory:
            Modal.__init__(self, title, parent, size='large')
        else:
            super().__init__(title, parent)
        self.advisory = advisory
        self.payable_only = payable_only
        self.rows = tuple(rows)
        hint_text = ('المبلغ المستحق فقط؛ قابلية خصم الضريبة غير محددة.' if payable_only else
                     '' if advisory else 'اختر سطرًا للتفاصيل المالية؛ لكل سعر من شرائح الكمية سطر.')
        if hint_text:
            hint = muted(hint_text)
            hint.setWordWrap(True)
            self.body.addWidget(hint)
        self.model = TupleModel([
            ('المورد / العرض', lambda r:r[0]), ('الصنف', lambda r:r[1]),
            ('الكمية', lambda r:ltr(str(r[3].qty))), ('DOT', lambda r:ltr(r[3].dot) if r[3].dot else 'غير محدد'),
            ('سعر الوحدة', lambda r:_amount(r[3].unit_price))])
        self.model.reset_rows(self.rows)
        self.view = read_only_table(self.model, self.body, {0:3,1:4,2:1,3:1,4:2})
        self.details = muted('')
        self.details.setWordWrap(True)
        self.body.addWidget(self.details)
        if advisory:
            self.details.hide()
            card, body, _ = section_card('تفاصيل الصنف المحدد', 'fa6-percent', compact=True)
            self.values = {}
            for key, label in (('basis','أساس الضريبة'),('line_discount','خصم الصنف'),
                               ('invoice_share','خصم العرض'),('freight_share','الشحن'),('tax','الضريبة'),
                               ('deductible_tax','الضريبة القابلة للخصم'),('economic','التكلفة الاقتصادية'),
                               ('payable','المبلغ المستحق' if payable_only else 'المبلغ المتوقع')):
                value = QLabel('—')
                field_row = kv_row(label, value)
                body.addWidget(field_row)
                self.values[key] = (field_row,value)
            self.body.addWidget(card)
            self.totals = InvoiceTotal('إجمالي المقارنة', compact=True)
            self.totals.value.setText(_amount(payable))
            self.body.addWidget(self.totals)
            if not payable_only and economic != payable:
                self.body.addWidget(kv_row('إجمالي التكلفة الاقتصادية', QLabel(_amount(economic))))
        else:
            self.totals = muted(f'إجمالي التكلفة الاقتصادية: {_amount(economic)} · إجمالي المستحق: {_amount(payable)}')
            self.totals.setWordWrap(True)
            self.body.addWidget(self.totals)
        self.view.selectionModel().currentRowChanged.connect(self.show_row)
        self.add_close_footer()
        if self.rows:
            self.view.setCurrentIndex(self.model.index(0,0))
            self.show_row(self.model.index(0,0))

    def show_row(self, index, *_):
        if not index.isValid():
            self.details.clear()
            if self.advisory:
                for row, value in self.values.values():
                    value.clear()
                    row.hide()
            return
        _supplier, _item, basis, line = self.rows[index.row()]
        if self.advisory:
            for key, (row,value) in self.values.items():
                amount = basis if key=='basis' else getattr(line,key)
                value.setText(amount if key=='basis' else _amount(amount))
                row.setVisible(bool(amount) and (key!='economic' or line.economic!=line.payable)
                               and not (self.payable_only and key in ('deductible_tax', 'economic')))
            return
        self.details.setText(
            f'أساس سعر الوحدة: {basis}\n'
            f'خصم السطر: {_amount(line.line_discount)} · حصة خصم الفاتورة: {_amount(line.invoice_share)} · '
            f'حصة الشحن: {_amount(line.freight_share)}\n'
            f'الضريبة: {_amount(line.tax)} · القابلة للخصم: {_amount(line.deductible_tax)}\n'
            f'التكلفة الاقتصادية: {_amount(line.economic)} · المستحق للمورد: {_amount(line.payable)}')
