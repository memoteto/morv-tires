"""Offscreen quote UI: shared editor, invoice navigation and permission gates."""
import unittest

from tests.qt_app import require_qt
from tests.test_ui_sales import _Fixture


@require_qt()
class SaleQuoteUiTest(_Fixture, unittest.TestCase):
    def test_quotes_tab_is_independent_and_global_search_targets_invoices(self):
        from unittest.mock import patch

        from morv.infra import users
        from morv.ui.sales_page import SalesWorkspace
        from morv.ui.session import Session

        section = self.destroy_on_cleanup(SalesWorkspace(self.session))
        self.assertEqual(section.tabs.count(), 2)
        section.tabs.setCurrentWidget(section.quotes_page)
        with patch.object(section.list_page, "open_search_record") as open_record:
            section.open_search_record(123, lambda: True)
            open_record.assert_called_once()
            self.assertIs(section.tabs.currentWidget(), section.list_page)
        section.tabs.setCurrentWidget(section.quotes_page)
        self.assertIs(section.show_invoice_list(), section.list_page)
        self.assertIs(section.tabs.currentWidget(), section.list_page)
        cashier = users.create_user(self.con, self.admin, "staff", "Staff", "Cash12345", "cashier")
        users.set_permission(self.con, self.admin, cashier.id, "sales.quote.view", False)
        restricted = self.destroy_on_cleanup(SalesWorkspace(Session(self.con, cashier)))
        self.assertEqual(restricted.tabs.count(), 1)

    def test_create_and_revise_guest_quote_without_posting(self):
        from morv.infra import sale_quotes
        from morv.ui.sale_quote_dialog import SaleQuoteDialog

        item = self.con.execute("SELECT id FROM items WHERE code='SV-1'").fetchone()[0]
        dialog = self.destroy_on_cleanup(SaleQuoteDialog(self.session))
        dialog.guest.setChecked(True)
        dialog.guest_name.setText("عميل اختبار")
        dialog._add_row(item, "service", "خدمة وهمية")
        self.assertEqual(dialog._totals.total, 100)
        dialog.save()
        self.assertIsNotNone(dialog.saved)
        quote = sale_quotes.get_quote(self.con, self.admin, dialog.saved.quote_id)
        self.assertEqual(quote["customer"]["name"], "عميل اختبار")
        self.assertEqual(quote["totals"]["total"], 100)
        revised = self.destroy_on_cleanup(SaleQuoteDialog(self.session, quote))
        revised._rows[0]["qty"].setValue(2)
        revised.reason.setText("تعديل الكمية")
        revised.save()
        self.assertEqual(revised.saved.revision_no, 2)
        self.assertEqual(sale_quotes.get_quote(self.con, self.admin, quote["quote_id"])["totals"]["total"], 200)
        self.assertEqual(self.con.execute("SELECT count(*) FROM sales").fetchone()[0], 0)
        self.assertEqual(self.con.execute("SELECT count(*) FROM stock_issues").fetchone()[0], 0)
