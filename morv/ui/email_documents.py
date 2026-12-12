"""One reviewed PDF composer and explicit recipient selector for all email documents."""
from dataclasses import replace
from datetime import datetime

from PySide6.QtCore import QDate
from PySide6.QtWidgets import QComboBox, QLineEdit, QWidget, QHBoxLayout

from morv.core.email_policy import EmailError
from morv.core.text import ltr
from morv.core.whatsapp import WhatsAppError
from morv.infra import email_config, email_delivery, email_documents, email_transport
from morv.infra.db.connection import DatabaseFailure
from morv.infra.reports import Table
from morv.infra.whatsapp_attachments import temporary_pdf
from morv.ui import print_doc, printing, report_export, tokens, workers, icons
from morv.ui.modal import Modal, ask, info
from morv.ui.widgets import DateEdit, field, icon_button, ltr_edit, muted, rtl_message_edit


_STATUS = {
    "accepted": "تم الإرسال إلى خادم البريد بنجاح؛ الوصول غير مؤكد",
    "rejected": "رفض خادم البريد الرسالة",
    "not_sent": "لم يُرسل المستند؛ راجع الحساب والاتصال والبيانات",
    "unknown": "نتيجة الإرسال غير مؤكدة؛ تحقق من البريد قبل أي إعادة إرسال",
    "pending": "توجد محاولة إرسال قائمة",
}
_STATEMENT = ("customer_statement", "supplier_statement")


def _render(data):
    if data.ref.kind in ("supplier_offer", "supplier_award"):
        from morv.ui.rfq_print_document import document
        try:
            return document(data.document)
        except ValueError as error:
            raise EmailError(str(error)) from error
    if isinstance(data.document, Table):
        return data.document
    if data.ref.kind == "purchase_request":
        from morv.ui.purchase_request_documents import request_document
        return request_document(data.document)
    if data.ref.kind == "sale":
        return printing.sale_document(data.document, data.shop)
    if data.ref.kind == "sale_quote":
        from morv.ui.sale_quote_documents import quote_document
        return quote_document(data.document)
    if data.ref.kind in ("installment_contract", "installment_bundle"):
        return printing.installment_contract_document(data.document, combined=data.ref.kind == "installment_bundle")
    if data.ref.kind == "installment_original_schedule":
        return printing.installment_schedule_document(data.document)
    if data.ref.kind in ("customer_receipt", "installment_receipt"):
        return printing.receipt_document(data.document)
    if data.ref.kind in ("sale_return", "purchase_return"):
        from morv.ui.whatsapp_documents import return_table
        return return_table(data.document)
    raise EmailError("لا يوجد تصميم مستند معتمد لهذا النوع")


def _identity(data):
    return print_doc.a4_identity(data.shop, show_policy=data.ref.kind == "sale" and data.shop.show_policy)


def _make_pdf(data, document):
    identity = _identity(data)
    if isinstance(document, Table):
        writer = lambda path: report_export.export_pdf(document, path, shop=identity)
    else:
        writer = lambda path: print_doc.write_pdf(identity, document, path, "a4")
    try:
        with temporary_pdf(email_delivery.filename(data).removesuffix(".pdf"), writer) as path:
            if path.stat().st_size > email_transport.MAX_PDF_BYTES:
                raise EmailError("المرفق أكبر من 10 ميجابايت")
            return path.read_bytes()
    except (WhatsAppError, OSError, printing.PrintError) as error:
        raise EmailError("تعذر تجهيز مستند البريد الإلكتروني") from error


