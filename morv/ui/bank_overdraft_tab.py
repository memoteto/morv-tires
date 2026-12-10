"""Manager-only bank overdraft policy using the shared settings form."""
from PySide6.QtWidgets import QComboBox, QLineEdit

from morv.core.money import MoneyError, fmt, parse_money
from morv.infra import ledger, treasury, treasury_view, users
from morv.ui import tokens
from morv.ui.adaptive_layout import AdaptiveCards, FormBody
from morv.ui.widgets import field, ltr_edit, muted, section_card


class BankOverdraftTab(FormBody):
    def __init__(self, session):
        super().__init__()
        self.session = session
        box, inner, _ = section_card("سقف السحب على المكشوف", "treasury")
        self.account = QComboBox()
        names = treasury_view.account_names(session.con, ledger.BANK_ACCOUNTS)
        for code in ledger.BANK_ACCOUNTS:
            self.account.addItem(names[code], code)
        self.amount = ltr_edit("0.00")
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("سبب التغيير أو مرجع السياسة")
        inner.addWidget(field("الحساب البنكي", self.account))
        inner.addWidget(field("السقف بالجنيه المصري", self.amount))
        inner.addWidget(field("سبب التغيير *", self.reason))
        inner.addWidget(muted("الصفر يمنع السحب على المكشوف. يسري السقف على الحساب المحدد فقط، "
                              "ولا يغيّر القيود أو الأرصدة السابقة."))
        inner.addStretch(1)
        self.body.addWidget(AdaptiveCards((box,), minimum_width=tokens.LAYOUT["settings_card_min"]))
        self.account.currentIndexChanged.connect(self._load)
        self._load()
        editable = session.can("treasury.manage") and users.is_active_manager(session.con, session.user)
        for control in (self.account, self.amount, self.reason, self.save_btn):
            control.setEnabled(editable)

    def _load(self, *_args):
        self.amount.setText(fmt(ledger.overdraft_allowance(self.session.con, self.account.currentData())))
        self.reason.clear()

    def save(self):
        if not self.session.can("treasury.manage"):
            self.notice.show_message("لا تملك صلاحية تعديل السقف")
            return
        try:
            saved = treasury.set_bank_overdraft_allowance(
                self.session.con, self.session.user, self.account.currentData(),
                parse_money(self.amount.text()), self.reason.text())
        except (MoneyError, treasury.TreasuryError) as error:
            self.notice.show_message(str(error))
            return
        self.amount.setText(fmt(saved))
        self.reason.clear()
        self.notify_success("تم الحفظ")
