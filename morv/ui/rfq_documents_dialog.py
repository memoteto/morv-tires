"""Chooser for the documents prepared for an RFQ supplier: PDF, Excel template or WhatsApp text."""
from morv.ui.modal import Modal
from morv.ui.widgets import icon_button, muted


class SupplierDocumentsDialog(Modal):
    def __init__(self, whatsapp_ready: bool, parent=None):
        super().__init__("مستندات المورد", parent)
        self.choice = None
        pdf = icon_button("تصدير PDF للمورد", "fa6-calendar")
        template = icon_button("قالب Excel لعرض السعر", "fa6-boxes-stacked")
        text = icon_button("نص واتساب للمورد", "chat")
        text.setEnabled(whatsapp_ready)
        pdf.clicked.connect(lambda: self.pick("pdf"))
        template.clicked.connect(lambda: self.pick("template"))
        text.clicked.connect(lambda: self.pick("whatsapp"))
        for button in (pdf, template, text):
            self.body.addWidget(button)
        if not whatsapp_ready:
            self.body.addWidget(muted("نص واتساب يتطلب تفعيل النوع وموافقة سارية لرقم مورد مدعو."))
        self.add_close_footer()

    def pick(self, choice):
        self.choice = choice
        self.accept()
