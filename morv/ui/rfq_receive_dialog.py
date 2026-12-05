"""Receive an approved RFQ basket as a purchase invoice, one supplier and one delivery at a time."""
from datetime import date
import uuid

from PySide6.QtCore import QAbstractTableModel, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QSpinBox

from morv.core.text import ltr
from morv.core.money import fmt
from morv.infra import rfq_purchase
from morv.infra.db.connection import DatabaseFailure
from morv.infra.rfq_prices import BASIS
from morv.ui.adaptive_layout import AdaptiveTableColumns
from morv.ui.document_table import DocumentEditor, DocumentTableDialog
from morv.ui import theme
from morv.ui.widgets import DateEdit, icon_button, ltr_edit, muted


class ReceiveModel(QAbstractTableModel):
    ITEM, DOT, REMAINING, QTY = range(4)
    HEADERS = ("الصنف", "DOT", "المتبقي", "المستلم الآن")

    def __init__(self, lines, parent=None):
        super().__init__(parent)
        self.load(lines)

    def load(self, lines, *, keep_values=False):
        old = {line['id']:(qty,dot) for line,qty,dot in
            zip(self.lines,self.quantities,self.dots,strict=True)} if keep_values else {}
        self.beginResetModel()
        self.lines = tuple(lines)
        self.quantities = [old.get(x['id'],(0,''))[0] for x in self.lines]
        self.dots = [old.get(x['id'],(0,x['dot'] or ''))[1] for x in self.lines]
        self.endResetModel()

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.lines)

    def columnCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.HEADERS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row, col = index.row(), index.column()
        if role == Qt.ItemDataRole.EditRole:
            return self.quantities[row] if col == self.QTY else self.dots[row]
        if role == Qt.ItemDataRole.TextAlignmentRole and col != self.ITEM:
            return int(Qt.AlignmentFlag.AlignCenter)
        if role == Qt.ItemDataRole.BackgroundRole and col == self.QTY and self.lines[row]['remaining']:
            return QColor(theme.current_colors()['primary_soft'])
        if role == Qt.ItemDataRole.ToolTipRole and col == self.QTY:
            return 'أدخل الكمية التي وصلت فعليًا؛ صفر يعني عدم استلام هذا الصنف'
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        line = self.lines[row]
        return (line["item"], ltr(self.dots[row]) if self.dots[row] else "—", ltr(str(line["remaining"])),
                ltr(str(self.quantities[row])))[col]

    def flags(self, index):
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if index.isValid() and self.lines[index.row()]["remaining"] > 0:
            if index.column() == self.QTY or (index.column() == self.DOT and not self.lines[index.row()]["dot"]):
                flags |= Qt.ItemFlag.ItemIsEditable
        return flags

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.EditRole or not self.flags(index) & Qt.ItemFlag.ItemIsEditable:
            return False
        row = index.row()
        if index.column() == self.QTY:
            if type(value) is not int or not 0 <= value <= self.lines[row]["remaining"]:
                return False
            self.quantities[row] = value
        else:
            self.dots[row] = str(value).strip()
        self.dataChanged.emit(index, index, [])
        return True

    def receipts(self):
        return [(x["id"], q) for x, q in zip(self.lines, self.quantities, strict=True) if q]

    def typed_dots(self):
        return {x["id"]: d for x, d in zip(self.lines, self.dots, strict=True) if d and not x["dot"]}


class ReceiveEditor(DocumentEditor):
    def createEditor(self, parent, option, index):
        if index.column() == ReceiveModel.QTY:
            editor = self.quantity_editor(parent, index.model().lines[index.row()]["remaining"])
        else:
            editor = ltr_edit("WWYY")
            editor.setParent(parent)
        self.active_editor = editor
        return editor

    def setEditorData(self, editor, index):
        value = index.data(Qt.ItemDataRole.EditRole)
        if isinstance(editor, QSpinBox):
            editor.setValue(value)
        else:
            editor.setText(value)

    def setModelData(self, editor, model, index):
        if isinstance(editor, QSpinBox):
            editor.interpretText()
            model.setData(index, editor.value())
        else:
            model.setData(index, editor.text())


