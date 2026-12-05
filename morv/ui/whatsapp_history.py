"""Shared manual handoff logging and party contact history."""
from morv.core.text import ltr
from morv.core.whatsapp import WhatsAppError
from morv.infra import whatsapp_history
from morv.ui.document_table import DocumentTableDialog
from morv.ui.table_model import TupleModel
from morv.ui.widgets import ask, icon_button, info, muted

_STATUS = {"opened": "تم طلب فتح المحادثة", "failed": "تعذر الفتح",
           "confirmed": "أُرسل بتأكيد الموظف", "unknown": "نتيجة الفتح غير معروفة"}
_KINDS = {"sale": "فاتورة بيع", "sale_quote": "عرض سعر", "customer_statement": "كشف حساب عميل",
          "supplier_statement": "كشف حساب مورد", "installment_reminder": "تذكير قسط",
          "customer_receipt": "سند قبض", "installment_receipt": "إيصال تحصيل قسط",
          "sale_return": "مرتجع بيع", "purchase_return": "مرتجع مشتريات"}


def handoff(session, data, open_url, notice, success_text):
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
    return whatsapp_history.can_view(session.con, session.user, kind)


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
        self.body.addWidget(muted("طلب فتح واتساب لا يثبت الإرسال أو وصول الرسالة. التأكيد مسؤولية الموظف."))
        self.count = muted("")
        self.body.addWidget(self.count)
        self.model = TupleModel([
            ("الوقت", lambda r: ltr(r.at)), ("الموظف", lambda r: r.username),
            ("المستند", lambda r: _KINDS[r.kind]), ("المرجع", lambda r: ltr(r.reference)),
            ("آخر 4 أرقام", lambda r: ltr(r.phone_suffix)), ("الحالة", lambda r: _STATUS[r.status]),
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
        self.reload()

    def selected(self):
        selection = self.view.selectionModel().selectedRows()
        return self.model.rows[selection[0].row()] if len(selection) == 1 else None

    def update_selection(self, *_args):
        row = self.selected()
        self.confirm_button.setEnabled(bool(row and row.status == "opened" and row.user_id == self.session.user.id))
        self.detail.setText(f"وقت تأكيد الإرسال: {ltr(row.confirmed_at)}" if row and row.confirmed_at
                            else "حدّد محاولة لتسجيل تأكيد الإرسال إن كنت قد أرسلت الرسالة.")

    def reload(self):
        self.notice.show_message("")
        self.view.clearSelection()
        self.model.reset_rows([])
        try:
            rows = whatsapp_history.history(self.session.con, self.session.user, self.kind, self.party_id,
                                            offset=self.offset)
        except WhatsAppError as error:
            self.notice.show_message(str(error))
            rows = ()
        self.model.reset_rows(rows)
        self.count.setText(f"النتائج {self.offset + 1} — {self.offset + len(rows)}" if rows else "لا توجد نتائج")
        self.previous.setEnabled(self.offset > 0)
        self.next.setEnabled(len(rows) == 100)
        self.update_selection()
        self.view.columns.schedule()

    def move_page(self, delta):
        self.offset = max(0, self.offset + delta)
        self.reload()

    def confirm_selected(self):
        row = self.selected()
        if not row or not self.confirm_button.isEnabled():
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
        info(parent, "واتساب", "لا تملك صلاحية الاطلاع على سجل التواصل", error=True)
        return
    dlg = WhatsAppHistoryDialog(session, kind, party_id, name, parent)
    try:
        dlg.exec()
    finally:
        dlg.deleteLater()
