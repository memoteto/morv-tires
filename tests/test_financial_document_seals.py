"""Independent append, completeness, migration and rollback regressions for financial documents."""
import sqlite3
import tempfile
import threading
import unittest
from queue import Queue
from pathlib import Path
from unittest.mock import patch

from morv.core.sales_rules import Payment
from morv.infra import document_seals, inventory, ledger, purchase_returns, purchasing, sale_returns, sales, users
from morv.infra.db.connection import open_db, transaction
from morv.infra.db.migrator import MigrationError, current_version, load_migrations, migrate

PARENTS = ("sales", "purchase_invoices", "sale_returns", "purchase_returns")
CHILDREN = ("sale_lines", "sale_payments", "purchase_lines", "sale_return_lines", "purchase_return_lines")


class FinancialDocumentSealsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "seals.db"
        self.con = open_db(self.path, create=True)
        self.addCleanup(self.con.close)
        self.migs = load_migrations()
        migrate(self.con, self.migs[:65])
        self.admin = users.create_user(self.con, None, "admin", "Audit", "Admin12345", "manager")
        self.sup = self.con.execute("INSERT INTO suppliers(name,name_norm,mobile) "
                                    "VALUES ('supplier','supplier','01000000001') RETURNING id").fetchone()[0]
        self.item = self.con.execute("INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
                                     "VALUES ('tire','FQA-389','tire','tire',20000,20000,20000) RETURNING id").fetchone()[0]

    def buy(self):
        return purchasing.post_invoice(
            self.con, self.admin, request_key="seal-purchase-01", supplier_id=self.sup,
            supplier_invoice_no="S-1", invoice_date="2026-11-01",
            lines=[purchasing.PurchaseLine(self.item, 5, 10000, "2324")])

    def sell(self, key="seal-sale-01"):
        return sales.post_sale(
            self.con, self.admin, request_key=key, customer_id=None, sale_date="2026-11-10",
            lines=[sales.SaleLineIn(self.item, 2, 20000)], payments=[Payment("cash", 40000, received=40000)])

    def seed(self):
        buy = self.buy()
        sale = self.sell()
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        sale_returns.post_return(self.con, self.admin, request_key="seal-sale-ret-01", sale_id=sale.id,
                                 lines=[sale_returns.ReturnLineIn(line, 1, "sound")],
                                 reason="audit return", refund_method="cash", return_date="2026-11-12")
        pl = self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (buy.id,)).fetchone()[0]
        pr = purchase_returns.post_return(
            self.con, self.admin, request_key="seal-pur-ret-01", supplier_id=self.sup,
            lines=[purchase_returns.ReturnLine(pl, 1)], reason="audit supplier return", return_date="2026-11-13")
        purchase_returns.reverse_return(self.con, self.admin, request_key="seal-pur-rev-01",
                                        return_id=pr.id, reason="audit reversal")
        return buy, sale

    def snapshot(self):
        return tuple(self.con.iterdump())

    def business_rows(self):
        """Every stored column except the item-name snapshot a later upgrade adds as an empty column."""
        def columns(table):
            return ",".join(r[1] for r in self.con.execute(f"PRAGMA table_info({table})") if r[1] != "item_name")
        return {t: self.con.execute(f"SELECT {columns(t)} FROM {t} ORDER BY id").fetchall()
                for t in PARENTS + CHILDREN}

    def clone(self, con, table):
        cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})") if r[1] != "id"]
        vals = [f"(SELECT max(line_no)+1 FROM {table})" if col == "line_no" else col for col in cols]
        con.execute(f"INSERT INTO {table} ({','.join(cols)}) SELECT {','.join(vals)} "
                    f"FROM {table} ORDER BY id LIMIT 1")

    def assert_protected(self):
        before = self.snapshot()
        for table in CHILDREN:
            with self.subTest(table=table):
                with self.assertRaisesRegex(sqlite3.IntegrityError, "مستند مالي مغلق"):
                    self.clone(self.con, table)
                self.assertEqual(self.snapshot(), before)
                self.assertFalse(self.con.in_transaction)
        self.assertEqual(inventory.reconcile(self.con), [])
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(self.con.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_legacy_upgrade_preserves_rows_and_seals_all_five_tables(self):
        self.seed()
        before = self.business_rows()
        self.assertEqual(document_seals.historical_anomalies(self.con), [])
        expected = [migration.version for migration in self.migs[65:]]
        self.assertEqual(expected[0], 66)
        self.assertEqual(migrate(self.con), expected)
        self.assertEqual(current_version(self.con), expected[-1])
        self.assertEqual(self.business_rows(), before)
        self.assert_protected()
        self.assertTrue(self.buy().replayed)
        self.assertTrue(self.sell().replayed)

    def test_fresh_posting_and_reversal_are_sealed(self):
        migrate(self.con)
        self.seed()
        self.assertEqual(self.con.execute("SELECT count(*) FROM financial_document_shapes WHERE sealed=1").fetchone()[0], 5)
        self.assert_protected()

    def test_missing_seal_rolls_back_whole_sale_at_commit(self):
        migrate(self.con)
        self.buy()
        before = self.snapshot()
        with patch.object(document_seals, "seal", return_value=None):
            with self.assertRaises(sqlite3.IntegrityError):
                self.sell()
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.con.in_transaction)
        self.assertEqual(self.sell().total, 40000)

    def test_failed_seal_rejects_incomplete_shape(self):
        migrate(self.con)
        before = self.snapshot()
        with self.assertRaisesRegex(sqlite3.IntegrityError, "مستند مالي ناقص"):
            with transaction(self.con):
                document_seals.prepare(self.con, "sale", 100, 1, 1)
                document_seals.seal(self.con, "sale", 100)
        self.assertEqual(self.snapshot(), before)

    def test_migration_refuses_corrupt_history_without_writes(self):
        self.seed()
        self.clone(self.con, "sale_payments")
        before = self.snapshot()
        self.assertEqual(document_seals.historical_anomalies(self.con), [("sale", 1, 1, 2)])
        with self.assertRaisesRegex(MigrationError, "sale:1"):
            migrate(self.con)
        self.assertEqual(current_version(self.con), 65)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.con.in_transaction)

    def test_second_connection_and_reopen_attempt_cannot_append(self):
        migrate(self.con)
        self.seed()
        before = self.snapshot()
        other = open_db(self.path)
        try:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "مستند مالي مغلق"):
                self.clone(other, "sale_payments")
            with self.assertRaisesRegex(sqlite3.IntegrityError, "مستند مالي ناقص أو مغلق"):
                other.execute("UPDATE financial_document_shapes SET sealed=0 WHERE kind='sale'")
            with self.assertRaisesRegex(sqlite3.IntegrityError, "مستند مالي مغلق"):
                other.execute("INSERT OR REPLACE INTO financial_document_shapes "
                              "(kind,document_id,line_count,payment_count) VALUES ('sale',1,9,9)")
        finally:
            other.close()
        self.assertEqual(self.snapshot(), before)

    def test_concurrent_writer_cannot_append_to_a_document_being_posted(self):
        migrate(self.con)
        self.buy()
        ready, begin, attempting = threading.Event(), threading.Event(), threading.Event()
        result = Queue()

        def append():
            try:
                with_other = open_db(self.path)
                try:
                    ready.set()
                    if not begin.wait(10):
                        raise AssertionError("posting did not reach seal")
                    attempting.set()
                    with_other.execute(
                        "INSERT INTO sale_payments(sale_id,method,amount,received) VALUES (1,'cash',100,100)")
                finally:
                    with_other.close()
            except BaseException as exc:
                result.put(exc)
            else:
                result.put(None)

        thread = threading.Thread(target=append, daemon=True)
        thread.start()
        self.assertTrue(ready.wait(10))
        real_seal = document_seals.seal

        def seal(con, kind, document_id):
            begin.set()
            if not attempting.wait(10):
                raise AssertionError("writer did not attempt append")
            real_seal(con, kind, document_id)

        try:
            with patch.object(document_seals, "seal", side_effect=seal):
                posted = self.sell()
        finally:
            begin.set()
            thread.join(15)
        self.assertFalse(thread.is_alive())
        error = result.get_nowait()
        self.assertIsInstance(error, sqlite3.IntegrityError)
        self.assertIn("مستند مالي مغلق", str(error))
        self.assertEqual(self.con.execute("SELECT sum(amount) FROM sale_payments WHERE sale_id=?",
                                          (posted.id,)).fetchone()[0], posted.total)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
