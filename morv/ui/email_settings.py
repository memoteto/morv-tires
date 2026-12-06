"""Edit mail configuration and test TLS authentication without retaining credentials."""
from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QPlainTextEdit, QSpinBox

from morv.core.email_policy import EmailConfig, EmailError, address, host_name, validate_config
from morv.infra import email_config
from morv.ui import tokens, workers
from morv.ui.adaptive_layout import AdaptiveCards, AdaptiveFields, FormBody
from morv.ui.widgets import action_row, field, icon_button, ltr_edit, muted, section_card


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
        inner.addWidget(self.enabled)
        inner.addWidget(field("خادم البريد", self.host))
        inner.addWidget(AdaptiveFields([field("المنفذ", self.port), field("نوع التشفير", self.security)]))
        inner.addWidget(field("اسم المستخدم", self.username))
        inner.addWidget(field("بريد المرسل", self.sender))
        inner.addWidget(field("اسم المرسل", self.sender_name))
        inner.addWidget(field("كلمة مرور التطبيق للاختبار فقط", self.password))
        hint = muted("لا تُحفظ كلمة المرور. الاختبار يتحقق من الاتصال والمصادقة دون إرسال رسالة.")
        hint.setWordWrap(True)
        inner.addWidget(hint)
        inner.addLayout(action_row(self.test_btn))
        inner.addStretch(1)

        templates, editor, _ = section_card("قالب الرسالة", "fa6-envelope", compact=True)
        self.subject = QLineEdit()
        self.subject.setMaxLength(500)
        self.message = QPlainTextEdit()
        self.message.setTabChangesFocus(True)
        editor.addWidget(field("الموضوع", self.subject))
        editor.addWidget(field("نص الرسالة", self.message), 1)
        hint = muted("المتغيرات: {document}، {number}، {recipient}، {shop}")
        hint.setWordWrap(True)
        editor.addWidget(hint)
        self.body.addWidget(AdaptiveCards((account, templates), minimum_width=tokens.LAYOUT["settings_card_min"]))
        self.controls = (self.enabled, self.host, self.port, self.security, self.username, self.sender,
                         self.sender_name, self.password, self.subject, self.message, self.save_btn, self.test_btn)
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
            self.loaded = email_config.save(self.session.con, self.session.user, self.collect(), expected=self.loaded)
        except EmailError as error:
            self.notice.show_message(str(error))
            return
        self.password.clear()
        self.notify_success("تم حفظ إعدادات البريد")

    def test_connection(self):
        if self.loaded is None or self.testing:
            return
        try:
            email_config.require_settings(self.session.con, self.session.user)
            config = validate_config(self.collect(), complete=True)
            password = self.password.text()
            if not password:
                raise EmailError("أدخل كلمة مرور تطبيق البريد")
        except EmailError as error:
            self.notice.show_message(str(error))
            return
        self.password.clear()
        self.testing = True
        for control in self.controls:
            control.setEnabled(False)
        self.notice.show_message("جارٍ اختبار الاتصال")
        actor = self.session.user
        workers.run_async(lambda con: email_config.check_connection(con, actor, config, password),
                          self._test_done, self, self.session.con)

    def _test_done(self, result, error):
        self.testing = False
        try:
            email_config.require_settings(self.session.con, self.session.user)
        except EmailError as denied:
            self.notice.show_message(str(denied))
            return
        for control in self.controls:
            control.setEnabled(True)
        if result is True and not error:
            self.notify_success("نجح الاتصال والمصادقة مع خادم البريد")
        else:
            self.notice.show_message("تعذر اختبار الاتصال أو المصادقة")

    def hideEvent(self, event):
        self.password.clear()
        super().hideEvent(event)
