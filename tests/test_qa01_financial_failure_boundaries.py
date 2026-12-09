"""Verify atomic financial refusal and migration recovery at critical failure boundaries."""
import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path

from morv.core.sales_rules import Payment
from morv.infra import inventory, ledger, sale_returns, sales, settings
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import Migration, MigrationError, current_version, load_migrations, migrate, pending
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn
from tests import test_purchasing


class FinancialFailureTest(test_purchasing.Base):
    def setUp(self):
        super().setUp()
        self.buy(self.tire, 4, 10000)
        self.buy(self.tire2, 2, 12000)

    def snapshot(self):
        return tuple(self.con.iterdump())

    def assert_clean(self):
        self.assertFalse(self.con.in_transaction)
        self.assertEqual(self.con.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(inventory.reconcile(self.con), [])
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertEqual(ledger.incomplete_entries(self.con), [])
        self.assertEqual(ledger.open_entries(self.con), [])

    def sell(self, key, lines, total, **kwargs):
        return sales.post_sale(
            self.con, self.admin, request_key=key, customer_id=None,
            sale_date="2026-11-10", lines=lines,
            payments=[Payment("cash", total, received=total)], **kwargs,
        )

    def test_second_journal_line_failure_rolls_back_sale(self):
        seen = []

        def fail(lines):
            seen.append(lines)
            raise sqlite3.OperationalError("injected journal line failure")

        self.con.create_function("qa_fail_line", 1, fail)
        self.con.execute(
            "CREATE TEMP TRIGGER qa_line_fault BEFORE INSERT ON journal_lines "
            "WHEN NEW.line_no=2 AND (SELECT source_type FROM journal_entries WHERE id=NEW.entry_id)='sale' "
            "BEGIN SELECT qa_fail_line((SELECT count(*) FROM journal_lines WHERE entry_id=NEW.entry_id)); END"
        )
        before = self.snapshot()
        lines = [SaleLineIn(self.tire, 1, 20000)]
        with self.assertRaisesRegex(sales.SaleError, "user-defined function raised exception"):
            self.sell("qa-line-fault", lines, 20000)
        self.assertEqual(seen, [1])
        self.assertEqual(self.snapshot(), before)
        self.assert_clean()
        self.con.execute("DROP TRIGGER temp.qa_line_fault")
        result = self.sell("qa-line-fault", lines, 20000)
        self.assertFalse(result.replayed)
        self.assertTrue(self.sell("qa-line-fault", lines, 20000).replayed)
        self.assertEqual(inventory.on_hand(self.con, self.tire), 3)
        self.assertEqual(ledger.account_balance(self.con, "1110"), 20000)
        self.assert_clean()

    def test_second_stock_cost_journal_failure_rolls_back_first_issue_and_revenue(self):
        seen = []

        def fail(issues, lines):
            seen.append((issues, lines))
            raise sqlite3.OperationalError("injected final journal failure")

        self.con.create_function("qa_fail_post", 2, fail)
        self.con.execute(
            "CREATE TEMP TRIGGER qa_post_fault BEFORE UPDATE OF status ON journal_entries "
            "WHEN NEW.source_type='stock_issue' AND EXISTS(SELECT 1 FROM stock_issues) "
            "BEGIN SELECT qa_fail_post((SELECT count(*) FROM stock_issues),"
            "(SELECT count(*) FROM journal_lines WHERE entry_id=NEW.id)); END"
        )
        before = self.snapshot()
        lines = [SaleLineIn(self.tire, 1, 20000), SaleLineIn(self.tire2, 1, 20000)]
        with self.assertRaisesRegex(ledger.LedgerError, "user-defined function raised exception"):
            self.sell("qa-post-fault", lines, 40000)
        self.assertEqual(seen, [(1, 2)])
        self.assertEqual(self.snapshot(), before)
        self.assert_clean()
        self.con.execute("DROP TRIGGER temp.qa_post_fault")
        result = self.sell("qa-post-fault", lines, 40000)
        self.assertFalse(result.replayed)
        self.assertTrue(self.sell("qa-post-fault", lines, 40000).replayed)
        self.assertEqual(inventory.on_hand(self.con, self.tire), 3)
        self.assertEqual(inventory.on_hand(self.con, self.tire2), 1)
        self.assertEqual(ledger.account_balance(self.con, "1110"), 40000)
        self.assertEqual(ledger.account_balance(self.con, "4110"), -40000)
        self.assertEqual(ledger.account_balance(self.con, "5110"), 22000)
        self.assertEqual(ledger.account_balance(self.con, "1410"), 42000)
        self.assert_clean()

    def test_inclusive_tax_change_refuses_stale_quote_even_with_same_gross(self):
        settings.put(self.con, "tax.enabled", "1")
        settings.put(self.con, "tax.rate", "1400")
        lines = [SaleLineIn(self.tire, 1, 22800)]
        old = sales.compute_sale_totals(self.con, lines, prices_tax_inclusive=True)
        settings.put(self.con, "tax.rate", "2000")
        new = sales.compute_sale_totals(self.con, lines, prices_tax_inclusive=True)
        self.assertEqual((old.total, new.total, old.tax_total, new.tax_total), (22800, 22800, 2800, 3800))
        before = self.snapshot()
        with self.assertRaisesRegex(sales.SaleError, "تغيّر حساب الفاتورة"):
            self.sell("qa-stale-vat", lines, 22800, prices_tax_inclusive=True, expected_totals=old)
        self.assertEqual(self.snapshot(), before)
        self.assert_clean()
        posted = self.sell("qa-stale-vat", lines, 22800, prices_tax_inclusive=True, expected_totals=new)
        self.assertFalse(posted.replayed)
        self.assertEqual(ledger.account_balance(self.con, "2350"), -3800)
        self.assertEqual(ledger.account_balance(self.con, "4110"), -19000)
        self.assertEqual(inventory.on_hand(self.con, self.tire), 3)
        self.assert_clean()

    def test_return_preview_cannot_be_reused_after_another_partial_return(self):
        settings.put(self.con, "tax.enabled", "1")
        settings.put(self.con, "tax.rate", "1400")
        sale = self.sell("qa-return-sale", [SaleLineIn(self.tire, 2, 22800)], 45600,
                         prices_tax_inclusive=True)
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        args = dict(sale_id=sale.id, lines=[ReturnLineIn(line, 1)], reason="اختبار",
                    return_date="2026-11-12")
        sale_returns.post_return(self.con, self.admin, request_key="qa-return-first",
                                 expected_amounts={line: (0, 22800, 2800)}, **args)
        before = self.snapshot()
        with self.assertRaisesRegex(sale_returns.ReturnError, "تغيّرت معاينة المرتجع"):
            sale_returns.post_return(self.con, self.admin, request_key="qa-return-stale",
                                     expected_amounts={line: (0, 22800, 2800)}, **args)
        self.assertEqual(self.snapshot(), before)
        self.assert_clean()
        result = sale_returns.post_return(self.con, self.admin, request_key="qa-return-stale",
                                          expected_amounts={line: (1, 22800, 2800)}, **args)
        self.assertEqual(result.total, 22800)
        self.assertEqual(ledger.account_balance(self.con, "2350"), 0)
        self.assertEqual(ledger.account_balance(self.con, "1110"), 0)
        self.assertEqual(inventory.on_hand(self.con, self.tire), 4)
        self.assertEqual(ledger.account_balance(self.con, "1410"), 64000)
        self.assert_clean()


class MigrationFailureTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="morv_qa01_migration_")
        self.addCleanup(self.temp.cleanup)
        self.con = open_db(Path(self.temp.name) / "qa.db", create=True)
        self.addCleanup(self.con.close)
        self.migrations = load_migrations()

    def test_older_build_refuses_newer_schema_without_changes(self):
        migrate(self.con, self.migrations)
        before = tuple(self.con.iterdump())
        with self.assertRaisesRegex(MigrationError, "غير موجودة في هذا الإصدار"):
            pending(self.con, self.migrations[:-1])
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertFalse(self.con.in_transaction)

    def test_fk_rebuild_failure_rolls_back_and_restores_enforcement(self):
        migrate(self.con, self.migrations[:12])
        self.assertEqual((self.migrations[12].version, self.migrations[12].name),
                         (13, "installment_returns"))
        self.con.execute("CREATE TABLE qa_parent(id INTEGER PRIMARY KEY)")
        self.con.execute("CREATE TABLE qa_child(id INTEGER REFERENCES qa_parent(id))")
        self.con.execute("INSERT INTO qa_parent VALUES (1)")
        self.con.execute("INSERT INTO qa_child VALUES (1)")
        before = tuple(self.con.iterdump())
        sql = "DELETE FROM qa_parent;"
        injected = Migration(13, "installment_returns", sql, hashlib.sha256(sql.encode()).hexdigest())
        with self.assertRaisesRegex(MigrationError, "qa_child"):
            migrate(self.con, self.migrations[:12] + [injected])
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertEqual(current_version(self.con), 12)
        self.assertEqual(self.con.execute("PRAGMA foreign_keys").fetchone(), (1,))
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertFalse(self.con.in_transaction)
        self.assertEqual(migrate(self.con, self.migrations[:13]), [13])
        self.assertEqual(current_version(self.con), 13)
        self.assertEqual(self.con.execute("PRAGMA foreign_keys").fetchone(), (1,))
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])
