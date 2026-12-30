"""All three changes together: a real encrypted backup after a sale-quantity correction and an expense move."""
import sqlite3
from unittest import mock

from morv.core import security
from morv.core.sales_rules import Payment
from morv.infra import (backup, expense_reclassification as erc, income_statement, inventory, ledger,
                        sale_quantity_corrections as sqc, sale_view, sales, stock_adjustments, treasury, vault)
from morv.infra.db.connection import transaction
from morv.infra.sales import SaleLineIn
from morv.infra.stock_adjustments import AdjustLine
from tests.nrv_helpers import NrvBase

PW = "Backup-pass-2026"
UNIT = 1469298          # book cost of one tire
PRICE = 3500000         # the invoice total for its single recorded unit


class IntegrationTest(NrvBase):
    def setUp(self):
        super().setUp()
        backup.setup_encryption(self.con, PW, security.new_recovery_key())
        self.big = self.item("TR-12225-008")
        self.buy(self.big, 2, UNIT, "2024", "buy-big-0001")
        other = self.item("TR-OTHER-REF")
        self.buy(other, 1, 4192983, "2024", "buy-ref-0001")
        sales.post_sale(self.con, self.admin, request_key="sale-other-0001", customer_id=None,
                        lines=[SaleLineIn(other, 1, 4460526)], payments=[Payment("cash", 4460526, received=4460526)],
                        sale_date="2026-11-09")
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, "2026-11-09", "test", 990, "مصروفات وهمية",
                              [("5210", 6786300, 0), ("3200", 0, 6786300)])
        self.sale = sales.post_sale(self.con, self.admin, request_key="sale-big-00001", customer_id=None,
                                    lines=[SaleLineIn(self.big, 1, PRICE)],
                                    payments=[Payment("cash", PRICE, received=PRICE)], sale_date="2026-11-10")
        self.line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (self.sale.id,)).fetchone()[0]
        self.adj = stock_adjustments.post_adjustment(
            self.con, self.admin, request_key="adj-big-000001", adjust_date="2026-11-11", reason="جرد",
            lines=[AdjustLine(self.big, "loss", 1)])
        self.movement = treasury.post_movement(self.con, self.admin, request_key="mv-carp-000001", kind="expense",
                                               amount=25000, memo="نجارة", money_account="1110", other_account="5210",
                                               movement_date="2026-11-15").id

    def statement(self):
        return income_statement.build(self.con, "2026-01-01", "2099-12-31")

    def post_both(self):
        adj_line = self.con.execute("SELECT id FROM stock_adjustment_lines WHERE adjustment_id=?",
                                    (self.adj.id,)).fetchone()[0]
        with mock.patch.object(sqc, "_today", return_value="2026-11-20"):
            p = sqc.preview(self.con, self.line, adj_line)
            corrected = sqc.post_correction(
                self.con, self.admin, request_key="sqc-int-000001", sale_line_id=self.line, adjustment_line_id=adj_line,
                reason="الكمية الفعلية إطاران", confirmed_same_sale=True, expected_amount=p.amount, expected_qty=p.qty,
                expected_effective_before=p.recorded_qty + p.corrected_before, posting_date=p.posting_date,
                period_effect_confirmed=p.period_differs)
        with mock.patch.object(erc, "_today", return_value="2026-11-20"):
            q = erc.preview(self.con, self.movement, "5250")
            moved = erc.post_reclassification(
                self.con, self.admin, request_key="erc-int-000001", movement_id=self.movement, to_account="5250",
                reason="نجارة وليست إيجارًا", expected_from=q.from_account, expected_amount=q.amount, confirmed=True,
                posting_date=q.posting_date, period_effect_confirmed=q.period_differs)
        return corrected, moved

    def test_si_000002_numbers_are_the_statements_and_nothing_else_moves(self):
        self.assertEqual(self.sale.number, "SI-000002")
        before = self.statement()
        stock = {t: tuple(self.con.execute(f"SELECT * FROM {t} ORDER BY id"))
                 for t in ("sales", "sale_lines", "sale_payments", "stock_issues", "stock_movements", "stock_lots",
                           "cost_layers")}
        corrected, _ = self.post_both()
        after = self.statement()
        self.assertEqual(corrected.amount, UNIT)
        self.assertEqual((after.cost_total, after.gross_profit), (before.cost_total + UNIT, before.gross_profit - UNIT))
        self.assertEqual(after.net_result, before.net_result)                  # both moves are reclassifications
        self.assertEqual(after.expense_total, before.expense_total - UNIT)     # the shortage left 5270; the move nets zero
        line = sale_view.get_sale(self.con, self.sale.id).lines[0]
        self.assertEqual((line.qty, line.effective_qty), (1, 2))
        self.assertEqual(self.con.execute("SELECT total FROM sales WHERE id=?", (self.sale.id,)).fetchone()[0], PRICE)
        self.assertEqual({t: tuple(self.con.execute(f"SELECT * FROM {t} ORDER BY id")) for t in stock}, stock)
        self.assertEqual(self.con.execute("SELECT count(*) FROM installment_contracts").fetchone()[0], 0)
        self.assertEqual(inventory.reconcile(self.con), [])

    def _same_in(self, restored_path):
        copy = sqlite3.connect(restored_path)
        try:
            tables = [r[0] for r in self.con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                "AND name NOT IN ('backup_runs', 'settings') ORDER BY name")]
            for table in tables:
                self.assertEqual(copy.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall(),
                                 self.con.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall(), table)
            for table in ("sale_quantity_corrections", "expense_reclassifications"):
                self.assertEqual(copy.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 1, table)
            self.assertEqual(copy.execute("SELECT coalesce(sum(debit) - sum(credit), 0) FROM journal_lines").fetchone()[0], 0)
            self.assertEqual(copy.execute("SELECT account_code, sum(debit - credit) FROM journal_lines GROUP BY 1 ORDER BY 1").fetchall(),
                             self.con.execute("SELECT account_code, sum(debit - credit) FROM journal_lines GROUP BY 1 ORDER BY 1").fetchall())
        finally:
            copy.close()

    def test_a_real_encrypted_backup_restores_every_operation_balance_stock_and_log(self):
        self.post_both()
        made = backup.create_backup(self.con, "manual")
        self.assertEqual(made.path.suffix, vault.EXT)                         # a sealed .mtb, not a plain SQLite copy
        self.assertNotEqual(made.path.read_bytes()[:15], b"SQLite format 3")
        self.assertTrue(vault.opens_with(made.path, backup.device_dek(self.con)))
        restored = self.dir / "restored.db"
        vault.open_vault(made.path, restored, secret=PW)
        self._same_in(restored)
        self.assertTrue(backup.restore_test(self.con, made.path).ok)

    def test_a_work_time_copy_taken_after_both_posts_restores_the_same_way(self):
        self.post_both()
        auto = backup.create_auto_backup(self.con)
        self.assertEqual(auto.path.suffix, vault.EXT)
        restored = self.dir / "restored_auto.db"
        vault.open_vault(auto.path, restored, secret=PW)
        self._same_in(restored)
        self.assertEqual(backup.newest_restorable(self.con).path, auto.path)
        self.assertEqual(backup.auto_last(self.con)["file"], auto.path.name)

    def test_the_migrations_stay_contiguous_with_0087_before_0088_and_the_database_matches_the_files(self):
        from morv.infra.db.migrator import load_migrations
        found = [m.version for m in load_migrations()]
        self.assertEqual(found, list(range(1, found[-1] + 1)))                # no gap, no duplicate, in order
        self.assertLess(found.index(87), found.index(88))
        applied = [r[0] for r in self.con.execute("SELECT version FROM schema_migrations ORDER BY version")]
        self.assertEqual(applied, found)

    def test_restore_file_of_a_work_time_copy_brings_back_both_corrections_with_their_guards_and_drops_later_work(self):
        from morv.infra.db.connection import open_db
        self.post_both()
        auto = backup.create_auto_backup(self.con)
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, "2026-11-21", "test", 991, "عملية بعد النسخة",
                              [("1110", 100, 0), ("4110", 0, 100)])
        db = self.dir / "t.db"
        self.con.close()
        safety = backup.restore_file(db, auto.path, secret=PW, by=self.admin)
        self.assertIsNotNone(safety)                                      # the state before the restore is kept apart
        self.con = open_db(db)
        self.assertEqual(self.con.execute("SELECT count(*) FROM journal_entries WHERE memo = 'عملية بعد النسخة'")
                         .fetchone()[0], 0)
        for table in ("sale_quantity_corrections", "expense_reclassifications"):
            self.assertEqual(self.con.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 1, table)
        for name in ("active_sale_quantity_corrections", "sale_line_quantities", "active_expense_reclassifications"):
            self.assertTrue(self.con.execute("SELECT 1 FROM sqlite_master WHERE name=?", (name,)).fetchone(), name)
        with self.assertRaisesRegex(sqlite3.DatabaseError, "لا تُعدَّل|الحذف ممنوع"):
            self.con.execute("UPDATE expense_reclassifications SET amount = 1")      # the guards came back too
        with self.assertRaisesRegex(sqlite3.DatabaseError, "لا تُعدَّل|الحذف ممنوع"):
            self.con.execute("DELETE FROM sale_quantity_corrections")
        self.assertEqual(sale_view.get_sale(self.con, self.sale.id).lines[0].effective_qty, 2)
        self.assertEqual(inventory.reconcile(self.con), [])
