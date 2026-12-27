"""Supply days and safety days: the general settings and one item's own override."""
from PySide6.QtWidgets import QSpinBox

from morv.core.reorder_plan import MAX_SETTING_DAYS
from morv.infra import reorder_settings
from morv.infra.db.connection import DatabaseFailure
from morv.ui.adaptive_layout import AdaptiveFields
from morv.ui.modal import Modal
from morv.ui.widgets import field, muted

UNSET = -1


def _spin() -> QSpinBox:
    """-1 shows as "not set"; zero is a real value, so the two are never mixed up."""
    spin = QSpinBox()
    spin.setRange(UNSET, MAX_SETTING_DAYS)
    spin.setSpecialValueText("غير محدد")
    spin.setSuffix(" يومًا")
    spin.setKeyboardTracking(False)
    return spin


def _value(spin: QSpinBox) -> int | None:
    return None if spin.value() == UNSET else spin.value()


class SupplyDialog(Modal):
    def __init__(self, session, item=None, parent=None):
        super().__init__("أيام التوريد والأمان", parent, size="small")
        self.session, self.item = session, item
        self.can_general = session.can(reorder_settings.SETTINGS_PERMISSION)
        self.can_item = item is not None and session.can(reorder_settings.ITEM_PERMISSION)
        general = reorder_settings.general(session.con)
        self.lead, self.safety = _spin(), _spin()
        for spin, value in zip((self.lead, self.safety), general, strict=True):
            spin.setValue(UNSET if value is None else value)
            spin.setEnabled(self.can_general)
        hint = muted("بلا أيام توريد وأمان محددة تبقى القائمة على حد الطلب المعتمد فقط ولا يُحسب حد مقترح.")
        hint.setWordWrap(True)
        self.body.addWidget(hint)
        self.body.addWidget(AdaptiveFields((field("أيام التوريد (عام)", self.lead),
                                            field("أيام الأمان (عام)", self.safety))))
        self.own_lead = self.own_safety = None
        self.saved_general = general
        if self.can_item:
            own = reorder_settings.overrides(session.con).get(item[0], (None, None))
            self.own_lead, self.own_safety = _spin(), _spin()
            for spin, value in zip((self.own_lead, self.own_safety), own, strict=True):
                spin.setValue(UNSET if value is None else value)
            self.saved_own = own
            note = muted(f"تخصيص للصنف: {item[1]} — غير محدد يعني اتباع القيمة العامة.")
            note.setWordWrap(True)
            self.body.addWidget(note)
            self.body.addWidget(AdaptiveFields((field("أيام التوريد (الصنف)", self.own_lead),
                                                field("أيام الأمان (الصنف)", self.own_safety))))
        if not (self.can_general or self.can_item):
            self.notice.show_message("لا تملك صلاحية تعديل هذه الإعدادات")
        self.save_btn = self.add_footer("حفظ", self.save)
        self.save_btn.setEnabled(self.can_general or self.can_item)

    def save(self):
        general_now = (_value(self.lead), _value(self.safety))
        general_change = ((tuple(self.saved_general), general_now)
                          if self.can_general and general_now != tuple(self.saved_general) else None)
        item_change = None
        if self.can_item:
            own_now = (_value(self.own_lead), _value(self.own_safety))
            if own_now != tuple(self.saved_own):
                item_change = (self.item[0], tuple(self.saved_own), own_now)
        try:           # one atomic save: both stores are written together or not at all
            reorder_settings.save(self.session.con, self.session.user, general_change=general_change,
                                  item_change=item_change)
        except (reorder_settings.ReorderSettingsError, DatabaseFailure) as error:
            self.notice.show_message(str(error))
            return
        if general_change:
            self.saved_general = general_now
        if item_change:
            self.saved_own = item_change[2]
        self.accept()
