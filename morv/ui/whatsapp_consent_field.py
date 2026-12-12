"""One explicit WhatsApp consent checkbox shared by customer and supplier cards."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox

from morv.infra import whatsapp_consents


class ConsentCheckBox(QCheckBox):
    def __init__(self, session, kind, party, primary, alternate=None):
        super().__init__("السماح بواتساب للأرقام المسجلة")
        self.snapshot = (whatsapp_consents.card_state(session.con, session.user, kind, party.id)
                         if party else None)
        self.intent = None
        scope = ("عروض الأسعار والفواتير والمرتجعات وكشوف الحساب وسندات القبض وإيصالات التحصيل "
                 "وتذكيرات الأقساط وعقود التقسيط وملحقاتها وكشوف سدادها (قد تشمل بيانات هوية المشتري والضامن)"
                 if kind == "customer" else "كشوف الحساب وفواتير المشتريات ومرتجعاتها وسندات السداد وطلبات عروض الأسعار وطلبات الشراء")
        self.setToolTip(f"{scope}، دون رسائل تسويقية.")
        if self.snapshot and self.snapshot.partial:
            self.setTristate(True)
            self.setCheckState(Qt.CheckState.PartiallyChecked)
            self.setToolTip(f"موافقات سابقة جزئية. تحديد المربع يؤكد الموافقة على {scope} لجميع الأرقام.")
        else:
            self.setChecked(bool(self.snapshot and self.snapshot.checked))
        self.setEnabled(party is None or party.active)
        self.clicked.connect(self._choose)
        primary.textChanged.connect(self._phone_changed)
        if alternate is not None:
            alternate.textChanged.connect(self._phone_changed)

    def nextCheckState(self):
        checked = self.checkState() != Qt.CheckState.Checked
        self.setTristate(False)
        self.setChecked(checked)

    def _choose(self, checked):
        self.intent = bool(checked)

    def _phone_changed(self, _text):
        self.setTristate(False)
        self.setChecked(False)
        self.intent = False

    def save_options(self):
        options = {"whatsapp_consent": self.intent}
        if self.snapshot is not None:
            options["expected_consent"] = self.snapshot
        return options
