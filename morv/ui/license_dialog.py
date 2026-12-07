"""Device-bound activation and clear license status using the shared modal."""
from PySide6.QtWidgets import QApplication, QHBoxLayout, QPushButton

from morv.core.licensing import LicenseError
from morv.ui.modal import Modal
from morv.ui.widgets import field, icon_button, ltr_edit, muted


def license_summary(gate) -> str:
    try:
        status = gate.status()
    except (LicenseError, OSError):
        return "الترخيص غير متاح — قراءة فقط"
    if status.state == "active":
        if status.license.kind == "permanent":
            return "ترخيص دائم"
        remaining = (status.license.expires_at - status.effective_now + 86399) // 86400
        return f"التجربة: {remaining} يوم متبقٍ"
    if status.state == "expired":
        return "انتهت التجربة — قراءة فقط"
    if status.state == "clock_rollback":
        return "صحّح ساعة الجهاز — قراءة فقط"
    return "الترخيص غير ساري — قراءة فقط"


class LicenseDialog(Modal):
    def __init__(self, gate, parent=None, *, allow_continue=False):
        super().__init__("تفعيل Morv Tires", parent, size="medium")
        self.gate = gate
        self.continue_readonly = False
        self.body.addWidget(muted(license_summary(gate)))
        row = QHBoxLayout()
        self.device = ltr_edit()
        self.device.setText(gate.device)
        self.device.setReadOnly(True)
        self.device.setAccessibleName("رمز الجهاز")
        row.addWidget(self.device, 1)
        copy = QPushButton("نسخ")
        copy.clicked.connect(self.copy_device)
        row.addWidget(copy)
        self.body.addWidget(muted("أرسل رمز الجهاز إلى Morv للحصول على ترخيص تجريبي أو دائم."))
        self.body.addWidget(muted("رمز الجهاز"))
        self.body.addLayout(row)
        self.code = ltr_edit("MORV1.…")
        self.code.setMaxLength(4096)
        self.code.setAccessibleName("رمز التفعيل")
        self.body.addWidget(field("رمز التفعيل", self.code))
        self.body.addWidget(muted("للحصول على الترخيص أو شراء النسخة الدائمة:"))
        contact = ltr_edit()
        contact.setReadOnly(True)
        contact.setText("morv774@gmail.com  |  @mohamed506")
        contact.setAccessibleName("البريد الإلكتروني وتيليجرام")
        self.body.addWidget(contact)
        self.add_footer("تفعيل", self.activate, "إغلاق")
        if allow_continue:
            read = icon_button("متابعة للقراءة", "fa6-eye")
            read.clicked.connect(self.read_only)
            self.add_footer_widget(read)
        self.code.returnPressed.connect(self.activate)

    def copy_device(self):
        QApplication.clipboard().setText(self.gate.device)
        self.notice.show_message("تم نسخ رمز الجهاز", "success")

    def activate(self):
        try:
            self.gate.activate(self.code.text().strip())
        except (LicenseError, OSError) as error:
            self.notice.show_message(str(error))
            return
        self.accept()

    def read_only(self):
        self.continue_readonly = True
        self.reject()
