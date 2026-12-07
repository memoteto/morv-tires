"""Supplier-return chronology: reusing stock restored on a later accounting day."""
from datetime import date
from unittest import mock

from morv.infra import inventory, ledger, purchase_returns, stock_asof
from morv.infra.purchase_returns import PurchaseReturnError, ReturnLine
from tests import test_purchasing


class PurchaseReturnChronologyTest(test_purchasing.Base):
    def setUp(self):
        super().setUp()
        self.buy(self.tire, 4, 100000)
        self.line = self.con.execute(
            "SELECT id FROM purchase_lines WHERE item_id=?", (self.tire,)
        ).fetchone()[0]
        first = self.send(3, "2026-11-10", "chron-return-first")
        with mock.patch.object(purchase_returns, "date", wraps=date) as clock:
            clock.today.return_value = date(2026, 11, 29)
            rev = purchase_returns.reverse_return(
                self.con, self.admin, request_key="chron-reverse-first", return_id=first.id,
                reason="تصحيح مرتجع")
        self.assertEqual(self.con.execute(
            "SELECT j.entry_date FROM purchase_returns r JOIN journal_entries j ON j.id=r.journal_entry_id "
            "WHERE r.id=?", (rev.id,)
        ).fetchone(), ("2026-11-29",))
        self.assertEqual(inventory.on_hand(self.con, self.tire), 4)
        self.assertEqual(stock_asof.negative_history(self.con), [])
        self.assertEqual(stock_asof.per_item(self.con, "2026-11-10")[self.tire], (1, 100000))

    def send(self, qty, day, key):
        return purchase_returns.post_return(
            self.con, self.admin, request_key=key, supplier_id=self.sup,
            lines=[ReturnLine(self.line, qty)], reason="مرتجع تجريبي", return_date=day)

    def test_repeat_before_reversal_day_refused_and_full_rollback(self):
        before = tuple(self.con.iterdump())
        with self.assertRaisesRegex(PurchaseReturnError, "2026-11-10"):
            self.send(4, "2026-11-10", "chron-return-second")
        self.assertFalse(self.con.in_transaction)
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_repeat_on_reversal_day_keeps_stock_and_accounts_balanced(self):
        result = self.send(4, "2026-11-29", "chron-return-valid")
        self.assertEqual(result.total, 400000)
        self.assertEqual(inventory.on_hand(self.con, self.tire), 0)
        self.assertEqual(ledger.account_balance(self.con, "1410"), 0)
        self.assertEqual(ledger.account_balance(self.con, "2110"), 0)
        self.assertEqual(inventory.reconcile(self.con), [])
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertTrue(self.send(4, "2026-11-29", "chron-return-valid").replayed)
