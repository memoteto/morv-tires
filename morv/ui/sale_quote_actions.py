"""State confirmation and revision history for saved sales quotations."""
from uuid import uuid4

from PySide6.QtCore import QItemSelectionModel
from PySide6.QtWidgets import QLineEdit

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import sale_quotes
from morv.ui.document_table import DocumentTableDialog
from morv.ui.modal import Modal
from morv.ui.sale_quotes_page import STATE_LABELS
from morv.ui.table_model import TupleModel
from morv.ui.widgets import field, icon_button, muted

STATE_ACTIONS = {"sent": "تأكيد إرسال العرض", "accepted": "تسجيل موافقة العميل",
                 "rejected": "تسجيل رفض العميل", "cancelled": "إلغاء عرض السعر"}

_DEFAULT_REASONS = {"sent": "أكد الموظف إرسال العرض", "accepted": "وافق العميل على العرض",
                    "rejected": "رفض العميل العرض"}


class QuoteStateDialog(Modal):
    def __init__(self, session, quote, target, parent=None):
        super().__init__(STATE_ACTIONS[target], parent, size="small")
        self.session, self.quote, self.target = session, quote, target
        self.key = uuid4().hex
        self.body.addWidget(muted(ltr(quote["number"]) + " · " + quote["customer"]["name"]))
        if target == "sent":
            self.body.addWidget(muted("هل أرسلت العرض للعميل بالفعل؟"))
        self.reason = QLineEdit(_DEFAULT_REASONS.get(target, ""))
        self.reason.setMaxLength(2000)
        self.body.addWidget(field("السبب", self.reason))
        self.save_btn = self.add_footer("تأكيد", self.save, danger=target == "cancelled")

    def save(self):
        reason = self.reason.text().strip()
        if not reason:
            self.notice.show_message("اكتب السبب")
            self.reason.setFocus()
            return
        self.save_btn.setEnabled(False)
        try:
            sale_quotes.set_state(self.session.con, self.session.user, quote_id=self.quote["quote_id"],
                                  expected_revision=self.quote["revision_id"], request_key=self.key,
                                  state=self.target, reason=reason, expected_state=self.quote["state"])
        except sale_quotes.QuoteError as error:
            self.notice.show_message(str(error))
        else:
            self.accept()
        finally:
            self.save_btn.setEnabled(True)


STORAGE_ACTIONS = {"trash": "حذف المسودة", "archive": "نقل إلى الأرشيف", "active": "استعادة إلى القائمة"}
_STORAGE_NOTES = {
    "trash": "يُنقل العرض إلى المحذوفات دون حذف نهائي. يمكنك استعادته لاحقًا.",
    "archive": "يُنقل العرض إلى الأرشيف دون تغيير حالته أو بياناته.",
    "active": "يعود العرض إلى القائمة دون تغيير حالته أو تاريخ صلاحيته.",
}


class QuoteStorageDialog(Modal):
    def __init__(self, session, quote, target, parent=None):
        super().__init__(STORAGE_ACTIONS[target], parent, size="small")
        self.session, self.quote, self.target = session, quote, target
        self.key = uuid4().hex
        label = muted(ltr(quote["number"]) + " · " + quote["customer"]["name"])
        label.setWordWrap(True)
        self.body.addWidget(label)
        description = muted(_STORAGE_NOTES[target])
        description.setWordWrap(True)
        self.body.addWidget(description)
        self.reason = QLineEdit()
        self.reason.setMaxLength(2000)
        self.body.addWidget(field("السبب", self.reason))
        self.save_btn = self.add_footer("تأكيد", self.save, danger=target == "trash")

    def save(self):
        reason = self.reason.text().strip()
        if not reason:
            self.notice.show_message("اكتب السبب")
            self.reason.setFocus()
            return
        self.save_btn.setEnabled(False)
        try:
            sale_quotes.move_quote(
                self.session.con, self.session.user, quote_id=self.quote["quote_id"],
                expected_revision=self.quote["revision_id"], expected_state=self.quote["state"],
                expected_storage_event=self.quote["storage_event_id"], request_key=self.key,
                location=self.target, reason=reason)
        except sale_quotes.QuoteError as error:
            self.notice.show_message(str(error))
        else:
            self.accept()
        finally:
            self.save_btn.setEnabled(True)


class QuoteHistoryDialog(DocumentTableDialog):
    def __init__(self, session, quote_id, parent=None):
        super().__init__("سجل الإصدارات والحالات", parent)
        self.session, self.quote_id = session, quote_id
        self.model = TupleModel([
            ("الإصدار", lambda r: ltr(str(r[1]))), ("التاريخ", lambda r: ltr(r[2])),
            ("صالح حتى", lambda r: ltr(r[3])), ("الإجمالي", lambda r: ltr(fmt(r[4]))),
            ("الحالة المسجلة", lambda r: STATE_LABELS[r[6]]), ("سبب التعديل", lambda r: r[5]),
        ])
        self.view = self.read_only_table(self.model, self.body, {0: 1, 1: 2, 2: 2, 3: 2, 4: 2, 5: 3})
        self.model.reset_rows(sale_quotes.history(session.con, session.user, quote_id))
        self.events = TupleModel([("الحالة", lambda r: STATE_LABELS[r[0]]),
                                  ("السبب", lambda r: r[1]), ("التاريخ", lambda r: ltr(r[3]))])
        self.body.addWidget(muted("تغييرات الحالة للإصدار المحدد"))
        self.event_view = self.read_only_table(self.events, self.body, {0: 2, 1: 4, 2: 3})
        self.preview_btn = icon_button("معاينة الإصدار", "fa6-eye")
        self.preview_btn.setEnabled(False)
        self.preview_btn.clicked.connect(self.preview)
        self.add_footer_widget(self.preview_btn)
        self.add_close_footer()
        self.view.selectionModel().selectionChanged.connect(self.select)
        if self.model.rows:
            self.view.selectionModel().select(
                self.model.index(0, 0), QItemSelectionModel.SelectionFlag.ClearAndSelect |
                QItemSelectionModel.SelectionFlag.Rows)

    def selected(self):
        rows = self.view.selectionModel().selectedRows()
        return self.model.rows[rows[0].row()] if len(rows) == 1 else None

    def select(self, *_):
        row = self.selected()
        self.events.reset_rows([])
        self.preview_btn.setEnabled(False)
        if row is None:
            return
        try:
            self.events.reset_rows(sale_quotes.state_history(self.session.con, self.session.user,
                                                            self.quote_id, row[0]))
        except sale_quotes.QuoteError as error:
            self.notice.show_message(str(error))
        else:
            self.preview_btn.setEnabled(True)

    def preview(self):
        from morv.ui.sale_quote_documents import open_document
        row = self.selected()
        if row is not None:
            open_document(self, self.session, self.quote_id, row[0], historical=True)
