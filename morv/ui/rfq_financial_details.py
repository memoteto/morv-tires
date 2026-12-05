"""Shared read-only financial details for a priced RFQ plan or receipt preview."""
from morv.core.money import fmt
from morv.core.text import ltr
from morv.ui.document_table import DocumentTableDialog
from morv.ui.summary_widgets import read_only_table
from morv.ui.table_model import TupleModel
from morv.ui.widgets import muted


def _amount(value):
    return f'{ltr(fmt(value))} ج.م'


class FinancialDetailsDialog(DocumentTableDialog):
    """Keep tier segments distinct and show their existing calculator results on row selection."""
    release_on_close = True

    def __init__(self, title, rows, economic, payable, parent=None):
        super().__init__(title, parent)
        self.rows = tuple(rows)
        hint = muted('اختر سطرًا لعرض تفاصيله المالية. يظهر كل سعر من شرائح الكمية في سطر مستقل.')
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
            return
        _supplier, _item, basis, line = self.rows[index.row()]
        self.details.setText(
            f'أساس سعر الوحدة: {basis}\n'
            f'خصم السطر: {_amount(line.line_discount)} · حصة خصم الفاتورة: {_amount(line.invoice_share)} · '
            f'حصة الشحن: {_amount(line.freight_share)}\n'
            f'الضريبة: {_amount(line.tax)} · القابلة للخصم: {_amount(line.deductible_tax)}\n'
            f'التكلفة الاقتصادية: {_amount(line.economic)} · المستحق للمورد: {_amount(line.payable)}')
