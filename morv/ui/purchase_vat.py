"""VAT controls shared by full/quick supplier forms and purchase invoice exceptions."""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QPushButton, QScrollArea, QVBoxLayout, QWidget

from morv.core.money import MoneyError, fmt, parse_money
from morv.infra.suppliers import VAT_STATUSES
from morv.ui.adaptive_layout import AdaptiveFields
from morv.ui.widgets import Notice, field, ltr_edit, muted


VAT_MODES = {"unknown": "غير محدد", "none": "بدون ضريبة",
             "exclusive": "غير شاملة الضريبة", "inclusive": "شاملة الضريبة"}


DEDUCTION_OPTIONS = {None: "غير محددة", True: "قابلة للخصم", False: "غير قابلة للخصم — ضمن التكلفة"}


def invoice_vat_control():
    control = _combo(VAT_MODES, "unknown")
    control.setAccessibleName("معاملة ضريبة فاتورة الشراء")
    control.setToolTip("هل تشمل أسعار فاتورة المورد ضريبة القيمة المضافة؟")
    return control


def _combo(options, selected):
    combo = QComboBox()
    for key, label in options.items():
        combo.addItem(label, key)
    combo.setCurrentIndex(combo.findData(selected))
    return combo


class SupplierVatFields:
    """Shared controls installed into the host's existing layout and label style."""

    def __init__(self, layout, supplier=None, *, side_by_side=False, trailing_field=None):
        self.layout = layout
        self.status = _combo(VAT_STATUSES, supplier.vat_status if supplier else "unknown")
        self.prices = _combo({False: "غير شامل الضريبة", True: "شامل الضريبة"},
                             supplier.vat_prices_inclusive if supplier else True)
        self.deduction = _combo(DEDUCTION_OPTIONS, supplier.vat_deductible if supplier else None)
        if isinstance(layout, QFormLayout):
            layout.addRow("القيمة المضافة", self.status)
            layout.addRow("أساس السعر", self.prices)
            layout.addRow("قابلية الخصم الافتراضية", self.deduction)
        else:
            self.deduction_field = field("قابلية الخصم الافتراضية", self.deduction)
            status_field = field("القيمة المضافة", self.status)
            self.prices_field = field("أساس السعر", self.prices)
            if side_by_side:
                layout.addWidget(AdaptiveFields([status_field, self.prices_field]))
            else:
                layout.addWidget(status_field)
                layout.addWidget(self.prices_field)
            if trailing_field is None:
                layout.addWidget(self.deduction_field)
            else:
                layout.addWidget(AdaptiveFields([self.deduction_field, trailing_field],
                                                minimum_width=0, fit_individual_columns=True))
        self.status.currentIndexChanged.connect(self._refresh)
        self._refresh()

    def _refresh(self, *_args):
        visible = self.status.currentData() == "registered"
        if isinstance(self.layout, QFormLayout):
            self.layout.setRowVisible(self.prices, visible)
            self.layout.setRowVisible(self.deduction, visible)
        else:
            self.prices_field.setVisible(visible)
            self.deduction_field.setVisible(visible)

    def values(self):
        return dict(vat_status=self.status.currentData(),
                    vat_prices_inclusive=bool(self.prices.currentData()),
                    vat_deductible=self.deduction.currentData() if self.status.currentData() == "registered" else None)


