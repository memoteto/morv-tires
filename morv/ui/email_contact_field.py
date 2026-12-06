"""Shared optional email field with explicit consent reset whenever the address changes."""
from PySide6.QtWidgets import QCheckBox, QVBoxLayout, QWidget

from morv.ui.widgets import field, ltr_edit


class EmailContactField(QWidget):
    def __init__(self, party=None):
        super().__init__()
        self.original = (party.email or "", bool(party.email_ok)) if party else None
        self.address = ltr_edit("name@example.com")
        self.address.setMaxLength(254)
        self.address.setText(self.original[0] if self.original else "")
        self.consent = QCheckBox("موافقة على إرسال المستندات بالبريد")
        self.consent.setChecked(bool(self.original and self.original[1]))
        self.consent.setEnabled(bool(self.address.text().strip()))
        self.address.textChanged.connect(self._changed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(field("البريد الإلكتروني (اختياري)", self.address))
        layout.addWidget(self.consent)

    def _changed(self, text):
        self.consent.setChecked(False)
        self.consent.setEnabled(bool(text.strip()))

    def values(self):
        return self.address.text(), self.consent.isChecked()

    def save_options(self):
        if self.original is None:
            return {}
        return {"expected_email": self.original, "email_confirmed": self.consent.isChecked()}
