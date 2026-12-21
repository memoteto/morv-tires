"""Configured sales options hide fields, keep draft prices and preserve posted payments."""
import unittest

from tests.qt_app import require_qt
from tests.test_ui_sales import _Fixture


@require_qt()
class SalesOptionsUiTest(_Fixture, unittest.TestCase):
    def configure(self, methods, tiers):
        from morv.infra import sales_options
        return sales_options.save(self.con, self.admin, payment_methods=methods, price_tiers=tiers)

    def item(self):
        self.con.execute("UPDATE items SET price_retail=100, price_wholesale=200, price_super=300 WHERE code='SV-1'")
        return self.con.execute("SELECT id FROM items WHERE code='SV-1'").fetchone()[0]

    def test_settings_form_saves_and_refuses_empty_groups(self):
        from morv.infra import sales_options
        from morv.ui.settings_page import SettingsPage
        hub = self.destroy_on_cleanup(SettingsPage(self.session))
        self.assertTrue(hub.open_page("sales_options"))
        tab = hub.destinations["sales_options"]
        for key, control in tab.payments.items():
            control.setChecked(key == "wallet")
        for key, control in tab.tiers.items():
            control.setChecked(key == "wholesale")
        tab.save()
        saved = sales_options.load(self.con)
        self.assertEqual(saved.payment_methods, ("wallet",))
        self.assertEqual(saved.price_tiers, ("wholesale",))
        tab.payments["wallet"].setChecked(False)
        tab.save()
        self.assertEqual(sales_options.load(self.con), saved)
        self.assertIn("فعّل خيارًا واحدًا", tab.notice.text())

    def test_default_choices_keep_approved_labels_and_shell_import(self):
        from morv.ui.dashboard_page import POS_PAYMENT_LABELS as dashboard_labels
        from morv.ui.pos_page import PosPage
        from morv.ui.sales_presentation import POS_PAYMENT_LABELS, TIER_LABELS
        from morv.ui.shell import MainWindow

        self.assertIs(dashboard_labels, POS_PAYMENT_LABELS)
        self.assertTrue(callable(MainWindow))
        page = self.destroy_on_cleanup(PosPage(self.session))
        self.assertEqual(
            [(page.tier_combo.itemData(i), page.tier_combo.itemText(i))
             for i in range(page.tier_combo.count())], list(TIER_LABELS.items()))
        self.assertEqual(
            [(page.pay1_method.itemData(i), page.pay1_method.itemText(i))
             for i in range(page.pay1_method.count())], list(POS_PAYMENT_LABELS.items()))
        self.assertEqual(
            [page.pay2_method.itemData(i) for i in range(page.pay2_method.count())],
            [None, "cash", "card", "transfer", "wallet", "credit"])
        self.assertFalse(page.tier_field.isHidden())
        self.assertFalse(page.split_btn.isHidden())

    def test_single_tier_and_payment_are_used_and_reset(self):
        from PySide6.QtWidgets import QLabel
        from morv.ui.pos_page import PosPage
        self.configure(("wallet",), ("wholesale",))
        item = self.item()
        page = self.destroy_on_cleanup(PosPage(self.session))
        self.assertFalse(page.has_draft())
        self.assertTrue(page.tier_field.isHidden())
        self.assertFalse(any(label.text().startswith("فئة السعر:") for label in page.findChildren(QLabel)))
        self.assertTrue(page.split_btn.isHidden())
        self.assertEqual(page.pay1_method.count(), 1)
        self.assertEqual(page.pay1_method.currentData(), "wallet")
        page._add_row(item, "service", "خدمة")
        self.assertEqual(page.total_minor(), 200)
        page.pay1_ref.setText("W-001")
        page.post()
        self.assertIsNotNone(page.posted)
        self.assertEqual(self.con.execute("SELECT method,amount FROM sale_payments").fetchall(), [("wallet", 200)])
        self.assertEqual(page.pay1_method.currentData(), "wallet")
        self.assertEqual(page.tier, "wholesale")
        self.assertFalse(page.has_draft())
        before = self.con.execute("SELECT * FROM sale_payments").fetchall()
        self.configure(("cash",), ("retail",))
        page.refresh()
        self.assertEqual(page.pay1_method.currentData(), "cash")
        self.assertEqual(self.con.execute("SELECT * FROM sale_payments").fetchall(), before)

    def test_empty_page_refreshes_but_open_draft_keeps_choices(self):
        from morv.ui.pos_page import PosPage
        item = self.item()
        page = self.destroy_on_cleanup(PosPage(self.session))
        self.configure(("cash", "wallet"), ("wholesale", "super"))
        page.refresh()
        self.assertEqual(page.tier, "wholesale")
        self.assertEqual(page.pay1_method.count(), 2)
        self.assertFalse(page.tier_field.isHidden())
        self.assertEqual([page.pay2_method.itemData(i) for i in range(page.pay2_method.count())], [None, "cash", "wallet"])
        page._add_row(item, "service", "خدمة")
        self.configure(("card",), ("super",))
        page.refresh()
        self.assertEqual(page.total_minor(), 200)
        self.assertEqual(page.pay1_method.currentData(), "cash")
        page._reset_after_post()
        self.assertEqual(page.pay1_method.currentData(), "card")
        self.assertEqual(page.tier, "super")
        self.assertFalse(page.has_draft())

    def test_quote_preserves_previous_saved_price_and_uses_single_tier_for_new_rows(self):
        from morv.infra import sale_quotes
        from morv.ui.sale_quote_dialog import SaleQuoteDialog
        item = self.item()
        original = self.destroy_on_cleanup(SaleQuoteDialog(self.session))
        original._add_row(item, "service", "خدمة")
        original.save()
        self.assertIsNotNone(original.saved)
        quote = sale_quotes.get_quote(self.con, self.admin, original.saved.quote_id)
        self.configure(("cash",), ("super",))
        revised = self.destroy_on_cleanup(SaleQuoteDialog(self.session, quote))
        self.assertTrue(revised.tier_field.isHidden())
        self.assertEqual(revised._rows[0]["price"].text(), "1.00")
        new = self.destroy_on_cleanup(SaleQuoteDialog(self.session))
        new._add_row(item, "service", "خدمة")
        self.assertEqual(new._rows[0]["price"].text(), "3.00")
