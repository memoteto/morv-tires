"""Balance sheet over real documents: instalments, defective stock, NRV, VAT and customer deposits."""
from datetime import date, timedelta
from unittest.mock import patch

from morv.core.sales_rules import Payment
from morv.infra import (customer_deposits, defective_disposals as dd, installments, interest_recognition,
                        inventory_writedowns as nw, purchasing, sale_returns, sales, settings, treasury)
from morv.infra.purchasing import PurchaseLine
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn
from tests import test_reports_batch2 as base
from tests.balance_sheet_check import SheetChecks
from tests.defective_helpers import Stage1Base

TODAY = date.today().isoformat()
DAYS = [(date(2026, 10, 30) + timedelta(days=n)).isoformat() for n in range(37)] + [TODAY]


class NrvAndDefectiveTest(SheetChecks, Stage1Base):
    def sweep(self):
        for day in DAYS:
            self.assert_sound(day)

    def test_writedown_release_by_sale_and_void_follow_the_allowance_account(self):
        self.assertNotIn("1490", self.lines(self.assert_sound("2026-11-04")))
        self.writedown([self.layers[0]], 95000)                      # 4 x 120000 down to 95000: W = 100000
        self.assertEqual(self.lines(self.assert_sound("2026-11-05"))["1490"].amount, -100000)
        self.assertNotIn("1490", self.lines(self.assert_sound("2026-11-04")))
        self.sell(1, "sale-bs-0001", "2026-11-10")                    # a quarter of the allowance is released
        self.assertEqual(self.lines(self.assert_sound("2026-11-10"))["1490"].amount, -75000)
        self.sweep()

    def test_voiding_a_writedown_removes_the_allowance(self):
        d = nw.prepare(self.con, self.admin, request_key="nw-bs-void-1", valuation_date="2026-11-05", reason="هبوط",
                       basis="عروض", lines=[nw.LineIn(self.layers[1], 100000, 0)])
        nw.approve(self.con, self.admin, writedown_id=d.id)
        self.assertIn("1490", self.lines(self.assert_sound("2026-11-06")))
        nw.void(self.con, self.admin, request_key="nw-bs-void-2", writedown_id=d.id, void_date=TODAY, reason="خطأ")
        self.assertNotIn("1490", self.lines(self.assert_sound(TODAY)))
        self.assertIn("1490", self.lines(self.assert_sound("2026-11-06")))     # history is untouched
        self.sweep()

    def test_defective_return_impairment_recovery_and_sale_keep_every_day_sound(self):
        self.writedown([self.layers[0]], 95000)
        sale, line = self.sell(4, "sale-bs-0002")
        self.defect(sale, line, 4, "ret-bs-0001")
        self.assertIn("1430", self.lines(self.assert_sound("2026-11-12")))
        seg = self.con.execute("SELECT id FROM defective_stock").fetchone()[0]
        dd.classify(self.con, self.admin, request_key="cls-bs-0001", segment_ids=[seg], status="cosmetic",
                    disposal_date="2026-11-15", reason="فحص", reference="فحص-1")
        dd.impair(self.con, self.admin, request_key="imp-bs-0001", lines=[dd.SegmentIn(seg, 100000)],
                  disposal_date="2026-11-16", reason="هبوط", reference="عرض-1")
        after_impair = self.assert_sound("2026-11-16")
        self.assertLess(after_impair.assets_total, self.assert_sound("2026-11-15").assets_total)
        dd.recover(self.con, self.admin, request_key="rec-bs-0001", lines=[dd.SegmentIn(seg, 100000)],
                   disposal_date="2026-11-18", reason="تعافي", reference="عرض-2")
        self.assertGreater(self.assert_sound("2026-11-18").assets_total, after_impair.assets_total)
        sales.post_sale(self.con, self.admin, request_key="dsale-bs-0001", customer_id=None, sale_date="2026-11-20",
                        lines=[SaleLineIn(self.tire, 2, 70000, defective=((seg, 2),))],
                        payments=[Payment("cash", 140000, received=140000)])
        self.assert_sound("2026-11-20")
        settings.put(self.con, dd.SCRAP_KEY, "1")
        dd.scrap_loss(self.con, self.admin, request_key="scrap-bs-0001", lines=[dd.ScrapIn(seg, 1)],
                      disposal_date="2026-11-22", reason="تلف", reference="شطب-1")
        self.sweep()


