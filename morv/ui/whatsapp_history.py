"""Shared WhatsApp handoff and unified party communication history."""
from PySide6.QtWidgets import QComboBox

from morv.core.email_policy import EmailError
from morv.core.text import ltr
from morv.core.whatsapp import WhatsAppError
from morv.infra import communication_history, email_documents, whatsapp_history
from morv.ui.document_table import DocumentTableDialog
from morv.ui.table_model import TupleModel
from morv.ui.widgets import ask, field, icon_button, info, muted

_STATUS = {"opened": "تم طلب فتح المحادثة", "failed": "تعذر الفتح",
           "confirmed": "أُرسل بتأكيد الموظف", "unknown": "نتيجة الفتح غير معروفة"}
_KINDS = {"purchase_request": "طلب شراء", "sale": "فاتورة بيع", "sale_quote": "عرض سعر", "customer_statement": "كشف حساب عميل",
          "supplier_statement": "كشف حساب مورد", "installment_reminder": "تذكير قسط",
          "customer_receipt": "سند قبض", "installment_receipt": "إيصال تحصيل قسط",
          "sale_return": "مرتجع بيع", "purchase_return": "مرتجع مشتريات",
          "supplier_offer": "تأكيد عرض المورد", "supplier_award": "بيان اعتماد مورد"}

_EMAIL_STATUS = {"accepted": "قبله خادم البريد", "rejected": "رفضه خادم البريد",
                 "not_sent": "لم يُرسل", "unknown": "نتيجة الإرسال غير مؤكدة", "pending": "محاولة قائمة"}
_CHANNEL = {"whatsapp": "واتساب", "email": "البريد الإلكتروني"}


def _document_label(row):
    return _KINDS[row.kind] if row.channel == "whatsapp" else email_documents.KINDS[row.kind][2]


def _status_label(row):
    return (_STATUS if row.channel == "whatsapp" else _EMAIL_STATUS)[row.status]


def handoff(session, data, open_url, notice, success_text):
    if session.trial_demo:
        notice.show_message("لا يُرسل التواصل الخارجي من مساحة البيانات الوهمية")
        return
    if session.readonly:
        notice.show_message("انتهت صلاحية الترخيص؛ البيانات للقراءة فقط")
        return
    by = session.user
    try:
        attempt = whatsapp_history.begin(session.con, by, data)
    except WhatsAppError as error:
        notice.show_message(str(error))
        return
    try:
        opened = bool(open_url())
    except RuntimeError:
        notice.show_message("نتيجة فتح واتساب غير معروفة؛ تحقق من المحادثة قبل إعادة المحاولة")
        return
    try:
        whatsapp_history.finish(session.con, by, attempt, opened)
    except WhatsAppError:
        notice.show_message("تعذر حفظ نتيجة فتح واتساب؛ تحقق من المحادثة قبل إعادة المحاولة")
        return
    if opened:
        notice.show_message(success_text, "success")
    else:
        notice.show_message("تعذر فتح واتساب؛ تحقق من المتصفح أو التطبيق")


def can_view_history(session, kind):
    return communication_history.can_view(session.con, session.user, kind)


def last_reminder_text(session, data):
    try:
        rows = whatsapp_history.history(session.con, session.user, "customer", data.customer_id,
                                        reminder=(data.contract_id, data.row.no), limit=1)
    except WhatsAppError:
        return "تعذر تحديث سجل التواصل"
    if not rows:
        return "آخر تواصل لهذا القسط: لا توجد محاولة مسجلة"
    return f"آخر تواصل لهذا القسط: {ltr(rows[0].at)} · {_STATUS[rows[0].status]}"


