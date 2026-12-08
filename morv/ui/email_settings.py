"""Edit mail settings and optionally retain a tested credential in the native OS store."""
from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QSpinBox

from morv.core.email_policy import EmailConfig, EmailError, address, host_name, validate_config
from morv.infra import email_config, email_credentials, email_transport
from morv.ui import tokens, workers
from morv.ui.adaptive_layout import AdaptiveCards, AdaptiveFields, FormBody
from morv.ui.modal import ask
from morv.ui.widgets import action_row, field, icon_button, ltr_edit, muted, rtl_message_edit, section_card


class EmailSettings(FormBody):
    def __init__(self, session):
        super().__init__()
        self.session = session
        self.loaded = None
        self.testing = False
        account, inner, _ = section_card("حساب الإرسال", "fa6-envelope", compact=True)
        self.enabled = QCheckBox("تفعيل البريد الإلكتروني")
        self.host = ltr_edit("smtp.example.com")
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.security = QComboBox()
        self.security.addItem("STARTTLS", "starttls")
        self.security.addItem("TLS", "ssl")
        self.username = ltr_edit("name@example.com")
        self.sender = ltr_edit("name@example.com")
        self.sender_name = QLineEdit()
        self.password = ltr_edit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setMaxLength(4096)
        self.test_btn = icon_button("اختبار الاتصال", "fa6-check")
        self.test_btn.clicked.connect(self.test_connection)
        self.remember = QCheckBox("حفظ كلمة المرور المدخلة على هذا الجهاز")
        self.remove_btn = icon_button("حذف كلمة المرور المحفوظة", "fa6-trash-can")
        self.remove_btn.clicked.connect(self.forget_password)
        self.credential_state = muted("")
        self.credential_state.setWordWrap(True)
        inner.addWidget(self.enabled)
        inner.addWidget(field("خادم البريد", self.host))
        inner.addWidget(AdaptiveFields([field("المنفذ", self.port), field("نوع التشفير", self.security)]))
        inner.addWidget(field("اسم المستخدم", self.username))
        inner.addWidget(field("بريد المرسل", self.sender))
        inner.addWidget(field("اسم المرسل", self.sender_name))
        inner.addWidget(field("كلمة مرور التطبيق", self.password))
        inner.addWidget(self.remember)
        inner.addWidget(self.credential_state)
        inner.addLayout(action_row(self.test_btn))
        inner.addLayout(action_row(self.remove_btn))
        inner.addStretch(1)

        templates, editor, _ = section_card("قالب الرسالة", "fa6-envelope", compact=True)
        self.subject = QLineEdit()
        self.subject.setMaxLength(500)
        self.message = rtl_message_edit()
        self.message.setTabChangesFocus(True)
        editor.addWidget(field("الموضوع", self.subject))
        editor.addWidget(field("نص الرسالة", self.message), 1)
        hint = muted("المتغيرات: {document}، {number}، {recipient}، {shop}")
        hint.setWordWrap(True)
        editor.addWidget(hint)
        self.body.addWidget(AdaptiveCards((account, templates), minimum_width=tokens.LAYOUT["settings_card_min"]))
        self.controls = (self.enabled, self.host, self.port, self.security, self.username, self.sender,
                         self.sender_name, self.password, self.subject, self.message, self.save_btn, self.test_btn,
                         self.remember, self.remove_btn)
        self._load()

    def _load(self):
        try:
            email_config.require_settings(self.session.con, self.session.user)
            self.loaded = email_config.load(self.session.con)
        except EmailError as error:
            self.notice.show_message(str(error))
            for control in self.controls:
                control.setEnabled(False)
            return
        data = self.loaded
        self.enabled.setChecked(data.enabled)
        self.host.setText(data.host)
        self.port.setValue(data.port)
        self.security.setCurrentIndex(self.security.findData(data.security))
        self.username.setText(data.username)
        self.sender.setText(data.sender)
        self.sender_name.setText(data.sender_name)
        self.subject.setText(data.subject)
        self.message.setPlainText(data.body)
        self._sync_credential()

    def _sync_credential(self):
        saved = bool(email_config.credential_token(self.session.con))
        self.remember.setChecked(False)
        self.credential_state.setText("اعتماد مسجل؛ لإلغائه استخدم زر الحذف." if saved else
                                      "الحفظ اختياري في مخزن النظام الآمن، بعد نجاح الاختبار.")

    def collect(self):
        host = self.host.text().strip()
        return validate_config(EmailConfig(
            enabled=self.enabled.isChecked(), host=host_name(host) if host else "",
            port=self.port.value(), security=self.security.currentData(),
            username=self.username.text().strip(), sender=address(self.sender.text()),
            sender_name=self.sender_name.text().strip(), subject=self.subject.text(),
            body=self.message.toPlainText()))

    def save(self):
        if self.loaded is None or self.testing:
            return
        try:
            config = self.collect()
            password = self.password.text()
            remember = self.remember.isChecked() and bool(password)
            actor = self.session.user
            self.loaded = email_config.save(self.session.con, actor, config, expected=self.loaded)
        except EmailError as error:
            self.notice.show_message(str(error))
            return
        self.password.clear()
        if remember and config.enabled:
            self._start_operation(lambda con: email_credentials.test_and_remember(
                con, actor, config, password), "جارٍ اختبار الاتصال وحفظ كلمة المرور",
                "تم حفظ الإعدادات وكلمة المرور على الجهاز")
            return
        self._sync_credential()
        self.notify_success("تم حفظ إعدادات البريد")

    def test_connection(self):
        if self.loaded is None or self.testing:
            return
        try:
            email_config.require_settings(self.session.con, self.session.user)
            config = validate_config(self.collect(), complete=True)
            password = self.password.text()
            actor = self.session.user
            if password and self.remember.isChecked():
                if config != self.loaded or not config.enabled:
                    raise EmailError(email_credentials.SAVE_FIRST)
                run = lambda con: email_credentials.test_and_remember(con, actor, config, password)  # noqa: E731
                success = "نجح الاتصال وحُفظت كلمة المرور على الجهاز"
            elif password:
                run = lambda con: email_config.check_connection(con, actor, config, password)  # noqa: E731
                success = "نجح الاتصال والمصادقة مع خادم البريد"
            elif config == self.loaded and email_config.credential_token(self.session.con):
                run = lambda con: email_credentials.test_saved(con, actor, config)  # noqa: E731
                success = "نجح الاتصال والمصادقة مع خادم البريد"
            else:
                raise EmailError("أدخل كلمة مرور تطبيق البريد")
        except EmailError as error:
            self.notice.show_message(str(error))
            return
        self.password.clear()
        self._start_operation(run, "جارٍ اختبار الاتصال", success)

    def forget_password(self):
        if self.loaded is None or self.testing:
            return
        try:
            email_config.require_settings(self.session.con, self.session.user)
        except EmailError as error:
            self.notice.show_message(str(error))
            return
        if not ask(self, "حذف كلمة المرور", "حذف اعتماد البريد المحفوظ على هذا الجهاز؟", danger=True):
            return
        self.password.clear()
        actor = self.session.user
        self._start_operation(lambda con: email_credentials.forget(con, actor), "جارٍ حذف كلمة المرور",
                              "تم حذف كلمة المرور المحفوظة")

    def _start_operation(self, run, progress, success):
        self.testing = True
        self._success_message = success
        for control in self.controls:
            control.setEnabled(False)
        self.notice.show_message(progress)
        workers.run_async(run, self._test_done, self, self.session.con)

    def _test_done(self, result, error):
        self.testing = False
        try:
            email_config.require_settings(self.session.con, self.session.user)
        except EmailError as denied:
            self.notice.show_message(str(denied))
            return
        for control in self.controls:
            control.setEnabled(True)
        self._sync_credential()
        if result is True and not error:
            self.notify_success(self._success_message)
        else:
            safe = email_transport.CONNECTION_ERRORS | email_credentials.ERRORS
            self.notice.show_message(error if error in safe else "تعذر اختبار الاتصال أو المصادقة")

    def hideEvent(self, event):
        self.password.clear()
        super().hideEvent(event)
