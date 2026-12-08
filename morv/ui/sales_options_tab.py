"""Choose visible sale payment methods and price tiers using the common settings form."""
from PySide6.QtWidgets import QCheckBox

from morv.infra import sales_options
from morv.ui import tokens
from morv.ui.adaptive_layout import AdaptiveCards, FormBody
from morv.ui.sales_presentation import POS_PAYMENT_LABELS, TIER_LABELS
from morv.ui.widgets import muted, section_card


class SalesOptionsTab(FormBody):
    def __init__(self, session):
        super().__init__()
        self.session = session
        data = sales_options.load(session.con)
        payment, inner, _ = section_card("طرق الدفع", "cash")
        self.payments = self._checks(inner, POS_PAYMENT_LABELS, data.payment_methods)
        inner.addWidget(muted("تظهر الطرق المفعّلة فقط في فواتير البيع الجديدة."))
        inner.addStretch(1)
        prices, inner, _ = section_card("فئات الأسعار", "sales")
        self.tiers = self._checks(inner, TIER_LABELS, data.price_tiers)
        inner.addWidget(muted("عند تفعيل فئة واحدة تُستخدم تلقائيًا ويختفي اختيارها."))
        inner.addStretch(1)
        self.body.addWidget(AdaptiveCards((payment, prices), minimum_width=tokens.LAYOUT["settings_card_min"]))
        self.body.addWidget(muted("فعّل خيارًا واحدًا على الأقل في كل مجموعة. المسودات المفتوحة والمستندات السابقة لا تتغير."))
        editable = session.can("settings.edit")
        for control in (*self.payments.values(), *self.tiers.values(), self.save_btn):
            control.setEnabled(editable)

    @staticmethod
    def _checks(layout, labels, enabled):
        checks = {}
        for key, label in labels.items():
            control = QCheckBox(label)
            control.setChecked(key in enabled)
            layout.addWidget(control)
            checks[key] = control
        return checks

    def save(self):
        if not self.session.can("settings.edit"):
            self.notice.show_message("لا تملك صلاحية تعديل الإعدادات")
            return
        try:
            sales_options.save(
                self.session.con, self.session.user,
                payment_methods=tuple(key for key, control in self.payments.items() if control.isChecked()),
                price_tiers=tuple(key for key, control in self.tiers.items() if control.isChecked()))
        except sales_options.SalesOptionsError as error:
            self.notice.show_message(str(error))
            return
        self.notify_success("تم الحفظ")
