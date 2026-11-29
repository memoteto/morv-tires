"""Settings page for VAT and installment-interest tax, built from the shared form components."""
from dataclasses import replace

from PySide6.QtWidgets import QCheckBox, QLineEdit

from morv.core.profit_rules import ShareError, fmt_percent, parse_percent
from morv.core.text import ltr
from morv.infra import tax_settings
from morv.ui import tokens
from morv.ui.adaptive_layout import AdaptiveCards, AdaptiveFields, FormBody
from morv.ui.widgets import DateEdit, ask, field, ltr_edit, muted, section_card


class TaxTab(FormBody):
    def __init__(self, session):
        super().__init__()
        self.session = session
        self.editable = session.user.is_manager and session.can("tax.settings")
        data = tax_settings.load(session.con)
        vat, inner, _ = section_card("ضريبة القيمة المضافة", "cash")
        self.vat_enabled = QCheckBox("تفعيل ضريبة القيمة المضافة")
        self.vat_enabled.setChecked(data.enabled)
        self.vat_rate = ltr_edit("14")
        self.vat_rate.setText(fmt_percent(data.rate_bp))
        inner.addWidget(self.vat_enabled)
        inner.addWidget(field("النسبة %", self.vat_rate))
        inner.addWidget(muted("للتجربة على قاعدة تجريبية؛ لا يُعتمد التفعيل التجاري قبل القبول المحاسبي الشامل. "
                              "التغيير يسري على المستندات الجديدة فقط."))
        inner.addStretch(1)
        fin, inner, _ = section_card("ضريبة فوائد التقسيط", "treasury")
        self.interest_enabled = QCheckBox("تفعيل ضريبة فوائد التقسيط")
        self.interest_enabled.setChecked(data.installment_enabled)
        self.reference_rate = ltr_edit("يدخله المدير")
        self.reference_rate.setText("" if data.reference_rate_bp is None else fmt_percent(data.reference_rate_bp))
        self.reference_date = DateEdit(optional=True, allow_future=True)
        self.reference_date.setText(data.reference_date or "")
        inner.addWidget(self.interest_enabled)
        inner.addWidget(AdaptiveFields([field("سعر الائتمان والخصم المرجعي %", self.reference_rate),
                                        field("تاريخ سريانه", self.reference_date)]))
        inner.addWidget(muted("غير متاحة قبل اكتمال المحرك واعتماد المعادلة المحاسبية والقانونية. "
                              "وهي معطلة فلا يظهر لها أثر في العقود أو الفواتير أو التقارير."))
        inner.addStretch(1)
        audit, inner, _ = section_card("سبب التغيير والتدقيق", "shield")
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("مثال: تجربة على قاعدة اختبار")
        self.last = muted("")
        inner.addWidget(field("سبب التغيير *", self.reason))
        inner.addWidget(self.last)
        inner.addStretch(1)
        self.area = AdaptiveCards((vat, fin, audit), minimum_width=tokens.LAYOUT["settings_card_min"])
        self.body.addWidget(self.area)
        self.interest_enabled.setEnabled(False)       # locked while the engine is not ready; the infra refuses too
        for widget in (self.vat_enabled, self.vat_rate, self.reference_rate, self.reference_date, self.reason,
                       self.save_btn):
            widget.setEnabled(self.editable)
        self._show_last()
        if not self.editable:
            self.notice.show_message("تغيير الإعدادات الضريبية للمدير فقط")

    def _show_last(self) -> None:
        last = tax_settings.last_change(self.session.con)
        self.last.setText("لم تُغيَّر الإعدادات بعد" if last is None
                          else f"آخر تعديل: {ltr(last[0])} · {last[1]} · السبب: {last[2]}")

    @staticmethod
    def _warning(current, wanted) -> str:
        what = ("إيقاف ضريبة القيمة المضافة" if current.enabled and not wanted.enabled
                else f"تخفيض النسبة من {fmt_percent(current.rate_bp)}% إلى {fmt_percent(wanted.rate_bp)}%")
        return f"سيتم {what}. يسري على المستندات الجديدة فقط ولا يغيّر المستندات المرحّلة. هل تؤكد؟"

    def collect(self) -> tax_settings.TaxSettings:
        current = tax_settings.load(self.session.con)
        rate = self.reference_rate.text().strip()
        day = self.reference_date.text().strip()
        return replace(current, enabled=self.vat_enabled.isChecked(), rate_bp=parse_percent(self.vat_rate.text()),
                       reference_rate_bp=parse_percent(rate) if rate else None, reference_date=day or None)

    def save(self) -> None:
        try:
            current = tax_settings.load(self.session.con)
            wanted = self.collect()
            confirmed = tax_settings.needs_confirmation(current, wanted)
            if confirmed and not ask(self, "تأكيد تغيير الضريبة", self._warning(current, wanted), danger=True):
                return
            saved = tax_settings.save(self.session.con, self.session.user, wanted, self.reason.text(),
                                      confirmed=confirmed)
        except (tax_settings.TaxSettingsError, ShareError) as error:
            self.notice.show_message(str(error))
            return
        self.vat_rate.setText(fmt_percent(saved.rate_bp))
        self.reason.clear()
        self._show_last()
        self.notice.show_message("تم الحفظ", "success")
