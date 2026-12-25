"""Final reversals batch: supplier-return gap end to end, opening reversal of stopped parties, new reversals."""
from morv.infra import (customer_receipts, inventory, opening_balances, purchase_returns, purchase_view, reports,
                        supplier_statement, treasury)
from morv.infra.opening_balances import OpeningLine
from morv.infra.purchase_returns import ReturnLine
from tests.test_opening_balances import OpeningBase
from tests.test_purchasing import Base


class SupplierReturnGapEndToEndTest(Base):
    def line_id(self):
        return self.con.execute("SELECT max(id) FROM purchase_lines").fetchone()[0]

    def test_a_two_invoice_return_gap_is_one_unallocated_figure_the_ledger_views_agree_on(self):
        a = self.buy(self.tire, 3, 100000)
        la = self.line_id()
        b = self.buy(self.tire, 4, 100000)
        lb = self.line_id()
        r = purchase_returns.post_return(
            self.con, self.admin, request_key="fin-ret-0001", supplier_id=self.sup,
            lines=[ReturnLine(la, 1), ReturnLine(lb, 2)], reason="عيب", return_date="2026-11-10",
            settlement_amount=270000, settlement_reason="خصم متفق عليه")
        owed = treasury.supplier_owed(self.con, self.sup)
        self.assertEqual(owed, a.total + b.total - 270000)
        va, vb = (purchase_view.get_invoice(self.con, i.id) for i in (a, b))
        # book values with the document's gap named once, never split between the two invoices
        self.assertEqual((va.returned, vb.returned, va.unallocated_difference, vb.unallocated_difference),
                         (100000, 200000, -30000, -30000))
        self.assertEqual((va.total - va.returned) + (vb.total - vb.returned) - va.unallocated_difference, owed)
        self.assertEqual(supplier_statement.statement(self.con, self.sup, "2026-11-01", "2026-11-30").closing, owed)
        rows = reports.purchase_returns(self.con, "2026-11-01", "2026-11-30").rows
        self.assertEqual([c for k, c in rows if k == "total"][-1][4:7], (270000, 300000, -30000))
        purchase_returns.reverse_return(self.con, self.admin, request_key="fin-rev-0001", return_id=r.id, reason="رفض")
        va, vb = (purchase_view.get_invoice(self.con, i.id) for i in (a, b))
        self.assertEqual((va.returned, vb.returned, va.unallocated_difference, vb.unallocated_difference),
                         (0, 0, 0, 0))
        self.assertEqual(treasury.supplier_owed(self.con, self.sup), a.total + b.total)


class OpeningReversalOfStoppedPartiesTest(OpeningBase):
    def test_reversal_is_not_blocked_by_parties_or_items_stopped_after_posting(self):
        tire = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('tire','TR-1','TR-1','tr-1',50000,50000,50000) RETURNING id").fetchone()[0]
        lines = [ln for ln in self.lines() if not (ln.kind == "partner_capital" and ln.partner_id == self.p1.id)]
        lines += [OpeningLine("partner_capital", 250000 + 300000, partner_id=self.p1.id),
                  OpeningLine("inventory", item_id=tire, qty=10, unit_cost=30000, dot="2024")]
        doc = self.post(lines)
        self.con.execute("UPDATE customers SET active=0")
        self.con.execute("UPDATE suppliers SET active=0")
        self.con.execute("UPDATE partners SET active=0")
        self.con.execute("UPDATE items SET active=0")
        opening_balances.reverse_opening(self.con, self.admin, request_key="fin-orev-0001", opening_id=doc.id,
                                         reason="تصحيح قبل التشغيل")
        for code in ("1110", "1310", "1410", "2110", "3500", self.p1.capital_account, self.p2.account):
            self.assertEqual(self.bal(code), 0, code)
        self.assertEqual((customer_receipts.customer_balance(self.con, self.cust),
                          treasury.supplier_owed(self.con, self.sup), inventory.on_hand(self.con, tire)), (0, 0, 0))
        self.assertIsNone(opening_balances.current(self.con))
