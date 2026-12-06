"""Diagnostic observations of dated stock and bank close behavior; never merge this module."""
import json
import os
import unittest

from morv.core.sales_rules import Payment
from morv.infra import (bank_reconciliation as br, inventory, ledger, period_lock,
                        purchase_returns, sale_returns, sales, stock_adjustments, stock_asof)
from tests import test_bank_reconciliation, test_sales

EARLY = "2026-10-31"
LATE = "2026-11-10"
CLOSE = "2026-10-20"


def _emit(case, **values):
    print("GO01_EVIDENCE " + json.dumps({"case": case, **values}, ensure_ascii=True, sort_keys=True), flush=True)


def _balance(con, account, day):
    return con.execute(
        "SELECT coalesce(sum(l.debit-l.credit),0) FROM journal_lines l "
        "JOIN journal_entries e ON e.id=l.entry_id WHERE e.status='posted' "
        "AND l.account_code=? AND e.entry_date<=?", (account, day)).fetchone()[0]


class ChronologyDiagnostic(unittest.TestCase):
    def _fixture(self, cls):
        previous = os.environ.get("MORV_DATA_DIR")

        def restore():
            if previous is None:
                os.environ.pop("MORV_DATA_DIR", None)
            else:
                os.environ["MORV_DATA_DIR"] = previous

        self.addCleanup(restore)
        fixture = cls()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        return fixture

    def _sale(self, t, day, qty=1, picks=None, key="go01-sale-01"):
        return sales.post_sale(
            t.con, t.admin, request_key=key, customer_id=None, sale_date=day,
            lines=[sales.SaleLineIn(t.tire, qty, 150000, picks=picks,
                                    pick_reason="Diagnostic selection" if picks else None)],
            payments=[Payment("card", qty * 150000, reference="GO01")])

    def _integrity(self, con):
        self.assertEqual(ledger.unbalanced_entries(con), [])
        self.assertEqual(ledger.incomplete_entries(con), [])
        self.assertEqual(ledger.open_entries(con), [])
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])

    def _stock_observation(self, t, name, day, expected_book):
        con = t.con
        book = _balance(con, "1410", day)
        report = stock_asof.per_item(con, day)
        current = inventory.reconcile(con)
        held = stock_asof.held_lots(con, day)
        _emit(name, day=day, book_piasters=book, report=report, held_lots=held,
              current_reconcile=current, current_qty=inventory.on_hand(con, t.tire))
        self.assertEqual(book, expected_book)
        self.assertEqual(current, [])
        self._integrity(con)
        return report, held

    def test_sale_before_receipt_and_hidden_historical_balance(self):
        t = self._fixture(test_sales.SalesTest)
        self.assertEqual(t.con.execute("SELECT DISTINCT received_date FROM stock_lots").fetchall(),
                         [("2026-11-01",)])
        self.assertEqual(_balance(t.con, "1410", EARLY), 0)
        sale = self._sale(t, EARLY)
        report, held = self._stock_observation(t, "sale_before_receipt", EARLY, -100000)
        self.assertEqual(report, {})
        self.assertEqual(held, {})
        self.assertEqual(inventory.on_hand(t.con, t.tire), 3)
        self.assertEqual(t.con.execute(
            "SELECT cost_total FROM stock_issues WHERE source_type='sale' AND source_id=?",
            (sale.id,)).fetchone()[0], 100000)
        blockers = period_lock.blockers(t.con, EARLY)
        warnings = period_lock.warnings(t.con, EARLY)
        locked = period_lock.lock_period(t.con, t.admin, request_key="go01-stock-lock", through_date=EARLY)
        _emit("lock_with_historical_negative_stock", blockers=blockers, warnings=warnings,
              locked=ledger.locked_through(t.con), lock_id=locked.id)
        self.assertEqual(ledger.locked_through(t.con), EARLY)
        self.assertEqual(blockers, [])
        self._integrity(t.con)

    def test_explicit_dot_before_receipt(self):
        t = self._fixture(test_sales.SalesTest)
        lot = t.con.execute("SELECT id FROM stock_lots WHERE dot='2124'").fetchone()[0]
        self._sale(t, EARLY, picks={lot: 1})
        self._stock_observation(t, "explicit_dot_before_receipt", EARLY, -100000)
        row = t.con.execute("SELECT lot_id, qty FROM stock_movements WHERE kind='issue'").fetchone()
        _emit("physical_dot_selection", lot=row[0], qty=row[1], cost_piasters=100000)
        self.assertEqual(row, (lot, -1))

    def test_valid_sale_after_receipt_control(self):
        t = self._fixture(test_sales.SalesTest)
        self._sale(t, LATE)
        report, _ = self._stock_observation(t, "valid_sale_control", LATE, 340000)
        self.assertEqual(report[t.tire], (3, 340000))

    def test_inserting_earlier_sale_after_later_sale(self):
        t = self._fixture(test_sales.SalesTest)
        self._sale(t, LATE, qty=2, key="go01-later-sale")
        self._sale(t, "2026-11-05", key="go01-earlier-sale")
        rows = t.con.execute(
            "SELECT e.entry_date,s.cost_total FROM stock_issues s "
            "JOIN journal_entries e ON e.id=s.journal_entry_id ORDER BY e.entry_date").fetchall()
        chronological_fifo = [("2026-11-05", 100000), (LATE, 220000)]
        _emit("out_of_order_sales", recorded=rows, chronological_fifo=chronological_fifo,
              current_reconcile=inventory.reconcile(t.con))
        self.assertEqual(rows, [("2026-11-05", 120000), (LATE, 200000)])
        self.assertEqual(inventory.reconcile(t.con), [])
        self._integrity(t.con)

    def test_count_loss_before_receipt(self):
        t = self._fixture(test_sales.SalesTest)
        result = stock_adjustments.post_adjustment(
            t.con, t.admin, request_key="go01-stock-loss", adjust_date=EARLY,
            reason="Diagnostic count loss", lines=[stock_adjustments.AdjustLine(t.tire, "loss", 1)])
        self._stock_observation(t, "count_loss_before_receipt", EARLY, -100000)
        self.assertEqual(result.loss_total, 100000)

    def test_return_date_guards_control(self):
        t = self._fixture(test_sales.SalesTest)
        line = t.con.execute("SELECT min(id) FROM purchase_lines").fetchone()[0]
        before = tuple(t.con.iterdump())
        with self.assertRaisesRegex(purchase_returns.PurchaseReturnError, "تاريخ المرتجع قبل"):
            purchase_returns.post_return(
                t.con, t.admin, request_key="go01-purchase-return", supplier_id=t.sup,
                lines=[purchase_returns.ReturnLine(line, 1)], reason="Diagnostic return", return_date=EARLY)
        self.assertEqual(tuple(t.con.iterdump()), before)
        sale = self._sale(t, LATE)
        line = t.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        before = tuple(t.con.iterdump())
        with self.assertRaisesRegex(sale_returns.ReturnError, "تاريخ المرتجع قبل"):
            sale_returns.post_return(
                t.con, t.admin, request_key="go01-sale-return", sale_id=sale.id,
                lines=[sale_returns.ReturnLineIn(line, 1)], reason="Diagnostic return", return_date=EARLY)
        self.assertEqual(tuple(t.con.iterdump()), before)
        _emit("return_date_guards", purchase_refused=True, sale_refused=True, unchanged=True)
        self._integrity(t.con)

    def _bank(self):
        return self._fixture(test_bank_reconciliation.BankReconciliationTest)

    def _observe_lock(self, t, name, warning_count):
        before = t.con.execute("SELECT count(*) FROM period_locks").fetchone()[0]
        gaps = br.gaps(t.con, CLOSE)
        blockers = period_lock.blockers(t.con, CLOSE)
        balances = {code: _balance(t.con, code, CLOSE) for code in br.ACCOUNTS}
        locked = period_lock.lock_period(t.con, t.admin, request_key=t.key(), through_date=CLOSE)
        after = t.con.execute("SELECT count(*) FROM period_locks").fetchone()[0]
        _emit(name, through=CLOSE, balances_piasters=balances, gaps=gaps, blockers=blockers,
              accepted=True, lock_rows_delta=after-before, lock_id=locked.id)
        self.assertEqual(len(gaps), warning_count)
        self.assertEqual(blockers, [])
        self.assertEqual(after-before, 1)
        self.assertEqual(ledger.locked_through(t.con), CLOSE)
        self._integrity(t.con)

    def test_missing_reconciliations(self):
        self._observe_lock(self._bank(), "missing_reconciliations", 2)

    def test_reconciliation_after_close(self):
        t = self._bank()
        t.rec(700000, day="2026-10-31")
        t.rec(90000, day="2026-10-10", account="1230")
        _emit("future_reconciliation_source", statement_date=br.latest(t.con, "1210")[2], through=CLOSE)
        self._observe_lock(t, "future_reconciliation", 0)

    def test_unsettled_difference(self):
        t = self._bank()
        t.rec(695000, day=CLOSE, memo="Diagnostic unmatched fee")
        t.rec(90000, day="2026-10-10", account="1230")
        self.assertEqual(br.latest(t.con, "1210")[5], -5000)
        self._observe_lock(t, "unsettled_difference", 1)

    def test_stale_reconciliation(self):
        t = self._bank()
        t.rec(500000, day="2026-10-05")
        t.rec(90000, day="2026-10-10", account="1230")
        self._observe_lock(t, "stale_reconciliation", 1)

    def test_changed_frozen_balance(self):
        t = self._bank()
        t.rec(700000, day=CLOSE)
        t.rec(90000, day="2026-10-10", account="1230")
        t.post("2026-10-15", "1210", 1000)
        self.assertTrue(br.drifted(t.con, "1210"))
        self._observe_lock(t, "drifted_reconciliation", 1)

    def test_matched_close_control(self):
        t = self._bank()
        t.rec(700000, day=CLOSE)
        t.rec(90000, day="2026-10-10", account="1230")
        self._observe_lock(t, "valid_reconciliation_control", 0)
