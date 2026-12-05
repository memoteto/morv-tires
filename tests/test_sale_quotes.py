"""Commercial quote snapshots, permissions, arithmetic and absence of posting effects."""
from datetime import date, timedelta
from pathlib import Path
import sqlite3
import tempfile
import unittest

from morv.infra import sale_quotes, settings, users
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import load_migrations, migrate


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

    def test_states_revision_expiry_and_no_financial_effect(self):
        before = self.financial_rows()
        saved = self.save()
        args = dict(quote_id=saved.quote_id, expected_revision=saved.revision_id,
                    request_key="quote-event-0001", state="sent", reason="Confirmed by staff")
        event = sale_quotes.set_state(self.con, self.admin, **args)
        self.assertEqual(sale_quotes.set_state(self.con, self.admin, **args), event)
        with self.assertRaises(sale_quotes.QuoteError):
            sale_quotes.set_state(self.con, self.admin, **dict(args, reason="Different"))
        sale_quotes.set_state(self.con, self.admin, **dict(
            args, request_key="quote-event-0002", state="accepted", reason="Customer confirmed"))
        self.assertEqual(sale_quotes.list_quotes(self.con, self.admin, state="accepted")[0][0], saved.quote_id)
        revised = self.save(key="quote-key-0002", quote_id=saved.quote_id,
                            expected_revision=saved.revision_id, reason="New terms")
        self.assertEqual(sale_quotes.get_quote(self.con, self.admin, saved.quote_id)["state"], "draft")
        self.assertEqual(sale_quotes.history(self.con, self.admin, saved.quote_id)[1][-1], "accepted")
        self.assertEqual(len(sale_quotes.state_history(self.con, self.admin, saved.quote_id, saved.revision_id)), 2)
        with self.assertRaises(sale_quotes.QuoteError):
            sale_quotes.set_state(self.con, self.admin, **dict(args, request_key="quote-event-0003"))
        cancel = dict(args, expected_revision=revised.revision_id, request_key="quote-event-0004", state="cancelled")
        with self.assertRaises(sale_quotes.QuoteError):
            sale_quotes.set_state(self.con, self.cashier, **cancel)
        sale_quotes.set_state(self.con, self.admin, **cancel)
        with self.assertRaises(sale_quotes.QuoteError):
            self.save(key="quote-key-0003", quote_id=saved.quote_id,
                      expected_revision=revised.revision_id, reason="Reopen cancelled")
        self.assertEqual(self.financial_rows(), before)

    def test_expiry_is_read_only_and_cannot_accept_expired_revision(self):
        from unittest.mock import patch

        saved = self.save(expires=self.issued)
        next_day = date.today() + timedelta(days=1)
        before = self.financial_rows()
        with patch("morv.infra.sale_quotes.date") as clock:
            clock.today.return_value = next_day
            clock.fromisoformat.side_effect = date.fromisoformat
            self.assertEqual(sale_quotes.get_quote(self.con, self.admin, saved.quote_id)["state"], "expired")
            self.assertEqual(len(sale_quotes.list_quotes(self.con, self.admin, state="expired")), 1)
            with self.assertRaises(sale_quotes.QuoteError):
                sale_quotes.set_state(self.con, self.admin, quote_id=saved.quote_id,
                                      expected_revision=saved.revision_id, request_key="quote-event-0001",
                                      state="accepted", reason="Late response")
        self.assertEqual(sale_quotes.state_history(self.con, self.admin, saved.quote_id, saved.revision_id), [])
        self.assertEqual(self.financial_rows(), before)

    def test_upgrade_respects_existing_sales_permission(self):
        old = open_db(Path(self.con.execute("PRAGMA database_list").fetchone()[2]).with_name("old.db"), create=True)
        self.addCleanup(old.close)
        migrations = load_migrations()
        migrate(old, migrations[:61])
        admin = users.create_user(old, None, "admin", "Admin", "Admin12345", "manager")
        normal = users.create_user(old, admin, "normal", "Normal", "Cash12345", "cashier")
        restricted = users.create_user(old, admin, "limited", "Limited", "Cash12345", "cashier")
        old.execute("DELETE FROM user_permissions WHERE perm LIKE 'sales.quote.%'")
        users.set_permission(old, admin, restricted.id, "sales.post", False)
        before = old.execute("SELECT * FROM sales").fetchall()
        migrate(old, migrations)
        self.assertTrue(users.has_permission(old, normal, "sales.quote.view"))
        self.assertTrue(users.has_permission(old, normal, "sales.quote.manage"))
        self.assertFalse(users.has_permission(old, normal, "sales.quote.cancel"))
        self.assertFalse(users.has_permission(old, restricted, "sales.quote.view"))
        self.assertFalse(users.has_permission(old, restricted, "sales.quote.manage"))
        self.assertTrue(users.has_permission(old, admin, "sales.quote.cancel"))
        self.assertEqual(old.execute("SELECT * FROM sales").fetchall(), before)
        self.assertEqual(old.execute("PRAGMA foreign_key_check").fetchall(), [])
