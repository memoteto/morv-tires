"""Lot DOT correction: manager only, audited and atomic, and quantity, cost, entries and documents stay untouched."""
import os
import shutil
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from morv.core.sales_rules import Payment
from morv.infra import inventory, lot_dot, purchasing, sale_returns, sales, stock_adjustments, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.lot_dot import LotDotError
from morv.infra.purchasing import PurchaseLine
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn

_WATCHED = ("cost_layers", "journal_entries", "journal_lines", "stock_movements", "purchase_lines",
            "purchase_invoices", "sales", "sale_lines")


class LotDotCorrectionTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "lot-dot.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cash1", "كاشير", "Cash12345", "cashier")
        sup = self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) "
                               "VALUES ('مورد وهمي','مورد وهمي','01000000001') RETURNING id").fetchone()[0]
        self.tire = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('tire','TR-1','TR-1','tr-1',250000,240000,230000) RETURNING id").fetchone()[0]
        self.service = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('service','SV-1','SV-1','sv-1',5000,5000,5000) RETURNING id").fetchone()[0]
        for qty, cost, dot, key in ((5, 100000, "2423", "dc-buy-0001"), (50, 150000, "2525", "dc-buy-0002")):
            purchasing.post_invoice(self.con, self.admin, request_key=key, supplier_id=sup,
                                    supplier_invoice_no=f"S-{key}", invoice_date="2026-11-01",
                                    lines=[PurchaseLine(self.tire, qty, cost, dot)])
        self.wrong, self.other = (r[0] for r in inventory.available_lots(self.con, self.tire))
        self.n = 0

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def snapshot(self):
        tables = {t: self.con.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in _WATCHED
                  if self.con.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone()}
        lots = self.con.execute("SELECT id, ref_no, item_id, qty_received, qty_on_hand, purchase_unit_cost, "
                                "received_date FROM stock_lots ORDER BY id").fetchall()
        return tables, lots

    def lot(self, lot_id=None):
        return self.con.execute("SELECT dot, mfg_key FROM stock_lots WHERE id=?", (lot_id or self.wrong,)).fetchone()

    def fix(self, new="2324", by="admin", reason="أُدخل الرمز مقلوبًا", lot_id=None, expected="2423"):
        by = self.admin if by == "admin" else by
        return lot_dot.correct(self.con, by, lot_id or self.wrong, new, reason, expected_dot=expected)

    def sell(self, lot_id, qty=1):
        self.n += 1
        total = qty * 250000
        return sales.post_sale(self.con, self.admin, request_key=f"dc-sale-{self.n:04d}", customer_id=None,
                               lines=[SaleLineIn(self.tire, qty, 250000, picks={lot_id: qty})],
                               payments=[Payment("cash", total, received=total)], sale_date="2026-11-10")

    def test_a_manager_corrects_the_code_and_the_ordering_key_follows_it(self):
        self.assertEqual(self.lot(), ("2423", 2324))
        self.assertEqual(self.fix("٢٣٢٤"), "2324")
        self.assertEqual(self.lot(), ("2324", 2423))
        self.assertEqual([r[0] for r in inventory.available_lots(self.con, self.tire)], [self.wrong, self.other])
        self.fix("2626", lot_id=self.other, expected="2525")
        self.assertEqual(self.lot(self.other), ("2626", 2626))

    def test_nothing_but_the_code_changes_and_the_audit_row_names_who_what_and_why(self):
        before = self.snapshot()
        self.fix()
        after = self.snapshot()
        self.assertEqual(before, after, "quantities, costs, entries, movements and posted documents are untouched")
        row = self.con.execute("SELECT username, action, entity, entity_id, detail, at FROM audit_log "
                               "WHERE action='lot.dot_correct'").fetchall()
        self.assertEqual(len(row), 1)
        username, _action, entity, entity_id, detail, at = row[0]
        self.assertEqual((username, entity, entity_id), ("admin", "stock_lot", str(self.wrong)))
        self.assertIn("2423", detail)
        self.assertIn("2324", detail)
        self.assertIn("أُدخل الرمز مقلوبًا", detail)
        self.assertTrue(at)

    def test_the_posted_purchase_line_keeps_the_code_it_was_posted_with(self):
        self.fix()
        posted = self.con.execute("SELECT pl.dot FROM purchase_lines pl JOIN stock_lots l ON l.purchase_line_id = pl.id "
                                  "WHERE l.id=?", (self.wrong,)).fetchone()[0]
        self.assertEqual(posted, "2423")

    def test_part_empty_and_full_lots_can_all_be_corrected(self):
        self.sell(self.wrong, 2)
        self.fix()
        self.assertEqual(self.lot()[0], "2324")
        self.sell(self.wrong, 3)
        self.assertEqual(inventory.on_hand(self.con, self.tire), 50)
        self.fix("2222", expected="2324")
        self.assertEqual(self.lot(), ("2222", 2222))

    def test_invalid_future_and_unchanged_codes_are_refused(self):
        for bad in ("5426", "0026", "2799", "abcd", "232", "", "4527"):
            with self.subTest(bad=bad), self.assertRaises(LotDotError):
                self.fix(bad)
        with self.assertRaisesRegex(LotDotError, "مطابق"):
            self.fix("2423")
        with self.assertRaisesRegex(LotDotError, "سبب"):
            self.fix(reason=" a ")
        self.assertEqual(self.lot(), ("2423", 2324))
        self.assertEqual(self.con.execute("SELECT count(*) FROM audit_log WHERE action='lot.dot_correct'").fetchone()[0], 0)
        self.assertEqual(self.con.execute("SELECT count(*) FROM stock_lot_dot_corrections").fetchone()[0], 0)

    def test_a_code_equal_to_another_lots_code_is_allowed_and_lots_are_not_merged(self):
        self.fix("2525")
        self.assertEqual(self.lot(), ("2525", 2525))
        self.assertEqual(self.con.execute("SELECT count(*) FROM stock_lots WHERE item_id=?", (self.tire,)).fetchone()[0], 2)

    def test_only_an_active_manager_can_correct_and_the_engine_checks_it(self):
        for who in (self.cashier, None):
            with self.subTest(who=who), self.assertRaisesRegex(LotDotError, "للمدير فقط"):
                self.fix(by=who)
        self.con.execute("UPDATE user_permissions SET allowed=1 WHERE user_id=?", (self.cashier.id,))
        with self.assertRaisesRegex(LotDotError, "للمدير فقط"):
            self.fix(by=self.cashier)
        self.assertEqual(self.lot(), ("2423", 2324))

    def test_a_lot_without_a_code_or_of_a_non_tyre_cannot_be_corrected(self):
        with self.assertRaises(LotDotError):
            self.fix(lot_id=99999)
        self.con.execute("DROP TRIGGER stock_lots_dot_correction")
        self.con.execute("UPDATE stock_lots SET dot=NULL, mfg_key=NULL WHERE id=?", (self.other,))
        with self.assertRaisesRegex(LotDotError, "للإطارات"):
            self.fix(lot_id=self.other, expected="")

    def test_a_concurrent_change_is_refused_instead_of_overwritten(self):
        self.fix()
        with self.assertRaisesRegex(LotDotError, "تغيّر رمز الدفعة"):
            self.fix("2222", expected="2423")
        self.assertEqual(self.lot()[0], "2324")

    def test_a_failure_after_the_audit_row_rolls_both_back(self):
        before = self.snapshot()
        with patch.object(lot_dot, "dot_rules") as rules:
            rules.DotError = Exception
            rules.parse_dot.side_effect = lambda text: text
            rules.mfg_key.side_effect = RuntimeError("disk gone")
            with self.assertRaises(RuntimeError):
                self.fix()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.lot(), ("2423", 2324))
        self.assertEqual(self.con.execute("SELECT count(*) FROM audit_log WHERE action='lot.dot_correct'").fetchone()[0], 0)

    def record(self, lot_id, old, new, reason="سبب"):
        self.con.execute("INSERT INTO stock_lot_dot_corrections (lot_id, old_dot, new_dot, reason, user_id) "
                         "VALUES (?,?,?,?,?)", (lot_id, old, new, reason, self.admin.id))

    def test_the_database_refuses_an_unrecorded_mismatched_replayed_or_non_tyre_change(self):
        for sql in ("UPDATE stock_lots SET dot='2324', mfg_key=2423 WHERE id=?",
                    "UPDATE stock_lots SET dot='2324' WHERE id=?",
                    "UPDATE stock_lots SET mfg_key=1 WHERE id=?",
                    "UPDATE stock_lots SET dot=NULL, mfg_key=NULL WHERE id=?",
                    "UPDATE stock_lots SET qty_received=99 WHERE id=?",
                    "UPDATE stock_lots SET purchase_unit_cost=1 WHERE id=?"):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.DatabaseError):
                self.con.execute(sql, (self.wrong,))
        self.record(self.other, "2525", "2626")           # newest row names another lot
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("UPDATE stock_lots SET dot='2324', mfg_key=2423 WHERE id=?", (self.wrong,))
        self.record(self.wrong, "2423", "2222")           # same lot, different new code
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("UPDATE stock_lots SET dot='2324', mfg_key=2423 WHERE id=?", (self.wrong,))
        with self.assertRaises(sqlite3.DatabaseError):    # right codes, but the mfg key does not match
            self.record(self.wrong, "2423", "2324")
            self.con.execute("UPDATE stock_lots SET dot='2324', mfg_key=1 WHERE id=?", (self.wrong,))
        self.con.execute("UPDATE stock_lots SET dot='2324', mfg_key=2423 WHERE id=?", (self.wrong,))
        self.assertEqual(self.lot(), ("2324", 2423))

    def test_a_recorded_correction_works_once_and_cannot_be_reused_or_edited(self):
        self.record(self.wrong, "2423", "2324")
        self.con.execute("UPDATE stock_lots SET dot='2324', mfg_key=2423 WHERE id=?", (self.wrong,))
        with self.assertRaises(sqlite3.DatabaseError):    # the same row cannot move it again, in any direction
            self.con.execute("UPDATE stock_lots SET dot='2423', mfg_key=2324 WHERE id=?", (self.wrong,))
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("UPDATE stock_lots SET dot='2222', mfg_key=2222 WHERE id=?", (self.wrong,))
        for sql in ("UPDATE stock_lot_dot_corrections SET reason='تعديل'", "DELETE FROM stock_lot_dot_corrections"):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.DatabaseError):
                self.con.execute(sql)

    def test_only_a_tyre_lot_can_be_corrected_even_when_a_battery_lot_carries_a_code(self):
        battery = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('battery','BT-1','BT-1','bt-1',90000,90000,90000) RETURNING id").fetchone()[0]
        purchasing.post_invoice(self.con, self.admin, request_key="dc-buy-0003", supplier_id=1,
                                supplier_invoice_no="S-3", invoice_date="2026-11-01",
                                lines=[PurchaseLine(battery, 2, 50000, "2423")])
        lot = self.con.execute("SELECT id FROM stock_lots WHERE item_id=?", (battery,)).fetchone()[0]
        self.assertFalse(lot_dot.correctable(self.con, lot))
        self.assertTrue(lot_dot.correctable(self.con, self.wrong))
        with self.assertRaisesRegex(LotDotError, "للإطارات"):
            self.fix(lot_id=lot)
        self.record(lot, "2423", "2324")
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("UPDATE stock_lots SET dot='2324', mfg_key=2423 WHERE id=?", (lot,))

    def test_history_lists_each_correction_and_past_reports_say_the_code_was_corrected_later(self):
        from morv.infra import reports
        self.fix()
        self.fix("2222", expected="2324")
        found = lot_dot.history(self.con, self.wrong)
        self.assertEqual([(c.old_dot, c.new_dot, c.reason) for c in found],
                         [("2423", "2324", "أُدخل الرمز مقلوبًا"), ("2324", "2222", "أُدخل الرمز مقلوبًا")])
        # stock_movements.at is the real posting instant (schema default), not the fixture's invoice_date, so the
        # window must stay wide enough to hold "now" whenever this test runs - matching test_quantity_corrections_direct.py.
        card = reports.item_card(self.con, str(self.tire), "2026-01-01", "2099-12-31")
        text = " ".join(str(x) for _kind, cells in card.rows for x in cells)
        self.assertIn("DOT 2222 (صُحّح لاحقًا من 2423)", text)
        self.assertIn("DOT 2525", text)
        self.assertNotIn("DOT 2525 (", text)
        # dot_ages's non-"current" branch reads business event dates (falls back to stock_lots.received_date),
        # not stock_movements.at, so a historical end date here stays correct regardless of when this test runs.
        aging = reports.dot_ages(self.con, "2026-11-30")
        self.assertIn("2222 (صُحّح لاحقًا من 2423)", " ".join(str(x) for _kind, cells in aging.rows for x in cells))
        valuation = reports.stock_valuation(self.con, "2026-11-30")
        self.assertIn("2222 (صُحّح لاحقًا من 2423)", " ".join(str(x) for _kind, cells in valuation.rows for x in cells))
        # lot_dot.correct() has no business-date parameter of its own - it always posts at the real "now", so
        # only a report "as of today or later" is guaranteed to fall after it, whenever this test runs.
        today = reports.stock_valuation(self.con, date.today().isoformat())
        self.assertNotIn("صُحّح", " ".join(str(x) for _kind, cells in today.rows for x in cells))

    def test_sale_return_stocktake_and_ordering_work_after_the_correction(self):
        sale = self.sell(self.wrong, 2)
        self.fix()
        line_id = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        sale_returns.post_return(self.con, self.admin, request_key="dc-return-0001", sale_id=sale.id,
                                 lines=[ReturnLineIn(line_id, 1)], reason="مرتجع تجريبي", refund_method="cash",
                                 return_date="2026-11-11")
        self.assertEqual(self.con.execute("SELECT qty_on_hand FROM stock_lots WHERE id=?", (self.wrong,)).fetchone()[0], 4)
        stock_adjustments.post_adjustment(
            self.con, self.admin, request_key="dc-adjust-0001", adjust_date="2026-11-12", reason="جرد فعلي",
            lines=[stock_adjustments.AdjustLine(self.tire, "loss", 1, picks={self.wrong: 1})])
        self.assertEqual(inventory.on_hand(self.con, self.tire), 53)
        self.assertEqual(inventory.reconcile(self.con), [])
        self.assertEqual(self.sell(self.wrong, 1).replayed, False)


if __name__ == "__main__":
    unittest.main()
