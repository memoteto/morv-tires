"""Commercial quote snapshots, permissions, arithmetic and absence of posting effects."""
from datetime import date, timedelta
from pathlib import Path
import sqlite3
import tempfile
import unittest

from morv.infra import sale_quotes, settings, users
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import migrate


class SaleQuotesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.con = open_db(Path(tmp.name) / "quotes.db", create=True)
        self.addCleanup(self.con.close)
        migrate(self.con)
        self.admin = users.create_user(self.con, None, "admin", "Admin", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        self.item = self.con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES('tire','TR-1','Tire 1','tire 1',10000,9000,8000)").lastrowid
        self.lines = (sale_quotes.QuoteLine(self.item, 4, 10000),)
        self.issued = date.today().isoformat()
        self.expires = (date.today() + timedelta(days=7)).isoformat()

    def args(self, key="quote-key-0001", **changes):
        args = dict(request_key=key, issued=self.issued, expires=self.expires,
                    lines=self.lines, customer_name="Test customer")
        args.update(changes)
        args["expected_totals"] = sale_quotes.preview(
            self.con, self.admin, args["lines"], args.get("invoice_discount", 0),
            prices_tax_inclusive=args.get("prices_tax_inclusive"))
        return args

    def save(self, **changes):
        return sale_quotes.save_quote(self.con, self.admin, **self.args(**changes))

    def financial_rows(self):
        return {table: self.con.execute(f"SELECT * FROM {table}").fetchall() for table in
                ("sales", "sale_lines", "sale_payments", "journal_entries", "journal_lines",
                 "stock_issues", "stock_lots")}

    def test_empty_stock_quote_and_revision_have_no_financial_effect(self):
        before = self.financial_rows()
        first = self.save()
        self.assertEqual(sale_quotes.get_quote(self.con, self.admin, first.quote_id)["totals"]["total"], 40000)
        second = self.save(key="quote-key-0002", quote_id=first.quote_id,
                           expected_revision=first.revision_id, reason="Quantity changed",
                           lines=(sale_quotes.QuoteLine(self.item, 2, 10000),))
        self.assertEqual(second.revision_no, 2)
        self.assertEqual(self.financial_rows(), before)
        self.assertEqual(sale_quotes.list_quotes(self.con, self.admin)[0][5], 20000)
        self.assertEqual(sale_quotes.get_quote(self.con, self.admin, first.quote_id,
                                             revision_id=first.revision_id)["totals"]["total"], 40000)

    def test_replay_and_stale_revision(self):
        args = self.args()
        first = sale_quotes.save_quote(self.con, self.admin, **args)
        self.assertTrue(sale_quotes.save_quote(self.con, self.admin, **args).replayed)
        with self.assertRaises(sale_quotes.QuoteError):
            sale_quotes.save_quote(self.con, self.admin, **dict(args, notes="changed"))
        self.save(key="quote-key-0002", quote_id=first.quote_id,
                  expected_revision=first.revision_id, reason="Second version")
        with self.assertRaises(sale_quotes.QuoteError):
            self.save(key="quote-key-0003", quote_id=first.quote_id,
                      expected_revision=first.revision_id, reason="Stale version")

    def test_tax_snapshot_and_changed_preview(self):
        settings.put(self.con, "tax.enabled", "1")
        settings.put(self.con, "tax.rate", "1400")
        args = self.args(prices_tax_inclusive=False, invoice_discount=1000)
        saved = sale_quotes.save_quote(self.con, self.admin, **args)
        original = sale_quotes.get_quote(self.con, self.admin, saved.quote_id)
        self.assertEqual(original["totals"]["tax_total"], 5460)
        settings.put(self.con, "tax.rate", "1000")
        self.con.execute("UPDATE items SET name='Changed name' WHERE id=?", (self.item,))
        self.assertEqual(sale_quotes.get_quote(self.con, self.admin, saved.quote_id), original)
        with self.assertRaises(sale_quotes.QuoteError):
            sale_quotes.save_quote(self.con, self.admin, **dict(args, request_key="quote-key-0002"))

    def test_permission_price_discount_and_immutability(self):
        args = self.args()
        saved = sale_quotes.save_quote(self.con, self.cashier, **args)
        with self.assertRaises(sale_quotes.QuoteError):
            sale_quotes.preview(self.con, self.cashier, (sale_quotes.QuoteLine(self.item, 1, 12345),))
        with self.assertRaises(sale_quotes.QuoteError):
            sale_quotes.preview(self.con, self.cashier, self.lines, 100)
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.quote.manage", False)
        with self.assertRaises(sale_quotes.QuoteError):
            sale_quotes.save_quote(self.con, self.cashier, **args)
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.quote.view", False)
        with self.assertRaises(sale_quotes.QuoteError):
            sale_quotes.get_quote(self.con, self.cashier, saved.quote_id)
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("UPDATE sale_quote_revisions SET notes='changed' WHERE id=?", (saved.revision_id,))
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("DELETE FROM sale_quote_revisions WHERE id=?", (saved.revision_id,))
