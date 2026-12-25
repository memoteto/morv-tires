"""Sale return dialog: a mixed invoice shows how much goes back in money and how much settles on the account."""
import unittest

from tests.qt_app import require_qt
from tests.test_ui_sales import _Fixture


@require_qt()
class SaleReturnSplitUiTest(_Fixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.item = self.con.execute("SELECT id FROM items WHERE code='SV-1'").fetchone()[0]
        self.customer = self.con.execute(
            "INSERT INTO customers (name, name_norm, mobile, credit_limit) "
            "VALUES ('عميل وهمي','عميل وهمي','01000000011',500000) RETURNING id").fetchone()[0]
        self.n = 0

    def sell(self, cash, credit):
        from morv.core.sales_rules import Payment
        from morv.infra import sales
        from morv.infra.sales import SaleLineIn
        self.n += 1
        payments = [Payment("cash", cash, received=cash)] if cash else []
        if credit:
            payments.append(Payment("credit", credit))
        return sales.post_sale(
            self.con, self.admin, request_key=f"split-key-{self.n:04d}", customer_id=self.customer,
            lines=[SaleLineIn(self.item, (cash + credit) // 100, 100)], payments=payments, sale_date="2026-11-10")

    def collect(self, amount):
        from morv.infra import customer_receipts
        customer_receipts.post_receipt(self.con, self.admin, request_key="split-receipt-1", customer_id=self.customer,
                                       amount=amount, method="cash", receipt_date="2026-11-11")

    def dialog(self, sale, method="cash"):
        from morv.infra import sale_view
        from morv.ui.sale_return_dialog import SaleReturnDialog
        con = self.session.con
        dlg = self.destroy_on_cleanup(SaleReturnDialog(
            self.session, sale_view.get_sale(con, sale.id), sale_view.returnable_lines(con, sale.id),
            sale_view.refund_methods(con, sale.id)))
        dlg.return_date.setText("2026-11-12")
        dlg.reason.setCurrentText("طلب العميل")
        dlg.model.select_all()
        dlg.refund.setCurrentIndex(dlg.refund.findData(method))
        return dlg

    def posted_split(self):
        return self.con.execute("SELECT total, credit_part FROM sale_returns ORDER BY id DESC").fetchone()

    def test_a_mixed_invoice_return_in_cash_names_the_part_that_stays_on_the_account(self):
        dlg = self.dialog(self.sell(40000, 60000))
        text = dlg.refund_breakdown.text()
        self.assertIn("400.00", text)
        self.assertIn("600.00", text)
        self.assertIn("مديونية العميل", text)
        dlg.post()
        self.assertEqual(self.posted_split(), (100000, 60000))

    def test_a_collected_credit_invoice_names_what_was_collected_and_what_is_still_owed(self):
        dlg = self.dialog(self.sell(0, 100000))
        self.collect(30000)
        dlg.reason.setCurrentText("طلب العميل")
        dlg._refresh_total()
        text = dlg.refund_breakdown.text()
        self.assertIn("300.00", text)
        self.assertIn("700.00", text)
        dlg.post()
        self.assertEqual(self.posted_split(), (100000, 70000))

    def test_the_text_follows_the_chosen_refund_method(self):
        dlg = self.dialog(self.sell(40000, 60000))
        dlg.refund.setCurrentIndex(dlg.refund.findData("credit"))
        self.assertNotIn("400.00", dlg.refund_breakdown.text())
        self.assertIn("على حساب العميل", dlg.refund_breakdown.text())

    def test_an_invoice_paid_in_money_shows_no_account_line(self):
        from morv.core.sales_rules import Payment
        from morv.infra import sales
        from morv.infra.sales import SaleLineIn
        sale = sales.post_sale(self.con, self.admin, request_key="split-key-cash1", customer_id=None,
                               lines=[SaleLineIn(self.item, 2, 100)], payments=[Payment("cash", 200, received=200)],
                               sale_date="2026-11-10")
        dlg = self.dialog(sale)
        self.assertNotIn("مديونية", dlg.refund_breakdown.text())

    def test_money_back_on_an_uncollected_credit_invoice_is_explained_before_posting(self):
        dlg = self.dialog(self.sell(0, 100000))
        self.assertIn("اختر الرد على حساب العميل", dlg.refund_breakdown.text())


if __name__ == "__main__":
    unittest.main()
