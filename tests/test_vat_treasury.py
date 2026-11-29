"""VAT treasury settlement, payment, reversal and preservation of pre-upgrade movements."""
import sqlite3
import unittest
from datetime import date
from unittest.mock import patch

from morv.core.sales_rules import Payment
from morv.infra import ledger, purchasing, reports, sales, settings, treasury
from morv.infra.db.connection import transaction
from morv.infra.db.migrator import current_version, migrate
from morv.infra.purchasing import PurchaseLine
from morv.infra.sales import SaleLineIn
from tests.test_sale_output_vat import _Fixture


class VatTreasuryTest(_Fixture, unittest.TestCase):
    version = 41

    def seed(self, *, buy=50000, sell=100000):
        settings.put(self.con, "tax.enabled", "1")
        settings.put(self.con, "tax.rate", "1400")
        purchasing.post_invoice(self.con, self.admin, request_key="tax-input-01", supplier_id=self.supplier,
                                supplier_invoice_no="TAX-INPUT", invoice_date="2026-11-02",
                                lines=[PurchaseLine(self.tire, 1, buy, "2324", input_tax_rate=1400,
                                                    input_tax_deductible=True)], prices_tax_inclusive=False)
        self.post("tax-output-01", [SaleLineIn(self.tire, 1, sell)],
                  [Payment("cash", sell + sell * 14 // 100, received=sell + sell * 14 // 100)],
                  prices_tax_inclusive=False)

    def pos(self, cutoff="2026-11-10", day="2026-11-11"):
        return treasury.vat_position(self.con, cutoff, day)

    def move(self, kind, amount, key, **kw):
        args = dict(request_key=key, kind=kind, amount=amount, memo="اختبار الضريبة", expected=self.pos())
        args.update(kw)
        return treasury.post_vat_movement(self.con, self.admin, **args)

    def test_settlement_and_payment_report_and_reversal(self):
        self.seed()
        old = self.pos()
        self.assertEqual((old.input_balance, old.output_balance, old.offset, old.payable), (7000, 14000, 7000, 7000))
        stock = self.snapshot(("stock_lots", "cost_layers", "sales", "purchase_invoices"))
        cash = self.balance("1110")
        settled = self.move("vat_settlement", 7000, "vat-settle-01", expected=old)
        self.assertTrue(self.move("vat_settlement", 7000, "vat-settle-01", expected=old).replayed)
        self.assertEqual((self.balance("1520"), self.balance("2350"), self.balance("1110")), (0, -7000, cash))
        with self.assertRaises(treasury.TreasuryError):
            self.move("vat_settlement", 7000, "vat-settle-02")
        first = self.move("vat_payment", 3000, "vat-payment-01", money_account="1110", reference="RECEIPT-1")
        with self.assertRaises(treasury.TreasuryError):
            self.move("vat_payment", 3000, "vat-payment-02", money_account="1110", reference="receipt-1", confirmed=True)
        with self.assertRaises(treasury.TreasuryError):
            self.move("vat_payment", 4001, "vat-payment-03", money_account="1110", reference="RECEIPT-2", confirmed=True)
        self.move("vat_payment", 4000, "vat-payment-04", money_account="1110", reference="RECEIPT-2")
        self.assertEqual((self.balance("1520"), self.balance("2350"), self.balance("1110")), (0, 0, cash - 7000))
        table = reports.vat(self.con, "2026-11-01", "2026-11-11")
        values = dict(c for _, c in table.rows)
        self.assertIn("تطابق الدفتر", table.subtitle)
        self.assertEqual(values["تسويات الضريبة بين الحسابين (صافي العكس)"], 7000)
        self.assertEqual(values["سداد الضريبة (صافي العكس)"], 7000)
        self.assertEqual(values["صافي الرصيد الختامي (دائن / مدين بالسالب)"], 0)
        with patch("morv.infra.treasury.date") as clock:
            clock.today.return_value = date(2026, 11, 12)
            treasury.reverse_movement(self.con, self.admin, request_key="vat-reverse-01", movement_id=first.id,
                                      memo="اختبار عكس السداد")
            treasury.reverse_movement(self.con, self.admin, request_key="vat-reverse-02", movement_id=settled.id,
                                      memo="اختبار عكس التسوية")
        self.assertEqual((self.balance("1520"), self.balance("2350")), (7000, -10000))
        table = reports.vat(self.con, "2026-11-01", "2026-11-12")
        self.assertIn("تطابق الدفتر", table.subtitle)
        self.assertEqual(dict(c for _, c in table.rows)["سداد الضريبة (صافي العكس)"], 4000)
        self.assertEqual(stock, self.snapshot(("stock_lots", "cost_layers", "sales", "purchase_invoices")))
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_paid_later_cutoff_cannot_be_paid_again_through_older_cutoff(self):
        settings.put(self.con, "tax.enabled", "1")
        settings.put(self.con, "tax.rate", "1400")

        def sell(key, day):
            sales.post_sale(self.con, self.admin, request_key=key, customer_id=None, sale_date=day,
                            lines=[SaleLineIn(self.service, 1, 100000)],
                            payments=[Payment("cash", 114000, received=114000)],
                            prices_tax_inclusive=False)

        sell("vat-period-sale-01", "2026-11-03")
        sell("vat-period-sale-02", "2026-11-10")
        later = self.pos("2026-11-10", "2026-11-11")
        self.assertEqual((later.offset, later.payable), (0, 28000))
        self.move("vat_payment", 28000, "vat-period-pay-01", expected=later,
                  money_account="1110", reference="PERIOD-RECEIPT-1")
        self.assertEqual(self.balance("2350"), 0)

        sell("vat-period-sale-03", "2026-11-20")
        older = self.pos("2026-11-03", "2026-11-21")
        self.assertEqual(self.balance("2350"), -14000)
        before = self.snapshot(("treasury_movements", "journal_entries", "journal_lines"))
        with self.assertRaises(treasury.TreasuryError):
            self.move("vat_payment", 14000, "vat-period-pay-02", expected=older,
                      money_account="1110", reference="PERIOD-RECEIPT-2", confirmed=True)
        self.assertEqual(before, self.snapshot(before))
        self.assertEqual(self.balance("2350"), -14000)

    def test_current_cutoff_can_pay_remaining_vat_after_earlier_payment(self):
        settings.put(self.con, "tax.enabled", "1")
        settings.put(self.con, "tax.rate", "1400")
        for n, day in enumerate(("2026-11-03", "2026-11-20"), start=1):
            sales.post_sale(self.con, self.admin, request_key=f"vat-current-sale-{n}", customer_id=None, sale_date=day,
                            lines=[SaleLineIn(self.service, 1, 100000)],
                            payments=[Payment("cash", 114000, received=114000)],
                            prices_tax_inclusive=False)
        first = self.pos("2026-11-03", "2026-11-04")
        self.move("vat_payment", 14000, "vat-current-pay-01", expected=first,
                  money_account="1110", reference="CURRENT-1")
        current = self.pos("2026-11-20", "2026-11-21")
        self.assertEqual((current.offset, current.payable), (0, 14000))
        self.move("vat_payment", 7000, "vat-current-pay-02", expected=current,
                  money_account="1110", reference="CURRENT-2")
        self.move("vat_payment", 7000, "vat-current-pay-03",
                  expected=self.pos("2026-11-20", "2026-11-21"),
                  money_account="1110", reference="CURRENT-3", confirmed=True)
        self.assertEqual(self.balance("2350"), 0)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_input_surplus_and_stale_preview(self):
        self.seed(buy=100000, sell=90000)
        old = self.pos()
        self.assertEqual((old.offset, old.payable), (12600, 0))
        self.move("vat_settlement", 12600, "vat-surplus-01")
        self.assertEqual((self.balance("1520"), self.balance("2350")), (1400, 0))
        with self.assertRaises(treasury.TreasuryError):
            self.move("vat_payment", 1, "vat-surplus-02", money_account="1110", reference="VAT-SURPLUS")
        with self.assertRaisesRegex(treasury.TreasuryError, "تغيّرت"):
            self.move("vat_settlement", 12600, "vat-surplus-03", expected=old)

    def test_no_payment_before_netting_no_unauthorized_or_locked_post(self):
        self.seed()
        old = self.pos()
        before = self.snapshot(("journal_entries", "journal_lines", "treasury_movements"))
        with self.assertRaises(treasury.TreasuryError):
            self.move("vat_payment", 1, "vat-refuse-01", money_account="1110", reference="NOT-YET")
        with self.assertRaises(treasury.TreasuryError):
            treasury.post_vat_movement(self.con, self.cashier, request_key="vat-refuse-02",
                                       kind="vat_settlement", amount=7000, memo="اختبار", expected=old)
        with self.assertRaises(treasury.TreasuryError):
            self.move("vat_settlement", 6999, "vat-refuse-03")
        self.assertEqual(before, self.snapshot(("journal_entries", "journal_lines", "treasury_movements")))
        self.con.execute("INSERT INTO period_locks (number,request_key,payload_hash,kind,through_date,user_id) "
                         "VALUES ('LOCK-TEST','lock-vat-test','test','lock','2026-11-11',?)", (self.admin.id,))
        with self.assertRaises(treasury.TreasuryError):
            self.move("vat_settlement", 7000, "vat-refuse-04")
        later = self.pos(day="2026-11-12")
        self.move("vat_settlement", 7000, "vat-refuse-05", expected=later)
        self.assertEqual(self.balance("1520"), 0)


class VatTreasuryMigrationTest(_Fixture, unittest.TestCase):
    version = 40

    def test_upgrade_preserves_all_legacy_rows_and_reversal_relationships(self):
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, "2026-11-01", "sale", 99999, "اختبار",
                              [("1110", 10000, 0), ("4110", 0, 10000)])
        old = treasury.post_movement(self.con, self.admin, request_key="legacy-vat-01", kind="transfer",
                                     amount=1000, memo="اختبار", money_account="1110", other_account="1210")
        treasury.reverse_movement(self.con, self.admin, request_key="legacy-vat-02", movement_id=old.id, memo="اختبار")
        rows = self.con.execute("SELECT * FROM treasury_movements ORDER BY id").fetchall()
        snapshot = self.snapshot(("journal_entries", "journal_lines", "stock_lots", "cost_layers"))
        calls = []
        self.assertEqual(migrate(self.con, self.migrations[:41], before_apply=lambda: calls.append(1)), [41])
        self.assertEqual(calls, [1])
        self.assertEqual(current_version(self.con), 41)
        self.assertEqual(self.con.execute("SELECT * FROM treasury_movements ORDER BY id").fetchall(),
                         [row + (None,) for row in rows])
        self.assertEqual(snapshot, self.snapshot(("journal_entries", "journal_lines", "stock_lots", "cost_layers")))
        self.assertEqual(self.con.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertTrue(treasury.post_movement(self.con, self.admin, request_key="legacy-vat-01", kind="transfer",
                                               amount=1000, memo="اختبار", money_account="1110",
                                               other_account="1210", movement_date=rows[0][5]).replayed)
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("UPDATE treasury_movements SET memo='x' WHERE id=?", (old.id,))
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("DELETE FROM treasury_movements WHERE id=?", (old.id,))
