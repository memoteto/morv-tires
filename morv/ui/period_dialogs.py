"""Dialogs for locking and unlocking the financial period."""
import uuid
from datetime import date, timedelta

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLineEdit

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import bank_reconciliation, ledger, period_lock, users
from morv.infra.period_lock import LockError
from morv.ui.modal import Modal
from morv.ui import summary_widgets
from morv.ui.widgets import DateEdit, Notice, danger_button, form, muted


class PeriodLockDialog(Modal):
    def __init__(self, session, parent=None):
        super().__init__("قفل الفترة المالية", parent, size="medium")
        self.session, self.saved = session, None
        self._key = uuid.uuid4().hex
        self._latest = latest = period_lock.latest_lock(session.con)
        self.body.addWidget(muted("بعد القفل لا يُرحَّل أي قيد بتاريخ داخل الفترة، وتصير قائمة الدخل لها نهائية."))
        self.body.addWidget(muted("الفترة مقفلة حتى: " + (ltr(latest[2]) if latest else "لا يوجد قفل")))
        first_of_month = date.today().replace(day=1)
        f = form()
        self.through = DateEdit()
        self.through.setText((first_of_month - timedelta(days=1)).isoformat())
        self.memo = QLineEdit()
        self.memo.setPlaceholderText("ملاحظة (اختياري)")
        f.addRow("قفل حتى تاريخ *", self.through)
        f.addRow("ملاحظة", self.memo)
        self._approval_form = f
        self._approval_fields = {}
        self._approval_preview = {}
        for account in bank_reconciliation.ACCOUNTS:
            field = QLineEdit()
            field.setPlaceholderText("سبب اعتماد الفرق")
            f.addRow("اعتماد فرق", field)
            f.setRowVisible(field, False)
            self._approval_fields[account] = field
        self.body.addLayout(f)
        self.blocker_heading = summary_widgets.section("موانع القفل", "fa6-circle-exclamation")
        self.warning_heading = summary_widgets.section("تنبيهات لا تمنع القفل", "fa6-triangle-exclamation")
        self.blockers = Notice()
        self.warnings = Notice()
        for heading, notice in ((self.blocker_heading, self.blockers), (self.warning_heading, self.warnings)):
            self.body.addWidget(heading)
            notice.setTextFormat(Qt.TextFormat.PlainText)
            notice.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.body.addWidget(notice)
        self.through.editingFinished.connect(self._check)
        self.unlock_btn = danger_button("فتح آخر قفل")
        self.unlock_btn.setVisible(latest is not None)
        self.unlock_btn.clicked.connect(self.unlock_last)
        self.body.addWidget(self.unlock_btn)
        self.add_footer("قفل الفترة", self.save)
        self._check()

    def _refresh_approvals(self, day) -> None:
        checks = {}
        if day and users.is_active_manager(self.session.con, self.session.user):
            checks = {c.account: c.record for c in bank_reconciliation.lock_checks(self.session.con, day)
                      if c.approvable}
        preview = {}
        for account, field in self._approval_fields.items():
            record = checks.get(account)
            if record:
                preview[account] = (record[0], record[5], day)
                label = self._approval_form.labelForField(field)
                label.setText(f"اعتماد {ltr(record[1])} ({ltr(fmt(record[5]))})")
            if preview.get(account) != self._approval_preview.get(account):
                field.clear()
            self._approval_form.setRowVisible(field, record is not None)
        self._approval_preview = preview

    def _check(self) -> None:
        try:
            day = ledger.valid_date(self.through.text().strip())
        except ledger.LedgerError:
            self._show_checks([], [])
            self._refresh_approvals(None)
            return
        self._refresh_approvals(day)
        found = period_lock.blockers(self.session.con, day)
        notes = period_lock.warnings(self.session.con, day)
        self._show_checks(found, notes)

    def _show_checks(self, found, notes) -> None:
        # The central modal scrolls only if the full content cannot fit; no nested text scroller.
        self.blocker_heading.setVisible(bool(found))
        self.warning_heading.setVisible(bool(notes))
        self.blockers.show_message("\n".join(found), "error")
        self.warnings.show_message("\n".join(notes), "warn")
        self.request_content_fit()

    def save(self) -> None:
        approvals = tuple(
            period_lock.BankApproval(*self._approval_preview[account], field.text())
            for account, field in self._approval_fields.items()
            if account in self._approval_preview and field.text().strip()
        )
        try:
            self.saved = period_lock.lock_period(
                self.session.con, self.session.user, request_key=self._key,
                through_date=self.through.text().strip(), memo=self.memo.text(), bank_approvals=approvals)
        except (LockError, ledger.LedgerError) as e:
            self._check()
            self.notice.show_message(str(e))
            return
        self.accept()

    def unlock_last(self) -> None:
        dlg = UnlockDialog(self.session, self._latest[0], self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.saved = dlg.saved
            self.accept()


class UnlockDialog(Modal):
    def __init__(self, session, lock_id: int, parent=None):
        super().__init__("فتح الفترة المالية", parent, size="small")
        self.session, self.lock_id, self.saved = session, lock_id, None
        self._key = uuid.uuid4().hex
        self.body.addWidget(muted("يُسجَّل مستند فتح بسببه، ويُفتح آخر قفل فقط؛ وما قبله يبقى مقفلًا."))
        f = form()
        self.memo = QLineEdit()
        f.addRow("سبب الفتح *", self.memo)
        self.body.addLayout(f)
        self.add_footer("فتح الفترة", self.save)

    def save(self) -> None:
        try:
            self.saved = period_lock.unlock_period(self.session.con, self.session.user, request_key=self._key,
                                                   lock_id=self.lock_id, memo=self.memo.text())
        except (LockError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()
