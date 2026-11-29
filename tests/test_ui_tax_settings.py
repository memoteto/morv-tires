"""Tax settings page: manager-only saves with a reason, locked installment tax, and the hub route."""
import os
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import get_app, require_qt


@require_qt()
class TaxTabTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui.session import Session
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["MORV_DATA_DIR"] = self.tmp.name
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.con = open_main_db(Path(self.tmp.name) / "morv_tires.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "karim", "كريم", "Karim12345", "cashier")
        users.set_permission(self.con, self.admin, self.cashier.id, "tax.settings", True)
        self.session, self.cashier_session = Session(self.con, self.admin), Session(self.con, self.cashier)
        self.app = get_app()

    def tab(self, session=None):
        from morv.ui.tax_settings import TaxTab
        from morv.ui.widgets import dispose
        tab = TaxTab(session or self.session)
        self.addCleanup(dispose, tab, self.app)
        return tab

    def test_manager_saves_vat_with_a_reason_and_the_page_shows_the_last_change(self):
        from morv.infra import tax_settings
        tab = self.tab()
        self.assertFalse(tab.vat_enabled.isChecked())
        self.assertEqual(tab.vat_rate.text(), "14")
        tab.vat_enabled.setChecked(True)
        tab.vat_rate.setText("15")
        tab.reason.setText("تجربة على قاعدة اختبار")
        tab.save()
        saved = tax_settings.load(self.con)
        self.assertEqual((saved.enabled, saved.rate_bp), (True, 1500))
        self.assertIn("تجربة على قاعدة اختبار", tab.last.text())
        self.assertEqual(tab.reason.text(), "")

    def test_disabling_or_lowering_asks_first_and_a_refusal_writes_nothing(self):
        from unittest.mock import patch

        from morv.infra import tax_settings
        tab = self.tab()
        tab.vat_enabled.setChecked(True)
        tab.reason.setText("تفعيل تجريبي")
        tab.save()
        for change in (lambda: tab.vat_enabled.setChecked(False), lambda: tab.vat_rate.setText("12")):
            tab.vat_enabled.setChecked(True)
            tab.vat_rate.setText("14")
            change()
            tab.reason.setText("تغيير تجريبي")
            with patch("morv.ui.tax_settings.ask", return_value=False) as asked:
                tab.save()
            self.assertEqual(asked.call_count, 1)
            self.assertEqual(tax_settings.load(self.con), tax_settings.TaxSettings(enabled=True, rate_bp=1400))
        tab.vat_rate.setText("12")
        with patch("morv.ui.tax_settings.ask", return_value=True) as asked:
            tab.save()
        self.assertIn("14", asked.call_args.args[2])
        self.assertEqual(tax_settings.load(self.con).rate_bp, 1200)

    def test_raising_the_rate_does_not_ask(self):
        from unittest.mock import patch
        tab = self.tab()
        tab.vat_rate.setText("15")
        tab.reason.setText("رفع تجريبي")
        with patch("morv.ui.tax_settings.ask") as asked:
            tab.save()
        asked.assert_not_called()

    def test_a_missing_reason_or_a_bad_rate_writes_nothing_and_shows_the_error(self):
        from morv.infra import tax_settings
        tab = self.tab()
        tab.vat_enabled.setChecked(True)
        tab.save()
        self.assertFalse(tax_settings.load(self.con).enabled)
        self.assertTrue(tab.notice.text())
        tab.reason.setText("سبب كافٍ")
        tab.vat_rate.setText("abc")
        tab.save()
        self.assertFalse(tax_settings.load(self.con).enabled)

    def test_installment_tax_options_save_with_reference_data_and_base(self):
        from morv.infra import tax_settings
        tab = self.tab()
        self.assertTrue(tab.interest_enabled.isEnabled())
        self.assertEqual(tab.base.currentData(), "before_tax")
        tab.reference_rate.setText("20")
        tab.reference_date.setText("2026-11-01")
        tab.interest_enabled.setChecked(True)
        tab.reason.setText("محاولة دون ضريبة عامة")
        tab.save()
        self.assertFalse(tax_settings.load(self.con).installment_enabled)       # general VAT is still off
        tab.vat_enabled.setChecked(True)
        tab.base.setCurrentIndex(tab.base.findData("after_tax"))
        tab.reason.setText("إعداد تجريبي")
        tab.save()
        saved = tax_settings.load(self.con)
        self.assertEqual((saved.reference_rate_bp, saved.reference_date, saved.installment_enabled,
                          saved.installment_base), (2000, "2026-11-01", True, "after_tax"))

    def test_a_non_manager_sees_the_page_read_only(self):
        tab = self.tab(self.cashier_session)
        for widget in (tab.vat_enabled, tab.vat_rate, tab.reference_rate, tab.reason, tab.save_btn):
            self.assertFalse(widget.isEnabled())
        self.assertTrue(tab.notice.text())

    def test_the_hub_opens_the_tax_page(self):
        from morv.ui.settings_page import SettingsPage
        from morv.ui.widgets import dispose
        page = SettingsPage(self.session)
        self.addCleanup(dispose, page, self.app)
        self.assertIn("tax", page.links)
        self.assertTrue(page.open_page("tax"))
        self.assertEqual(page.title_for("tax"), "الضريبة")


if __name__ == "__main__":
    unittest.main()