class PurchaseVatDetails(QWidget):
    """An expandable, bounded editor; only Apply changes the invoice draft."""

    def __init__(self, current_tax, freight_taxable, default_deductible, apply, cancel, parent=None):
        super().__init__(parent)
        body = QVBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        self.notice = Notice()
        body.addWidget(self.notice)
        self.freight = QCheckBox("الشحن خاضع للضريبة حسب الفاتورة")
        self.freight.setChecked(freight_taxable)
        self._current_tax = current_tax
        self._editors = {}
        body.addWidget(self.freight)

        scroller = self.scroll = QScrollArea()
        scroller.setWidgetResizable(True)
        scroller.setMaximumHeight(132)
        line_box = QWidget()
        box = QVBoxLayout(line_box)
        box.setContentsMargins(0, 0, 0, 0)
        note = muted("حدد قابلية الخصم حسب الفاتورة. لا يكفي تسجيل المورد وحده.")
        note.setWordWrap(True)
        box.addWidget(note)
        self.bulk = _combo(DEDUCTION_OPTIONS, default_deductible)
        self.bulk.setAccessibleName("قابلية الخصم لكل الأصناف")
        self.bulk_controls = QWidget()
        bulk_row = QHBoxLayout(self.bulk_controls)
        bulk_row.setContentsMargins(0, 0, 0, 0)
        bulk_row.addWidget(self.bulk, 1)
        apply_all = QPushButton("تطبيق على الكل")
        apply_all.clicked.connect(lambda: self._apply_all(self.bulk.currentData()))
        bulk_row.addWidget(apply_all)
        box.addWidget(self.bulk_controls)
        self.bulk_controls.hide()
        self._line_rows = QVBoxLayout()
        box.addLayout(self._line_rows)
        scroller.setWidget(line_box)
        body.addWidget(scroller)
        footer = QHBoxLayout()
        self.apply_btn = QPushButton("اعتماد التفاصيل")
        self.apply_btn.clicked.connect(apply)
        footer.addWidget(self.apply_btn)
        cancel_btn = QPushButton("إلغاء تعديل التفاصيل")
        cancel_btn.clicked.connect(cancel)
        footer.addWidget(cancel_btn)
        body.addLayout(footer)

    @property
    def editors(self):
        return [(row, rate_edit, deduction) for row, _, _, rate_edit, deduction in self._editors.values()]

    def sync_rows(self, rows):
        active = {id(row) for row in rows}
        for key in self._editors.keys() - active:
            _, widget, _, _, _ = self._editors.pop(key)
            self._line_rows.removeWidget(widget)
            widget.hide()
            widget.deleteLater()
        ordered = {}
        for i, row in enumerate(rows):
            key = id(row)
            entry = self._editors.get(key)
            if entry is None:
                entry = self._make_editor(row)
            _, widget, label, _, _ = entry
            if self._line_rows.indexOf(widget) != i:
                self._line_rows.insertWidget(i, widget)
            label.setText(f"{i + 1}. {row['name']}")
            ordered[key] = entry
        self._editors = ordered
        self.bulk_controls.setVisible(len(ordered) > 1)

    def _make_editor(self, row):
        rate, deductible = self._current_tax(row)
        widget = QWidget()
        box = QVBoxLayout(widget)
        box.setContentsMargins(0, 0, 0, 0)
        label = muted("")
        label.setWordWrap(True)
        box.addWidget(label)
        rate_edit = ltr_edit("0.00")
        rate_edit.setText(fmt(rate) if rate is not None else "")
        deduction = _combo(DEDUCTION_OPTIONS, deductible)
        box.addWidget(AdaptiveFields([field("نسبة الضريبة (%)", rate_edit), field("قابلية الخصم", deduction)],
                                     minimum_width=0, fit_individual_columns=True))
        return row, widget, label, rate_edit, deduction

    def focus_first(self):
        if self.freight.isVisibleTo(self):
            self._focus_control(self.freight)
        elif self.editors:
            self._focus_control(self.editors[0][2])
        else:
            self._focus_control(self.apply_btn)

    def _apply_all(self, value):
        for _, _, deduction in self.editors:
            deduction.setCurrentIndex(deduction.findData(value))

    def _focus_control(self, widget):
        widget.setFocus()
        # Opening the panel or showing a validation message changes both viewports.
        QTimer.singleShot(0, self, self._reveal_focus)

    def _reveal_focus(self):
        target = self.focusWidget()
        if target is None or not target.hasFocus() or not self.isVisible():
            return
        if self.scroll.isAncestorOf(target):
            self.scroll.ensureWidgetVisible(target, 0, target.height() + 4)
        parent = self.parentWidget()
        while parent is not None:
            if isinstance(parent, QScrollArea):
                parent.ensureWidgetVisible(self, 0, 6)
                break
            parent = parent.parentWidget()

    def values(self):
        result = []
        for index, (row, rate_edit, deduction) in enumerate(self.editors, 1):
            try:
                rate = parse_money(rate_edit.text())
                if rate < 0:
                    raise MoneyError("النسبة سالبة")
            except MoneyError as error:
                self._focus_control(rate_edit)
                raise ValueError(f"الصنف {index}: {error}") from error
            eligible = deduction.currentData() if rate else False
            if eligible is None:
                self._focus_control(deduction)
                raise ValueError(f"الصنف {index}: حدد قابلية خصم الضريبة.")
            result.append((row, (rate, eligible)))
        return self.freight.isChecked(), result