class EmailComposeDialog(Modal):
    def __init__(self, session, ref, parent=None):
        data = email_documents.prepare(session.con, session.user, ref)
        subject, body = data.templates()
        super().__init__("إرسال المستند بالبريد الإلكتروني", parent)
        self.session, self.data = session, data
        self.prior = email_delivery.previous(session.con, data)
        self.pdf = None
        self.busy = False
        self._finished_send = False
        self.body.addWidget(muted(f"{data.label} · {ltr(data.number)} · {data.name}"))
        self.recipient = ltr_edit()
        self.recipient.setReadOnly(True)
        self.recipient.setText(data.recipient)
        self.body.addWidget(field("إلى", self.recipient))
        self.body.addWidget(muted(f"من: {ltr(data.config.sender)}"))
        self.subject = QLineEdit(subject)
        self.subject.setMaxLength(500)
        self.body.addWidget(field("الموضوع", self.subject))
        self.message = rtl_message_edit(body)
        self.message.setMinimumHeight(tokens.LAYOUT["print_policy_min_height"])
        self.body.addWidget(field("نص الرسالة", self.message))
        self.review_btn = icon_button("معاينة مرفق PDF", "fa6-eye")
        self.review_btn.clicked.connect(self.review_attachment)
        self.body.addWidget(self.review_btn)
        self.attachment = muted(f"المرفق: {email_delivery.attachment_filename(data)} · لم تتم المعاينة")
        self.attachment.setWordWrap(True)
        self.body.addWidget(self.attachment)
        self.password = ltr_edit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setMaxLength(4096)
        self.password_field = field("كلمة مرور التطبيق", self.password)
        self.body.addWidget(self.password_field)
        self.saved_hint = muted("سيُستخدم اعتماد البريد المحفوظ على هذا الجهاز.")
        self.saved_hint.setWordWrap(True)
        self.body.addWidget(self.saved_hint)
        self._using_saved = bool(email_config.credential_token(session.con))
        self._show_password(not self._using_saved)
        if self.prior:
            self.body.addWidget(muted("آخر محاولة: " + _STATUS[self.prior.status]))
        self.send_btn = self.add_footer("إرسال البريد", self.send)
        self.send_btn.setIcon(icons.icon("fa6-envelope", tokens.ICON_ON_PRIMARY, 18))
        self.cancel_btn = self.footer_layout.itemAt(1).widget()
        self.send_btn.setAutoDefault(False)
        self.send_btn.setEnabled(False)
        self.close_btn.setEnabled(True)

    def _show_password(self, manual):
        self._using_saved = not manual
        self.password_field.setVisible(manual)
        self.saved_hint.setVisible(not manual)

    def _fresh(self):
        if email_documents.prepare(self.session.con, self.session.user, self.data.ref) != self.data:
            raise EmailError("تغيرت بيانات المعاينة؛ أغلق النافذة وأعد فتح المستند")

    def review_attachment(self):
        if self.busy or self._finished_send:
            return
        self.pdf = None
        self.send_btn.setEnabled(False)
        try:
            self._fresh()
            document = _render(self.data)
            pdf = _make_pdf(self.data, document)
            identity = _identity(self.data)
            if isinstance(document, Table):
                dlg = printing.ReportPreview(self, document, identity, datetime.now().strftime("%Y-%m-%d %H:%M"))
            else:
                dlg = printing.PrintPreview(self, identity, document)
                dlg.print_btn.hide()
            try:
                dlg.exec()
            finally:
                dlg.deleteLater()
            self._fresh()
        except (EmailError, DatabaseFailure, OSError, printing.PrintError) as error:
            self.notice.show_message(str(error))
            return
        self.pdf = pdf
        self.attachment.setText(f"المرفق: {email_delivery.attachment_filename(self.data)} · "
                                f"{(len(pdf) + 1023)//1024} كيلوبايت")
        self.send_btn.setEnabled(not self.prior or self.prior.status != "pending")

    def send(self):
        if self.busy or self._finished_send or self.pdf is None:
            return
        try:
            self._fresh()
            subject, body, password = self.subject.text(), self.message.toPlainText(), self.password.text()
            if not password and not self._using_saved:
                raise EmailError("أدخل كلمة مرور تطبيق البريد")
            email_transport.prepare_message(self.data.config, self.data.recipient, subject, body,
                                            pdf=self.pdf, filename=email_delivery.attachment_filename(self.data))
            if email_delivery.previous(self.session.con, self.data) != self.prior:
                raise EmailError("تغير سجل الإرسال؛ أعد فتح المعاينة")
        except (EmailError, DatabaseFailure, ValueError) as error:
            self.notice.show_message(str(error))
            return
        warning = self.prior and self.prior.status in ("accepted", "unknown")
        text = f"إرسال المستند إلى {self.data.name} — {ltr(self.data.recipient)}؟"
        if warning:
            text += "\nسبق قبول الرسالة أو كانت نتيجتها غير مؤكدة. تحقق من البريد أولًا. هل تؤكد إعادة الإرسال؟"
        if not ask(self, "تأكيد إعادة الإرسال" if warning else "تأكيد الإرسال", text, danger=bool(warning)):
            return
        self.password.clear()
        self.busy = True
        self._set_busy(True)
        self.notice.show_message("جارٍ الاتصال بخادم البريد")
        actor, data, pdf, prior = self.session.user, self.data, self.pdf, self.prior
        def run(con):
            if use_saved:
                return email_delivery.send_saved_from_worker(
                    con, actor, data, subject, body, pdf, prior=prior, confirmed=bool(warning))
            return email_delivery.send_from_worker(
                con, actor, data, subject, body, pdf, password, prior=prior, confirmed=bool(warning))

        use_saved = self._using_saved
        workers.run_async(run, self._done, self, self.session.con)

    def _set_busy(self, busy):
        for control in (self.review_btn, self.subject, self.message, self.password, self.close_btn, self.cancel_btn):
            control.setEnabled(not busy)
        self.send_btn.setEnabled(False)

    def _done(self, result, error):
        self.busy = False
        if self._using_saved and result is None and not error:
            self._show_password(True)
            self._set_busy(False)
            self.send_btn.setEnabled(self.pdf is not None and (not self.prior or self.prior.status != "pending"))
            self.notice.show_message("تعذر استخدام كلمة المرور المحفوظة؛ أدخلها يدويًا")
            self.password.setFocus()
            return
        self._finished_send = True
        self.pdf = None
        self._set_busy(False)
        self.review_btn.setEnabled(False)
        self.review_btn.hide()
        self.password.clear()
        self.password_field.hide()
        self.saved_hint.hide()
        self.subject.setReadOnly(True)
        self.message.setReadOnly(True)
        self.send_btn.hide()
        self.cancel_btn.setText("إغلاق")
        if result is None:
            self.notice.show_message("تعذر إتمام العملية؛ راجع سجل الإرسال قبل إعادة المحاولة")
            return
        self.notice.show_message(_STATUS[result.status], "success" if result.status == "accepted" else "warn")

    def reject(self):
        if not self.busy:
            self.password.clear()
            self.pdf = None
            super().reject()

    def closeEvent(self, event):
        if self.busy:
            event.ignore()
        else:
            self.password.clear()
            self.pdf = None
            super().closeEvent(event)


