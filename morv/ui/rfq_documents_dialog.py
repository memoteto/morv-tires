"""Chooser for the documents prepared for an RFQ supplier: PDF export or WhatsApp text."""
from morv.ui.modal import Modal
from morv.ui.widgets import icon_button, muted


class SupplierDocumentsDialog(Modal):
    def __init__(self, whatsapp_ready: bool, parent=None):
        super().__init__("مستندات المورد", parent)
        self.choice = None
        pdf = icon_button("تصدير PDF للمورد", "fa6-calendar")
        text = icon_button("نص واتساب للمورد", "chat")
        text.setEnabled(whatsapp_ready)
        pdf.clicked.connect(lambda: self.pick("pdf"))
        text.clicked.connect(lambda: self.pick("whatsapp"))
        for button in (pdf, text):
            self.body.addWidget(button)
        if not whatsapp_ready:
            self.body.addWidget(muted("نص واتساب يتطلب تفعيل النوع وموافقة سارية لرقم مورد مدعو."))
        self.add_close_footer()

    def pick(self, choice):
        self.choice = choice
        self.accept()