class WhatsAppHistoryDialog(DocumentTableDialog):
    def __init__(self, session, kind, party_id, name, parent=None):
        super().__init__(f"سجل التواصل — {name}", parent)
        self.session, self.kind, self.party_id, self.offset = session, kind, party_id, 0
        self.body.addWidget(muted("قبول البريد لدى الخادم أو فتح واتساب لا يثبت وصول الرسالة."))
        self.channel = QComboBox()
        self.channel.addItem("كل وسائل التواصل", "all")
        available = communication_history.channels(session.con, session.user, kind)
        for channel in available:
            self.channel.addItem(_CHANNEL[channel], channel)
        if len(available) > 1:
            self.body.addWidget(field("وسيلة التواصل", self.channel))
        else:
            self.channel.hide()
            self.channel.setParent(self)
        self.count = muted("")
        self.body.addWidget(self.count)
        self.model = TupleModel([
            ("الوقت", lambda r: ltr(r.at)), ("الموظف", lambda r: r.username),
            ("المستند / الوسيلة", lambda r: f"{_document_label(r)} · {_CHANNEL[r.channel]}"),
            ("المرجع", lambda r: ltr(r.reference)),
            ("المستلم", lambda r: ltr(r.destination)), ("الحالة", _status_label),
        ])
        self.view = self.read_only_table(self.model, self.body, {0: 2, 1: 1, 2: 2, 3: 2, 4: 1, 5: 2})
        self.detail = muted("")
        self.body.addWidget(self.detail)
        self.confirm_button = icon_button("تأكيد الإرسال", "fa6-check")
        self.confirm_button.setAutoDefault(False)
        self.confirm_button.clicked.connect(self.confirm_selected)
        self.previous = icon_button("السابق", "fa6-chevron-right")
        self.next = icon_button("التالي", "fa6-chevron-left")
        self.previous.clicked.connect(lambda: self.move_page(-100))
        self.next.clicked.connect(lambda: self.move_page(100))
        for button in (self.confirm_button, self.previous, self.next):
            self.add_footer_widget(button)
        self.add_close_footer()
        self.view.selectionModel().selectionChanged.connect(self.update_selection)
        self.channel.currentIndexChanged.connect(self.change_channel)
        self.reload()

    def selected(self):
        selection = self.view.selectionModel().selectedRows()
        return self.model.rows[selection[0].row()] if len(selection) == 1 else None

    def update_selection(self, *_args):
        row = self.selected()
        self.confirm_button.setEnabled(bool(row and row.channel == "whatsapp" and row.status == "opened"
                                            and row.user_id == self.session.user.id))
        if row and row.channel == "email":
            self.detail.setText("نطاق بريد المستلم فقط؛ قبول الخادم لا يثبت وصول الرسالة.")
        elif row and row.confirmed_at:
            self.detail.setText(f"وقت تأكيد الإرسال: {ltr(row.confirmed_at)}")
        elif row:
            self.detail.setText("تأكيد الإرسال متاح للموظف الذي فتح محادثة واتساب.")
        else:
            self.detail.setText("حدّد محاولة لعرض تفاصيل حالتها.")

    def reload(self):
        self.notice.show_message("")
        self.view.clearSelection()
        self.model.reset_rows([])
        try:
            rows = communication_history.history(self.session.con, self.session.user, self.kind, self.party_id,
                                                 channel=self.channel.currentData(), offset=self.offset)
        except EmailError as error:
            self.notice.show_message(str(error))
            rows = ()
        self.model.reset_rows(rows)
        self.count.setText(f"النتائج {self.offset + 1} — {self.offset + len(rows)}" if rows else "لا توجد نتائج")
        self.previous.setEnabled(self.offset > 0)
        self.next.setEnabled(len(rows) == 100)
        self.update_selection()
        self.view.columns.schedule()

    def change_channel(self, *_args):
        self.offset = 0
        self.reload()

    def move_page(self, delta):
        self.offset = max(0, self.offset + delta)
        self.reload()

    def confirm_selected(self):
        row = self.selected()
        if not row or row.channel != "whatsapp" or not self.confirm_button.isEnabled():
            return
        if not ask(self, "تأكيد الإرسال", "هل أرسلت هذه الرسالة بالفعل من واتساب؟ لا يثبت التأكيد وصولها."):
            return
        try:
            whatsapp_history.confirm(self.session.con, self.session.user, row.id)
        except WhatsAppError as error:
            self.reload()
            self.notice.show_message(str(error))
            return
        self.reload()
        self.notice.show_message("تم تسجيل تأكيد الموظف للإرسال", "success")


def open_history(parent, session, kind, party_id, name):
    if not can_view_history(session, kind):
        info(parent, "سجل التواصل", "لا تملك صلاحية الاطلاع على سجل التواصل", error=True)
        return
    dlg = WhatsAppHistoryDialog(session, kind, party_id, name, parent)
    try:
        dlg.exec()
    finally:
        dlg.deleteLater()
