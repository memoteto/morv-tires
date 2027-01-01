"""Edit WhatsApp configuration and preview synthetic messages through the shared settings form."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QPlainTextEdit, QSizePolicy

from morv.core.whatsapp import WhatsAppError
from morv.core.whatsapp_policy import (DEFAULT_TEMPLATES, WhatsAppConfig, parse_reminder_offsets,
                                       preview_fields, preview_template)
from morv.infra import whatsapp
from morv.ui import tokens
from morv.ui.adaptive_layout import AdaptiveCards, AdaptiveFields, FormBody
from morv.ui.widgets import action_row, ask, field, icon_button, ltr_edit, muted, section_card
from morv.ui.whatsapp_labels import KINDS



class WhatsAppSettings(FormBody):
    def __init__(self, session):
        super().__init__()
        self.session = session
        self._loaded = None
        self._drafts = dict(DEFAULT_TEMPLATES)
        self._kind = "sale"
        self._loading = False
        options, inner, _ = section_card("التفعيل ومواعيد التذكير", "settings", compact=True)
        self.enabled = QCheckBox("تفعيل إعدادات واتساب")
        inner.addWidget(self.enabled)
        inner.addWidget(muted("فتح واتساب يدوي فقط؛ لا يوجد إرسال تلقائي. طلب عرض السعر للنسخ فقط."))
        self.types = {kind: QCheckBox(label) for kind, label in KINDS.items()}
        # Checkboxes need their measured text width, not the minimum of a full form field.
        self.type_fields = AdaptiveFields(list(self.types.values()), minimum_width=0,
                                          max_columns=3, fit_individual_columns=True,
                                          vertical_spacing=tokens.LAYOUT["compact_card_spacing"])
        inner.addWidget(self.type_fields)
        self.offsets = ltr_edit("-7, -3, 0, 3, 7")
        self.offsets.setMaxLength(256)
        inner.addWidget(field("أيام التذكير بالنسبة للاستحقاق", self.offsets))
        inner.addWidget(muted("السالب قبل الاستحقاق، والصفر في يومه، والموجب بعده. "
                              "رتّب الأيام من الأصغر إلى الأكبر دون تكرار."))
        self.reload_btn = icon_button("إعادة تحميل المحفوظ", "settings")
        self.reload_btn.clicked.connect(self.reload_saved)
        inner.addLayout(action_row(self.reload_btn))
        inner.addStretch(1)

        editor, inner, _ = section_card("قوالب الرسائل", "chat", compact=True)
        self.kind = QComboBox()
        for kind, label in KINDS.items():
            self.kind.addItem(label, kind)
        self.kind.setCurrentIndex(self.kind.findData(self._kind))
        self.variables = QComboBox()
        self.variables.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.variables.setMinimumContentsLength(14)
        self.template = QPlainTextEdit()
        self.template.setTabChangesFocus(True)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setTabChangesFocus(True)
        for control in (self.template, self.preview):
            control.setMinimumHeight(tokens.LAYOUT["print_policy_min_height"])
            # Do not let the editor's default preferred height force the form to scroll.
            control.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
            option = control.document().defaultTextOption()
            option.setTextDirection(Qt.LayoutDirection.RightToLeft)
            option.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute)
            control.document().setDefaultTextOption(option)
        self.hint = muted("")
        inner.addWidget(AdaptiveFields([field("نوع الرسالة", self.kind),
                                        field("إدراج متغير في النص", self.variables)]))
        self.reset_btn = icon_button("استعادة القالب الافتراضي", "clock")
        self.reset_btn.clicked.connect(self.reset_template)
        inner.addLayout(action_row(self.reset_btn))
        inner.addWidget(field("نص القالب", self.template), 1)
        inner.addWidget(self.hint)
        inner.addWidget(field("معاينة ببيانات وهمية فقط", self.preview), 1)
        self.area = AdaptiveCards((options, editor), minimum_width=tokens.LAYOUT["settings_card_min"],
                                  fill_height=True)
        self.body.addWidget(self.area)
        self.kind.currentIndexChanged.connect(self._select_kind)
        self.template.textChanged.connect(self._changed)
        self.variables.activated.connect(self._insert_variable)
        self._load()

    def _load(self):
        try:
            data = whatsapp.load(self.session.con)
            self._loaded = data
        except WhatsAppError as error:
            data = WhatsAppConfig()
            self._loaded = None
            self.notice.show_message(str(error))
        self._loading = True
        self.enabled.setChecked(data.enabled)
        for kind, control in self.types.items():
            control.setChecked(kind in data.enabled_types)
        self.offsets.setText(", ".join(str(day) for day in data.reminder_offsets))
        self._drafts = dict(data.templates)
        self._kind = self.kind.currentData()
        self._show_template()
        self._loading = False
        editable = self._loaded is not None and self.session.can("settings.edit")
        for control in (self.enabled, *self.types.values(), self.offsets, self.kind,
                        self.variables, self.template, self.reset_btn, self.save_btn):
            control.setEnabled(editable)
        self.reload_btn.setEnabled(self.session.can("settings.edit"))
        if self._loaded is not None:
            self.notice.show_message("")

    def reload_saved(self):
        if not self.session.can("settings.edit"):
            self.notice.show_message("لا تملك صلاحية تعديل الإعدادات")
            return
        if ask(self, "إعادة تحميل الإعدادات", "سيتم تجاهل تعديلات القوالب والإعدادات غير المحفوظة. هل تؤكد؟"):
            self._load()

    def reset_template(self):
        if self._loaded is None or not self.session.can("settings.edit"):
            self.notice.show_message("لا تملك صلاحية تعديل الإعدادات أو الإعدادات غير صالحة")
            return
        if ask(self, "استعادة القالب", "استعادة القالب الافتراضي لنوع الرسالة المحدد فقط؟"):
            self._drafts[self._kind] = DEFAULT_TEMPLATES[self._kind]
            self._show_template()

    def _show_template(self):
        self.variables.clear()
        self.variables.addItem("اختر متغيرًا", None)
        for name in preview_fields(self._kind):
            self.variables.addItem(name, name)
        self.hint.setText("المدفوع والمتبقي للفاتورة غير متاحين حاليًا." if self._kind == "sale"
                          else "المعاينة لا تستخدم بيانات عملاء أو موردين حقيقيين.")
        self.template.setPlainText(self._drafts[self._kind])
        self._refresh_preview()

    def _select_kind(self):
        self._kind = self.kind.currentData()
        self._show_template()

    def _insert_variable(self, index):
        name = self.variables.itemData(index)
        if name:
            self.template.insertPlainText("{" + name + "}")
            self.template.setFocus()
        self.variables.setCurrentIndex(0)

    def _changed(self):
        if not self._loading:
            self._drafts[self._kind] = self.template.toPlainText()
        self._refresh_preview()

    def _refresh_preview(self):
        try:
            self.preview.setPlainText(preview_template(self._kind, self.template.toPlainText()))
        except WhatsAppError as error:
            self.preview.setPlainText(str(error))

    def collect(self):
        return WhatsAppConfig(enabled=self.enabled.isChecked(),
                              enabled_types=tuple(kind for kind, widget in self.types.items() if widget.isChecked()),
                              templates=dict(self._drafts),
                              reminder_offsets=parse_reminder_offsets(self.offsets.text()))

    def save(self):
        if self._loaded is None:
            self.notice.show_message("أعد تحميل إعدادات واتساب الصالحة قبل الحفظ")
            return
        try:
            wanted = self.collect()
            for kind, template in wanted.templates.items():
                try:
                    preview_template(kind, template)
                except WhatsAppError as error:
                    raise WhatsAppError(f"{KINDS[kind]}: {error}") from error
            self._loaded = whatsapp.save(self.session.con, self.session.user, wanted, expected=self._loaded)
        except WhatsAppError as error:
            self.notice.show_message(str(error))
            return
        self.notify_success("تم حفظ إعدادات واتساب")
