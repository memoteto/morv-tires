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

    def test_create_and_revise_general_quote_without_posting(self):
        from morv.infra import sale_quotes
        from morv.ui.sale_quote_dialog import SaleQuoteDialog

        item = self.con.execute("SELECT id FROM items WHERE code='SV-1'").fetchone()[0]
        dialog = self.destroy_on_cleanup(SaleQuoteDialog(self.session))
        self.assertIsNone(dialog.reason)
        self.assertEqual(dialog.customer.text(), "")
        self.assertFalse(dialog.customer.pending)
        dialog._add_row(item, "service", "خدمة وهمية")
        self.assertEqual(dialog._totals.total, 100)
        dialog.save()
        self.assertIsNotNone(dialog.saved)
        quote = sale_quotes.get_quote(self.con, self.admin, dialog.saved.quote_id)
        self.assertEqual(quote["customer"]["name"], "عرض سعر عام")
        self.assertEqual(quote["totals"]["total"], 100)
        revised = self.destroy_on_cleanup(SaleQuoteDialog(self.session, quote))
        self.assertIsNotNone(revised.reason)
        self.assertTrue(revised.isAncestorOf(revised.reason))
        revised._rows[0]["qty"].setValue(2)
        revised.reason.setText("تعديل الكمية")
        revised.save()
        self.assertEqual(revised.saved.revision_no, 2)
        self.assertEqual(sale_quotes.get_quote(self.con, self.admin, quote["quote_id"])["totals"]["total"], 200)
        self.assertEqual(self.con.execute("SELECT count(*) FROM sales").fetchone()[0], 0)
        self.assertEqual(self.con.execute("SELECT count(*) FROM stock_issues").fetchone()[0], 0)

    def test_revising_a_wholesale_customers_quote_prices_new_rows_at_the_customer_tier(self):
        from morv.core.text import norm_ar
        from morv.infra import customers, sale_quotes, users
        from morv.ui.sale_quote_dialog import SaleQuoteDialog
        from morv.ui.session import Session

        item = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('service','SV-T','خدمة بفئات',?,200000,150000,140000)", (norm_ar("خدمة بفئات"),)).lastrowid
        customer = customers.create(self.con, self.admin,
                                    customers.Customer(None, "ورشة وهمية", "01000000011", price_level="wholesale"))
        user = users.create_user(self.con, self.admin, "staff", "Staff", "Cash12345", "cashier")
        cashier = Session(self.con, user)
        first = self.destroy_on_cleanup(SaleQuoteDialog(cashier))
        first._pick_customer(customers.get_search_row(self.con, customer.id))
        first._add_row(item, "service", "خدمة بفئات")
        self.assertEqual(first._rows[0]["price"].text(), "1500.00")
        first.save()
        self.assertIsNotNone(first.saved, first.notice.text())
        revised = self.destroy_on_cleanup(
            SaleQuoteDialog(cashier, sale_quotes.get_quote(self.con, user, first.saved.quote_id)))
        self.assertFalse(revised.tier.isEnabled(), "a cashier cannot move the tier by hand")
        self.assertEqual(revised.tier.currentData(), "wholesale")
        revised._add_row(item, "service", "خدمة بفئات")
        self.assertEqual([row["price"].text() for row in revised._rows], ["1500.00", "1500.00"])

    def test_pending_name_blocks_save_and_registration_selects_customer(self):
        from unittest.mock import patch

        from morv.infra import sale_quotes
        from morv.ui.party_search import QuickCustomerDialog
        from morv.ui.sale_quote_dialog import SaleQuoteDialog

        item = self.con.execute("SELECT id FROM items WHERE code='SV-1'").fetchone()[0]
        dialog = self.destroy_on_cleanup(SaleQuoteDialog(self.session))
        dialog._add_row(item, "service", "خدمة وهمية")
        dialog.customer.setText("01099998888")
        dialog.save()
        self.assertIsNone(dialog.saved)
        self.assertEqual(self.con.execute("SELECT count(*) FROM sale_quotes").fetchone()[0], 0)

        def register(form):
            self.assertEqual(form.mobile_edit.text(), "01099998888")
            form.name_edit.setText("عميل عرض جديد")
            form.save()
            self.assertIsNotNone(form.created)
            return form.result()

        with patch.object(QuickCustomerDialog, "exec", register):
            dialog.customer._new()
        self.assertFalse(dialog.customer.pending)
        self.assertEqual(dialog.customer.text(), "عميل عرض جديد")
        dialog.save()
        self.assertIsNotNone(dialog.saved)
        quote = sale_quotes.get_quote(self.con, self.admin, dialog.saved.quote_id)
        self.assertIsNotNone(quote["customer_id"])
        self.assertEqual(quote["customer"]["name"], "عميل عرض جديد")
        self.assertEqual(self.con.execute("SELECT count(*) FROM customers").fetchone()[0], 1)
        self.assertEqual(self.con.execute("SELECT count(*) FROM sales").fetchone()[0], 0)
