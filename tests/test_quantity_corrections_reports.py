"""Sale corrections add/subtract units and cost in reports by direction; purchase corrections never enter them."""
import unittest

from morv.infra import inventory_report, profit_report, purchasing, quantity_corrections as sqc, stock_asof
from morv.infra.purchasing import PurchaseLine
from tests.nrv_helpers import NrvBase


class ReportsReflectDirectionTest(NrvBase):
    def setUp(self):
        super().setUp()
        self.sale_day = "2026-12-01"
        self.sale, self.line = self.sell(2, "rep-sale-01", day=self.sale_day)

    def correct(self, direction, qty, day):
        current = sqc.effective_sale_qty(self.con, self.line)
        target = current + qty if direction == "increase" else current - qty
        p = sqc.preview_direct(self.con, self.line, target, posting_date=day)
        return sqc.post_direct_correction(
            self.con, self.admin, request_key=f"rep-{direction}-{day}", sale_line_id=self.line, target_qty=target,
            reason="تصحيح اختبار", expected_amount=p.amount, expected_direction=p.direction,
            expected_effective_before=p.effective_before, expected_entry_lines=p.entry_lines, posting_date=day)

    def test_increase_adds_decrease_subtracts_in_profit_report(self):
        base = profit_report.collect(self.con, self.sale_day, self.sale_day, "item").get(("TR-1", "TR-1"))
        self.assertEqual(base.qty, 2)
        self.correct("increase", 1, self.sale_day)
        grown = profit_report.collect(self.con, self.sale_day, self.sale_day, "item")[("TR-1", "TR-1")]
        self.assertEqual(grown.qty, 3)
        self.assertGreater(grown.cost, base.cost)
        by_invoice = profit_report.collect(self.con, self.sale_day, self.sale_day, "invoice")[self.sale.id]
        self.assertEqual(by_invoice.cost, grown.cost)
        self.correct("decrease", 2, self.sale_day)
        shrunk = profit_report.collect(self.con, self.sale_day, self.sale_day, "item")[("TR-1", "TR-1")]
        self.assertEqual(shrunk.qty, 1)
        self.assertLess(shrunk.cost, grown.cost)

    def test_increase_adds_decrease_subtracts_in_net_sold_and_flow(self):
        self.correct("increase", 1, self.sale_day)
        self.assertEqual(inventory_report.net_sold(self.con, self.sale_day, self.sale_day)[self.tire], 3)
        fl = stock_asof.flow(self.con, self.sale_day, self.sale_day)
        self.assertEqual(fl.sold[self.tire], 3)
        self.correct("decrease", 2, self.sale_day)
        self.assertEqual(inventory_report.net_sold(self.con, self.sale_day, self.sale_day)[self.tire], 1)

    def test_reversal_undoes_whichever_direction_it_reverses(self):
        posted = self.correct("increase", 1, self.sale_day)
        self.assertEqual(inventory_report.net_sold(self.con, self.sale_day, self.sale_day)[self.tire], 3)
        p = sqc.direct_reversal_preview(self.con, posted.id, posting_date=self.sale_day)
        sqc.reverse_direct_correction(self.con, self.admin, request_key="rep-rev-01", correction_id=posted.id,
                                      reason="عكس اختبار", expected_effective_after=p.effective_after,
                                      posting_date=self.sale_day)
        self.assertEqual(inventory_report.net_sold(self.con, self.sale_day, self.sale_day)[self.tire], 2)

    def test_purchase_correction_never_counted_as_sale_demand(self):
        inv = purchasing.post_invoice(self.con, self.admin, request_key="rep-buy-01", supplier_id=self.sup,
                                      supplier_invoice_no="S-REP", invoice_date=self.sale_day,
                                      lines=[PurchaseLine(self.tire, 10, 1000000, "2024")])
        pl = self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (inv.id,)).fetchone()[0]
        p = sqc.preview_purchase(self.con, pl, 8, posting_date=self.sale_day)
        sqc.post_purchase_correction(self.con, self.admin, request_key="rep-pqc-01", purchase_line_id=pl,
                                     new_qty=8, reason="تصحيح اختبار", expected_cost_total=p.cost_total,
                                     expected_recorded_qty=p.recorded_qty, posting_date=self.sale_day)
        self.assertEqual(inventory_report.net_sold(self.con, self.sale_day, self.sale_day)[self.tire], 2)
        self.assertEqual(stock_asof.flow(self.con, self.sale_day, self.sale_day).sold[self.tire], 2)


if __name__ == "__main__":
    unittest.main()


class ProfitReportWritedownCorrectionTest(NrvBase):
    """A decrease correction on a written-down layer must report its real, writedown-net COGS effect."""

    def test_reported_cost_ties_to_the_cogs_account_journal_balance(self):
        from morv.infra import inventory_writedowns

        day = "2026-11-15"
        # self.layers[0]: 4 units @120000 (DOT 2024, oldest, consumed first by FIFO).
        doc = inventory_writedowns.prepare(
            self.con, self.admin, request_key="wd-key-01", valuation_date=day, reason="تقييم اختبار",
            basis="عرض سعر اختبار", lines=[inventory_writedowns.LineIn(self.layers[0], 95000, 5000)])
        inventory_writedowns.approve(self.con, self.admin, writedown_id=doc.id)
        sale, line = self.sell(2, "rep-wd-sale-01", day=day)           # consumes 2 of the written-down units
        released_on_sale = self.con.execute(
            "SELECT sum(writedown_released) FROM cost_allocations WHERE issue_id = "
            "(SELECT id FROM stock_issues WHERE source_type='sale' AND source_id=?)", (sale.id,)).fetchone()[0]
        self.assertGreater(released_on_sale, 0)                        # the scenario actually exercises a writedown
        target = sqc.effective_sale_qty(self.con, line) - 1
        p = sqc.preview_direct(self.con, line, target, posting_date=day)
        sqc.post_direct_correction(self.con, self.admin, request_key="rep-wd-dec-01", sale_line_id=line,
                                   target_qty=target, reason="تصحيح اختبار", expected_amount=p.amount,
                                   expected_direction=p.direction,
                                   expected_effective_before=p.effective_before, expected_entry_lines=p.entry_lines, posting_date=day)
        cogs_account = self.con.execute("SELECT cogs_account FROM quantity_corrections ORDER BY id DESC LIMIT 1") \
            .fetchone()[0]
        ledger_balance = self.con.execute(
            "SELECT sum(jl.debit - jl.credit) FROM journal_lines jl JOIN journal_entries je ON je.id = jl.entry_id "
            "WHERE jl.account_code=? AND je.entry_date BETWEEN ? AND ?", (cogs_account, day, day)).fetchone()[0]
        reported = profit_report.collect(self.con, day, day, "item")[("TR-1", "TR-1")].cost
        self.assertEqual(reported, ledger_balance)
