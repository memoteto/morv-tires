"""Money inside Arabic sentences on the treasury and period dialogs is isolated left-to-right."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.qt_app import get_app, own_widget, require_qt

LRI, PDI = "\u2066", "\u2069"


@require_qt()
class LtrNumbersTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import ledger, safe_count, users
        from morv.infra.db.bootstrap import open_main_db
        from morv.infra.db.connection import transaction
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.session = Session(self.con, self.admin)
        self.app = get_app()
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, "2026-11-01", "sale", 1, "فاتورة بيع 1",
                              [("1110", 100000, 0), ("4110", 0, 100000)])
            ledger.post_entry(self.con, self.admin, "2026-11-01", "sale", 2, "فاتورة بيع 2",
                              [(safe_count.SAFE, 50000, 0), ("4110", 0, 50000)])

    def test_movement_dialog_account_balances_are_isolated(self):
        from morv.ui.treasury_dialogs import MovementDialog
        dlg = own_widget(self, MovementDialog(self.session))
        texts = [dlg.money.itemText(i) for i in range(dlg.money.count())]
        self.assertTrue(all(LRI in text and PDI in text for text in texts), texts)

    def test_difference_confirmations_isolate_a_negative_amount(self):
        from morv.ui.treasury_dialogs import CloseDialog, SafeCountDialog
        for cls in (CloseDialog, SafeCountDialog):
            with self.subTest(dialog=cls.__name__):
                dlg = own_widget(self, cls(self.session))
                dlg.counted.setText("0")
                with mock.patch("morv.ui.treasury_dialogs.ask", return_value=False) as asked:
                    dlg.save()
                message = asked.call_args.args[2]
                self.assertIn(f"{LRI}-", message)

    def test_period_lock_approval_label_isolates_the_amount(self):
        from morv.ui.period_dialogs import PeriodLockDialog
        check = SimpleNamespace(account="1210", approvable=True, problem=None, record=(1, "2026-11-30", 0, 0, 0, -5000))
        with mock.patch("morv.infra.bank_reconciliation.lock_checks", return_value=[check]):
            dlg = own_widget(self, PeriodLockDialog(self.session))
            dlg._refresh_approvals("2026-11-30")
        label = dlg._approval_form.labelForField(dlg._approval_fields["1210"])
        self.assertIn(f"{LRI}-50.00{PDI}", label.text())