class EmailDocumentPicker(Modal):
    def __init__(self, session, choices, parent=None):
        super().__init__("اختر المستند أو المستلم", parent)
        self.session = session
        self.selected = None
        self.choice = QComboBox()
        self.choice.addItem("اختر المستند", None)
        for ref, label in choices:
            self.choice.addItem(label, ref)
        self.body.addWidget(field("المستند / المورد", self.choice))
        self.dates = QWidget()
        layout = QHBoxLayout(self.dates)
        layout.setContentsMargins(0, 0, 0, 0)
        self.start, self.end = DateEdit(), DateEdit()
        today = QDate.currentDate()
        self.start.setDate(QDate(today.year(), today.month(), 1))
        self.end.setDate(today)
        layout.addWidget(field("من", self.start))
        layout.addWidget(field("إلى", self.end))
        self.body.addWidget(self.dates)
        self.body.addWidget(muted("آخر 100 حركة لكل نوع؛ المستند مرتبط بالسجل المحدد فقط."))
        self.next_btn = self.add_footer("متابعة إلى المعاينة", self.choose)
        self.choice.currentIndexChanged.connect(self._sync)
        self._sync()

    def _sync(self):
        ref = self.choice.currentData()
        self.dates.setVisible(ref is not None and ref.kind in _STATEMENT)
        self.next_btn.setEnabled(ref is not None)

    def choose(self):
        ref = self.choice.currentData()
        if ref is None:
            return
        if ref.kind in _STATEMENT:
            ref = replace(ref, start=self.start.date().toString("yyyy-MM-dd"), end=self.end.date().toString("yyyy-MM-dd"))
        try:
            email_documents.prepare(self.session.con, self.session.user, ref)
        except (EmailError, DatabaseFailure) as error:
            self.notice.show_message(str(error))
            return
        self.selected = ref
        self.accept()


def can_open(session, scope, identity, *, exclude_kinds=()):
    if session.readonly or session.trial_demo:
        return False
    try:
        return any(ref.kind not in exclude_kinds for ref, _ in
                   email_documents.choices(session.con, session.user, scope, identity))
    except (EmailError, ValueError, LookupError, DatabaseFailure):
        return False


def add_email_ref(dialog, session, ref, review):
    """Expose the exact displayed document using the existing email authorization."""
    if session.readonly or session.trial_demo:
        return
    try:
        email_documents.prepare(session.con, session.user, ref)
    except (EmailError, ValueError, LookupError, DatabaseFailure):
        return

    def send():
        review()
        open_ref(dialog, session, ref)

    return dialog.add_send_action("البريد", send)


def open_ref(parent, session, ref):
    if session.readonly or session.trial_demo:
        return
    try:
        dlg = EmailComposeDialog(session, ref, parent)
    except (EmailError, DatabaseFailure) as error:
        info(parent, "البريد الإلكتروني", str(error), error=True)
        return
    try:
        dlg.exec()
    finally:
        dlg.deleteLater()


def open_documents(parent, session, scope, identity, *, revision=None, exclude_kinds=()):
    if session.readonly or session.trial_demo:
        return
    try:
        choices = tuple((ref, label) for ref, label in
                        email_documents.choices(session.con, session.user, scope, identity)
                        if ref.kind not in exclude_kinds)
        if revision is not None:
            choices = tuple((ref, label) for ref, label in choices if ref.revision == revision)
        if not choices:
            raise EmailError("لا توجد مستندات متاحة أو موافقة بريد سارية لهذا السجل")
    except (EmailError, ValueError, LookupError, DatabaseFailure) as error:
        info(parent, "البريد الإلكتروني", str(error), error=True)
        return
    if len(choices) == 1 and choices[0][0].kind not in _STATEMENT:
        open_ref(parent, session, choices[0][0])
        return
    picker = EmailDocumentPicker(session, choices, parent)
    try:
        picker.exec()
        selected = picker.selected
    finally:
        picker.deleteLater()
    if selected is not None:
        open_ref(parent, session, selected)