class ReceiveDialog(DocumentTableDialog):
    release_on_close = True

    def __init__(self, session, award_id, parent=None, *, offer_id=None):
        super().__init__("استلام البضاعة", parent)
        self.session, self.award_id, self.saved = session, award_id, None
        self._key = uuid.uuid4().hex
        self.preview = None
        self.baskets = rfq_purchase.receivable(session.con, session.user, award_id)
        if offer_id is not None:
            self.baskets = [basket for basket in self.baskets if basket['offer_id']==offer_id]
        self.supplier = QComboBox()
        self.supplier.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.supplier.setMinimumContentsLength(12)
        self.supplier.currentTextChanged.connect(self.supplier.setToolTip)
        for basket in self.baskets:
            reference = f" · {basket['reference']}" if basket['reference'] else ''
            self.supplier.addItem(f"{basket['supplier']} · عرض {basket['offer_id']}{reference}", basket["quote_id"])
        self.invoice_no = QLineEdit()
        self.invoice_date, self.received_date = DateEdit(), DateEdit()
        for edit in (self.invoice_date, self.received_date):
            edit.setText(date.today().isoformat())
        self.supplier.setEnabled(len(self.baskets)>1)
        self.body.addWidget(self.fields([("المورد / العرض", self.supplier), ("رقم فاتورة المورد *", self.invoice_no),
                                         ("تاريخ الفاتورة *", self.invoice_date),
                                         ("تاريخ الاستلام *", self.received_date)]))
        self.terms = QLineEdit()
        self.terms.setReadOnly(True)
        self.body.addWidget(self.fields([("أجل السداد", self.terms)]))
        self.model = ReceiveModel(self.baskets[0]["lines"] if self.baskets else [], self)
        self.view = self.add_document_table(self.model, ReceiveEditor, stretch_column=ReceiveModel.ITEM)
        self.view.columns = AdaptiveTableColumns(self.view, {0:5,1:2,2:2,3:2}, {}, multiline_rows=False)
        self.editor.consume_return = True
        self.summary = muted('')
        self.summary.setWordWrap(True)
        self.body.addWidget(self.summary)
        self.reviewed = QCheckBox('راجعت الفاتورة الفعلية وهي مطابقة للمعاينة')
        self.reviewed.setToolTip('راجع المبالغ والضريبة وشروط العرض قبل الترحيل')
        self.body.addWidget(self.reviewed)
        self.post_button = self.add_footer("استلام وترحيل الفاتورة", self.save)
        self.post_button.setEnabled(False)
        self.financial_button = icon_button('التفاصيل المالية','fa6-eye')
        self.financial_button.setEnabled(False)
        self.financial_button.clicked.connect(self.show_financial_details)
        self.add_footer_widget(self.financial_button)
        self.reviewed.toggled.connect(self._enable_post)
        self.invoice_no.textChanged.connect(self._invoice_changed)
        self.model.dataChanged.connect(self.refresh_preview)
        self.invoice_date.textChanged.connect(self.refresh_preview)
        self.received_date.textChanged.connect(self.refresh_preview)
        self.supplier.currentIndexChanged.connect(self._basket_changed)
        self._basket_changed()
        if not self.baskets:
            self.notice.show_message("لا توجد كميات متبقية للاستلام في هذا الاعتماد.")
        elif not session.can("purchases.post"):
            self.notice.show_message("ترحيل فواتير الشراء يحتاج صلاحية الشراء.")

    def _basket_changed(self, *_):
        if not self.baskets:
            return
        basket = self.baskets[max(self.supplier.currentIndex(), 0)]
        base = 'الفاتورة' if basket['payment_from'] == 'invoice_date' else 'الاستلام'
        self.terms.setText(f"{basket['payment_days']} يومًا من {base}" if basket['payment_days'] else 'مستحق فورًا')
        self.model.load(basket["lines"])
        self.refresh_preview()

    def _invoice_changed(self, *_):
        self.reviewed.setChecked(False)
        self._enable_post()

    def _enable_post(self):
        self.financial_button.setEnabled(bool(self.preview))
        self.post_button.setEnabled(bool(self.preview) and self.reviewed.isChecked()
                                    and bool(self.invoice_no.text().strip())
                                    and self.session.can('purchases.post'))
        self.post_button.setToolTip('راجع المعاينة وأدخل رقم الفاتورة وكمية الاستلام الفعلية'
                                    if not self.post_button.isEnabled() else 'ترحيل فاتورة الاستلام')

    def refresh_preview(self, *_):
        self.reviewed.setChecked(False)
        self.preview = None
        self.summary.setToolTip('')
        if not self.baskets:
            self._enable_post()
            return
        if not self.model.receipts():
            self.summary.setText('أدخل كمية البضاعة التي وصلت فعليًا.')
            self.notice.show_message('')
            self._enable_post()
            return
        try:
            self.preview = rfq_purchase.preview(self.session.con, self.session.user,
                award_id=self.award_id, quote_id=self.supplier.currentData(),
                receipts=self.model.receipts(), dots=self.model.typed_dots(),
                invoice_date=self.invoice_date.text().strip(), received_date=self.received_date.text().strip())
            p = self.preview
            difference = (f"\nالحصة النسبية من الاعتماد: {ltr(fmt(p['approved_delivery']))} ج.م · "
                f"الفرق عنها: {ltr(fmt(p['difference']))} ج.م" if p['difference'] else '')
            self.summary.setToolTip('الحصة النسبية مرجع يقسم إجمالي السطر المعتمد على كميته؛ '
                'المستحق يحسب شرائح الأسعار الفعلية للدفعة مع الخصم والشحن والضريبة. '
                'قد يختلف المبلغان بسبب الشرائح وتوزيع الحصص والتقريب، وليس الفرق كله تقريبًا.')
            self.summary.setText(f"هذه الدفعة: المستحق {ltr(fmt(p['payable']))} ج.م · "
                f"التكلفة الاقتصادية {ltr(fmt(p['economic']))} ج.م{difference}\n"
                f"حصة الخصم {ltr(fmt(p['discount']))} ج.م · حصة الشحن {ltr(fmt(p['freight']))} ج.م · "
                f"الضريبة {ltr(fmt(p['tax']))} ج.م · {BASIS[p['price_mode']]}\n"
                'راجع مطابقة الفاتورة قبل الترحيل.')
            self.notice.show_message('')
        except (ValueError, DatabaseFailure) as error:
            self.summary.setText('تعذرت معاينة الفاتورة؛ لم تُرحّل أي حركة.')
            self.notice.show_message(str(error))
        self._enable_post()

    def financial_rows(self):
        if not self.preview:
            return ()
        names = {line['id']:line['item'] for line in self.model.lines}
        return tuple((self.supplier.currentText(), names[line.owner], BASIS[self.preview['price_mode']], line)
                     for line in self.preview['financial_lines'])

    def show_financial_details(self, *_):
        from morv.ui.rfq_financial_details import FinancialDetailsDialog
        self.editor.finish()
        if not self.session.can('purchases.rfq.view'):
            self.notice.show_message('لا تملك صلاحية عرض التفاصيل المالية')
            return
        rows = self.financial_rows()
        if not rows:
            self.notice.show_message('أدخل الكميات المستلمة واحسب المعاينة أولًا')
            return
        FinancialDetailsDialog('التفاصيل المالية للاستلام الحالي', rows, self.preview['economic'],
                               self.preview['payable'], self).exec()

    def save(self):
        self.editor.finish()
        self._enable_post()
        if not self.baskets or not self.post_button.isEnabled():
            return
        basket = self.baskets[max(self.supplier.currentIndex(), 0)]
        try:
            self.saved = rfq_purchase.convert(
                self.session.con, self.session.user, award_id=self.award_id, quote_id=basket["quote_id"],
                request_key=self._key, supplier_invoice_no=self.invoice_no.text(),
                invoice_date=self.invoice_date.text().strip(), received_date=self.received_date.text().strip(),
                receipts=self.model.receipts(), dots=self.model.typed_dots(),
                expected_preview=self.preview['token'])
        except (ValueError, DatabaseFailure) as error:
            try:
                current = {b['quote_id']:b['lines'] for b in rfq_purchase.receivable(
                    self.session.con,self.session.user,self.award_id)}
                for item in self.baskets:
                    item['lines'] = current.get(item['quote_id'],[{**line,'remaining':0} for line in item['lines']])
                self.model.load(basket['lines'],keep_values=True)
            except (ValueError, DatabaseFailure):
                pass
            self.refresh_preview()
            self.notice.show_message(str(error))
            return
        self.accept()
