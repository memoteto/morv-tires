"""Shared RFQ commercial field definitions and lossless terms conversion for both editors."""
from dataclasses import replace

from PySide6.QtWidgets import QComboBox, QLineEdit

from morv.core.money import fmt, parse_money
from morv.core.rfq import Discount
from morv.core.text import ltr
from morv.ui.discount_input import amount_or_percent_row
from morv.ui.widgets import ltr_edit

PRICE_MODES = [('unknown', 'غير محدد'), ('none', 'دون ضريبة'),
               ('exclusive', 'الأسعار غير شاملة'), ('inclusive', 'الأسعار شاملة')]
DEFINITIONS = [('freight_amount', 'الشحن', 'money'), ('invoice_discount', 'خصم إجمالي', 'discount'),
               ('payment_method', 'طريقة الدفع', 'text'), ('payment_days', 'مدة السداد (أيام)', 'int'),
               ('lead_days', 'أيام التوريد', 'optional_int'), ('warranty', 'الضمان', 'text'),
               ('notes', 'ملاحظات العرض', 'text'),
               ('unmodeled_conditions', 'شروط تحتاج مراجعة منفصلة', 'text'),
               ('minimum_order', 'الحد الأدنى للطلب', 'money'),
               ('free_freight_at', 'حد الشحن المجاني — فارغ دون شرط', 'optional_money')]
BASES = [('after_line_price', 'السعر قبل خصم السلة'), ('after_line_ex_vat', 'الصافي قبل خصم السلة'),
         ('after_order_price', 'السعر بعد خصم السلة'), ('after_order_ex_vat', 'الصافي بعد خصم السلة')]
CHOICES = {
    'freight_basis': [('qty', 'بالكمية'), ('value', 'بالقيمة'), ('manual', 'حصص يدوية')],
    'freight_scope': [('per_order', 'مرة للطلب'), ('per_delivery', 'لكل تسليم')],
    'freight_taxable': [(False, 'الشحن غير خاضع'), (True, 'الشحن خاضع')],
    'discount_basis': [('after_line_price', 'السعر بعد خصم السطر'), ('gross_price', 'السعر الإجمالي الخام')],
    'payment_from': [('invoice_date', 'تاريخ الفاتورة'), ('received_date', 'تاريخ الاستلام')],
    'freight_threshold_basis': BASES, 'minimum_order_basis': BASES,
    'invoice_discount_kind': [('amount', 'مبلغ خصم إجمالي'), ('percent', 'نسبة خصم إجمالي %')],
}
CAPTIONS = dict(freight_basis='توزيع الشحن', freight_scope='نطاق الشحن', freight_taxable='ضريبة الشحن',
                discount_basis='أساس الخصم', payment_from='بداية الأجل',
                freight_threshold_basis='أساس حد الشحن', minimum_order_basis='أساس الحد الأدنى',
                invoice_discount_kind='نوع الخصم الإجمالي')


def order_tier_rows(terms):
    if not terms.order_tiers:
        return []
    rows = [('أساس شرائح الخصم', dict(BASES)[terms.tier_basis])]
    for tier in terms.order_tiers:
        discount = ltr(fmt(tier.discount.value) + '%') if tier.discount.kind == 'percent' else (
            ltr(fmt(tier.discount.value)) + ' ج.م')
        rows.append(('شريحة خصم', f'من {ltr(str(tier.minimum_qty))} وحدة و'
                     f'{ltr(fmt(tier.minimum_value))} ج.م: {discount}'))
    return rows


def combo(options):
    widget = QComboBox()
    for value, label in options:
        widget.addItem(label, value)
    return widget


def term_fields(terms, *, symbol_discount=False):
    editors, entries = {}, []
    for name, caption, kind in DEFINITIONS:
        value = terms.invoice_discount.value if name == 'invoice_discount' else getattr(terms, name)
        if symbol_discount and name == 'invoice_discount':
            row, editor, unit = amount_or_percent_row()
            editor.setText(fmt(value))
            unit.setChecked(terms.invoice_discount.kind == 'percent')
            editors[name] = (editor, kind)
            editors['invoice_discount_kind'] = (unit, 'toggle')
            entries.append((caption, row))
            continue
        editor = ltr_edit() if kind != 'text' else QLineEdit()
        editor.setText('' if value is None else fmt(value) if 'money' in kind or kind == 'discount' else str(value))
        editors[name] = (editor, kind)
        entries.append((caption, editor))
    for name, options in CHOICES.items():
        if symbol_discount and name == 'invoice_discount_kind':
            continue
        editor = combo(options)
        value = terms.invoice_discount.kind if name == 'invoice_discount_kind' else getattr(terms, name)
        editor.setCurrentIndex(editor.findData(value))
        editors[name] = (editor, 'combo')
        entries.append((CAPTIONS[name], editor))
    return editors, entries


def read_terms(base, mode, editors):
    values = {}
    for name, (editor, kind) in editors.items():
        if kind == 'combo':
            values[name] = editor.currentData()
        elif kind == 'toggle':
            values[name] = 'percent' if editor.isChecked() else 'amount'
        elif kind == 'text':
            values[name] = editor.text()
        elif kind.startswith('optional') and not editor.text().strip():
            values[name] = None
        elif kind in ('int', 'optional_int'):
            values[name] = int(editor.text())
        else:
            values[name] = parse_money(editor.text() or '0')
    values['invoice_discount'] = Discount(values.pop('invoice_discount_kind'), values['invoice_discount'])
    return replace(base, price_mode=mode, **values)