class DocumentsTest(SheetChecks, base._Base):
    def setUp(self):
        super().setUp()
        self.sup = self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('م','م','01000000001') "
                                    "RETURNING id").fetchone()[0]
        self.cust = self.con.execute("INSERT INTO customers (name, name_norm, mobile, credit_limit) VALUES "
                                     "('ع','ع','01000000012',100000000) RETURNING id").fetchone()[0]
        self.service = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('service','SV-1','خدمة','خدمه',1200000,1200000,1200000) RETURNING id").fetchone()[0]
        self.tire = self.item("tire", "TR-1")

    def sweep(self, *days):
        for day in days or DAYS:
            self.assert_sound(day)

    def test_instalment_contract_down_payment_collection_interest_and_full_return(self):
        sale = sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=self.cust,
                               lines=[SaleLineIn(self.service, 1, 1200000)], payments=[Payment("installment", 1200000)],
                               sale_date="2026-10-10")
        self.assert_sound("2026-10-10")
        contract = installments.post_contract(
            self.con, self.admin, request_key=self.key("ic"), sale_id=sale.id, down=200000, rate_bp=1500, months=10,
            first_due="2026-11-13", national_id="29001011201234", down_method="card", contract_date="2026-10-13")
        after_contract = self.assert_sound("2026-10-13")
        shown = self.lines(after_contract)
        self.assertIn("1320", shown)
        self.assertIn("2410", {line.code for sec in after_contract.liabilities for line in sec.lines})
        self.assertIn("1220", shown)                                   # the down payment on card
        installments.collect_payment(self.con, self.admin, request_key=self.key("pay"), contract_id=contract.id,
                                     amount=115000, method="cash", payment_date="2026-11-13")
        self.assert_sound("2026-11-13")
        before = self.assert_sound(TODAY)
        interest_recognition.recognise_month(self.con, self.admin, contract_id=contract.id, period="2026-10")
        recognised = self.assert_sound(TODAY)
        self.assertGreater(recognised.result, before.result)            # earned interest enters the result
        self.assertEqual(self.lines(recognised)["1320"].amount, self.lines(before)["1320"].amount)   # cash-neutral
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=sale.id,
                                 lines=[ReturnLineIn(line, 1, "sound")], reason="إلغاء", return_date=TODAY)
        self.assert_sound(TODAY)
        self.sweep()

    def test_real_vat_on_sale_purchase_and_return_with_non_zero_balances(self):
        settings.put(self.con, "tax.enabled", "1")
        settings.put(self.con, "tax.rate", "1400")
        purchasing.post_invoice(self.con, self.admin, request_key=self.key("buy"), supplier_id=self.sup,
                                supplier_invoice_no="S-1", invoice_date="2026-11-01",
                                lines=[PurchaseLine(self.tire, 4, 100_000, "2024", input_tax_rate=1400,
                                                    input_tax_deductible=True)])
        bought = self.lines(self.assert_sound("2026-11-01"))
        self.assertGreater(bought["1520"].amount, 0)                   # deductible input VAT is an asset
        sale = sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=None,
                               lines=[SaleLineIn(self.tire, 3, 200_000)],
                               payments=[Payment("cash", 684_000, received=684_000)], sale_date="2026-11-10",
                               prices_tax_inclusive=False)
        sold = self.assert_sound("2026-11-10")
        output = [line for sec in sold.liabilities for line in sec.lines if line.code == "2350"]
        self.assertEqual(output[0].amount, 84_000)                     # 14% of the 600000 net
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=sale.id,
                                 lines=[ReturnLineIn(line, 1, "sound")], reason="سبب", refund_method="cash",
                                 return_date="2026-11-12")
        returned = self.assert_sound("2026-11-12")
        self.assertEqual([x.amount for sec in returned.liabilities for x in sec.lines if x.code == "2350"], [56_000])
        self.sweep()

    def test_deposit_applied_to_an_invoice_then_reversed_and_refunded(self):
        def doc(kind, amount, day, method="cash"):
            return customer_deposits.post_document(
                self.con, self.admin, request_key=self.key("d"), customer_id=self.cust, kind=kind, amount=amount,
                method=None if kind == "apply" else method, doc_date=day)
        doc("deposit", 80_000, "2026-11-02", "transfer")
        self.assertEqual(self.lines(self.assert_sound("2026-11-02"))["2340"].amount, 80_000)
        sale = sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=self.cust,
                               lines=[SaleLineIn(self.service, 1, 50_000)], payments=[Payment("credit", 50_000)],
                               sale_date="2026-11-05")
        self.assert_sound("2026-11-05")
        applied = doc("apply", 50_000, "2026-11-06")
        after_apply = self.lines(self.assert_sound("2026-11-06"))
        self.assertEqual(after_apply["2340"].amount, 30_000)
        self.assertNotIn("1310", after_apply)
        with patch("morv.infra.customer_deposits.date") as clock:
            clock.today.return_value = date(2026, 11, 7)
            customer_deposits.reverse_document(self.con, self.admin, request_key=self.key("rev"), document_id=applied.id,
                                               reason="خطأ")
        self.assertEqual(self.lines(self.assert_sound("2026-11-06"))["2340"].amount, 30_000)
        reversed_ = self.lines(self.assert_sound("2026-11-07"))
        self.assertEqual((reversed_["2340"].amount, reversed_["1310"].amount), (80_000, 50_000))
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=sale.id,
                                 lines=[ReturnLineIn(line, 1)], reason="إلغاء", return_date="2026-11-08")
        treasury.post_movement(self.con, self.admin, request_key=self.key("fund"), kind="transfer",
                               amount=80_000, memo="تمويل فعلي للرد", money_account="1210",
                               other_account="1110", movement_date="2026-11-09")
        doc("refund", 80_000, "2026-11-09")
        self.sweep()
