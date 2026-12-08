"""Shared amount-or-percent discount input, retaining the purchase control's behavior."""
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QPushButton, QWidget

from morv.ui.widgets import ltr_edit, muted


class AmountOrPercentRow(QWidget):
    def __init__(self, label="", placeholder="0.00", *, percent_only=False):
        super().__init__()
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        if label:
            h.addWidget(muted(label))
        self.edit = ltr_edit(placeholder)
        h.addWidget(self.edit, 1)
        self.unit_button = unit_btn = QPushButton("%" if percent_only else "ج.م")
        unit_btn.setObjectName("stepperBtn")
        unit_btn.setCheckable(True)
        unit_btn.setFixedWidth(34)
        if percent_only:
            unit_btn.setProperty("percentToggle", True)
            unit_btn.setAccessibleName("الخصم بالنسبة المئوية")
            unit_btn.setToolTip("مفعّل: نسبة مئوية؛ غير مفعّل: مبلغ")
        else:
            unit_btn.setToolTip("بالمبلغ أو كنسبة من قيمة السطر")
            unit_btn.toggled.connect(lambda on, b=unit_btn: b.setText("%" if on else "ج.م"))
        h.addWidget(unit_btn)


def amount_or_percent_row(label: str = "", placeholder: str = "0.00", *,
                          percent_only: bool = False) -> tuple[QWidget, QLineEdit, QPushButton]:
    row = AmountOrPercentRow(label, placeholder, percent_only=percent_only)
    return row, row.edit, row.unit_button
