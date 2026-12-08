"""RFQ conversion to purchase invoices: partial receipts, exact totals, links, refusals and rollback."""
from datetime import date, timedelta
from pathlib import Path
import sqlite3
import tempfile
import unittest

from morv.core.rfq import Discount, QuantityPrice, QuoteLine, QuoteTerms, RequestLine, RfqError
from morv.infra import reports, rfq, rfq_awards, rfq_documents, rfq_prices, rfq_purchase, users
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import migrate
from morv.infra.purchasing import PurchaseError


class ConvertTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.con = open_db(Path(tmp.name) / "convert.db", create=True)
        self.addCleanup(self.con.close)
        migrate(self.con)
        self.admin = users.create_user(self.con, None, "admin", "Admin", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        self.supplier = self.con.execute("INSERT INTO suppliers(name,name_norm,mobile,payment_days) "
                                         "VALUES('Supplier','supplier','01000000000',5)").lastrowid
        self.items = tuple(self.con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES('tire',?,?,?,100,100,100)", (f"TR-{i}", f"Tire {i}", f"tire {i}")).lastrowid for i in range(2))
        self.today = date.today()
        self.seq = 0
        self.issued = (self.today - timedelta(days=2)).isoformat()
        self.expires = (self.today + timedelta(days=10)).isoformat()
        self.request = rfq.save_request(
            self.con, self.admin, request_key=self.key(), issued=self.issued, expires=self.expires,
            lines=(RequestLine("a", self.items[0], 10, 2024), RequestLine("b", self.items[1], 5)),
            supplier_ids=(self.supplier,))
        self.request_lines = [x["id"] for x in rfq.get_request(self.con, self.admin, self.request.request_id)["lines"]]

    def key(self):
        self.seq += 1
        return f"convert-test-{self.seq:08d}"

    def quote(self, terms=None, dot="2324", shares=(None, None)):
        terms = terms or QuoteTerms(price_mode="none", payment_days=30, freight_amount=1001,
                                    invoice_discount=Discount("amount", 1003))
        previous = self.con.execute("SELECT max(id) FROM supplier_quote_revisions").fetchone()[0]
        saved = rfq.save_quote(
            self.con, self.admin, request_key=self.key(), rfq_revision_id=self.request.revision_id,
            supplier_id=self.supplier, reference="Q", issued=self.issued, expires=self.expires, terms=terms,
            expected_quote=previous, reason="update" if previous else "",
            lines=(QuoteLine(self.request_lines[0], "l1", 10, 10007, offered_item_id=self.items[0], dot=dot,
                             conformity="match", discount=Discount("amount", 1001), tier_mode="graduated",
                             tiers=(QuantityPrice(4, 9000),), freight_share=shares[0]),
                   QuoteLine(self.request_lines[1], "l2", 5, 20011, offered_item_id=self.items[1], dot=dot,
                             conformity="match", freight_share=shares[1])))
        return saved.revision_id

    def approve(self, quote_id, quantities=(10, 5)):
        ids = [r[0] for r in self.con.execute(
            "SELECT id FROM supplier_quote_lines WHERE quote_revision_id=? ORDER BY line_no", (quote_id,))]
        award = rfq_awards.approve(
            self.con, self.admin, request_id=self.request.request_id, expected_revision=self.request.revision_id,
            expected_award=self.con.execute("SELECT max(id) FROM rfq_awards").fetchone()[0],
            request_key=self.key(), method="manual", picks=list(zip(ids, quantities, strict=True)),
            reason="test reason")
        return award.award_id

    def award_lines(self, award_id):
        return [r[0] for r in self.con.execute("SELECT id FROM rfq_award_lines WHERE award_id=? ORDER BY id",
                                               (award_id,))]

    def convert(self, award_id, quote_id, receipts, by=None, **kw):
        args = dict(award_id=award_id, quote_id=quote_id, request_key=self.key(),
                    supplier_invoice_no=f"S-{self.seq}", invoice_date=self.today.isoformat(),
                    received_date=self.today.isoformat(), receipts=receipts)
        args.update(kw)
        return rfq_purchase.convert(self.con, by or self.admin, **args)

    def counts(self):
        return tuple(self.con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in (
            "purchase_invoices", "purchase_lines", "purchase_rfq_links", "stock_lots", "journal_entries"))

    def test_full_delivery_matches_the_approval_and_fixes_due_date_from_received_date(self):
        quote = self.quote()
        award = self.approve(quote)
        stored = rfq_awards.get_awards(self.con, self.admin, self.request.request_id)[0]
        first, second = self.award_lines(award)
        received = (self.today - timedelta(days=1)).isoformat()
        done = self.convert(award, quote, [(first, 10), (second, 5)], received_date=received)
        self.assertFalse(done.invoice.replayed)
        self.assertEqual(done.invoice.total, stored["payable"])
        row = self.con.execute("SELECT payment_days_snapshot, due_date, received_date FROM purchase_invoices").fetchone()
        self.assertEqual(row[0], 30)
        self.assertEqual(row[1], (self.today - timedelta(days=1) + timedelta(days=30)).isoformat())
        self.assertEqual(self.con.execute("SELECT count(*) FROM purchase_rfq_links").fetchone()[0], 3)
        after = rfq_awards.get_awards(self.con, self.admin, self.request.request_id)[0]
        self.assertFalse(after["effective"])
        self.assertEqual([x["received"] for x in after["lines"]], [10, 5])

    def test_partial_deliveries_add_up_exactly_across_a_tier_boundary(self):
        quote = self.quote()
        award = self.approve(quote)
        stored = rfq_awards.get_awards(self.con, self.admin, self.request.request_id)[0]
        first, second = self.award_lines(award)
        totals = [self.convert(award, quote, receipts).invoice.total
                  for receipts in ([(first, 2)], [(first, 5), (second, 2)], [(first, 3), (second, 3)])]
        self.assertEqual(sum(totals), stored["payable"])
        invoices = self.con.execute("SELECT discount_sum, freight_sum FROM (SELECT sum(invoice_discount) discount_sum, "
                                    "sum(freight_amount) freight_sum FROM purchase_invoices)").fetchone()
        self.assertEqual(invoices, (1003, 1001))
        self.assertEqual(self.con.execute("SELECT sum(qty) FROM purchase_lines").fetchone()[0], 15)

    def test_replay_returns_the_same_invoice_and_a_changed_body_is_refused(self):
        quote = self.quote()
        award = self.approve(quote)
        first, _ = self.award_lines(award)
        key = self.key()
        once = self.convert(award, quote, [(first, 4)], request_key=key, supplier_invoice_no="S-1")
        before = self.counts()
        again = self.convert(award, quote, [(first, 4)], request_key=key, supplier_invoice_no="S-1")
        self.assertTrue(again.invoice.replayed)
        self.assertEqual((again.invoice.id, again.invoice.total), (once.invoice.id, once.invoice.total))
        self.assertEqual(before, self.counts())
        with self.assertRaises(RfqError):
            self.convert(award, quote, [(first, 5)], request_key=key, supplier_invoice_no="S-1")

    def test_over_receipt_and_cancelling_what_was_received_are_refused(self):
        quote = self.quote()
        award = self.approve(quote)
        first, second = self.award_lines(award)
        self.convert(award, quote, [(first, 6)])
        with self.assertRaises(RfqError):
            self.convert(award, quote, [(first, 5)])
        with self.assertRaises(RfqError):
            rfq_awards.cancel_award(self.con, self.admin, award_id=award, request_key=self.key(),
                                    reason="not needed", lines=[(first, 5)])
        rfq_awards.cancel_award(self.con, self.admin, award_id=award, request_key=self.key(), reason="not needed")
        after = rfq_awards.get_awards(self.con, self.admin, self.request.request_id)[0]
        self.assertEqual([(x["received"], x["cancelled"], x["remaining"]) for x in after["lines"]],
                         [(6, 4, 0), (0, 5, 0)])
        self.assertFalse(after["effective"])
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("INSERT INTO rfq_award_cancellations(award_line_id,qty,request_key,payload_hash,reason,"
                             "user_id) VALUES(?,?,?,?,?,?)", (first, 1, self.key(), "h", "direct write", self.admin.id))
        del second

    def test_partly_received_award_still_blocks_a_new_one_until_closed(self):
        quote = self.quote()
        award = self.approve(quote)
        first, _ = self.award_lines(award)
        self.convert(award, quote, [(first, 1)])
        with self.assertRaises(RfqError):
            self.approve(quote)

    def test_unsupported_freight_terms_are_refused_not_guessed(self):
        manual = QuoteTerms(price_mode="none", freight_amount=1001, freight_basis="manual")
        per_delivery = QuoteTerms(price_mode="none", freight_amount=1001, freight_scope="per_delivery")
        for terms, shares in ((manual, (600, 401)), (per_delivery, (None, None))):
            with self.subTest(basis=terms.freight_basis, scope=terms.freight_scope):
                quote = self.quote(terms, shares=shares)
                award = self.approve(quote)
                before = self.counts()
                with self.assertRaises(RfqError):
                    self.convert(award, quote, [(self.award_lines(award)[0], 5)])
                self.assertEqual(before, self.counts())
                rfq_awards.cancel_award(self.con, self.admin, award_id=award, request_key=self.key(),
                                        reason="next case")

    def test_without_purchase_permission_nothing_is_written(self):
        quote = self.quote()
        award = self.approve(quote)
        first, _ = self.award_lines(award)
        before = self.counts()
        with self.assertRaises(PurchaseError):
            self.convert(award, quote, [(first, 5)], by=self.cashier)
        self.assertEqual(before, self.counts())

    def test_failure_after_pricing_rolls_back_everything(self):
        quote = self.quote(dot=None)
        award = self.approve(quote)
        first, _ = self.award_lines(award)
        before = self.counts()
        with self.assertRaises(PurchaseError):
            self.convert(award, quote, [(first, 5)])
        self.assertEqual(before, self.counts())
        self.assertFalse(self.con.in_transaction)
        done = self.convert(award, quote, [(first, 5)], dots={first: "2324"})
        self.assertGreater(done.invoice.total, 0)

    def test_aging_uses_the_stored_due_date_not_the_current_supplier_terms(self):
        quote = self.quote()
        award = self.approve(quote)
        first, _ = self.award_lines(award)
        self.convert(award, quote, [(first, 5)])
        self.con.execute("UPDATE suppliers SET payment_days=0")
        tomorrow = (self.today + timedelta(days=1)).isoformat()
        table = reports.supplier_aging(self.con, tomorrow, due_only=True)
        self.assertEqual([r for r in table.rows if r[0] == "line"], [])

    def test_quote_of_another_award_and_unknown_lines_are_refused(self):
        quote = self.quote()
        award = self.approve(quote)
        with self.assertRaises(RfqError):
            self.convert(award, quote, [(999999, 1)])
        with self.assertRaises(RfqError):
            self.convert(award, quote + 1000, [(self.award_lines(award)[0], 1)])

    def test_receivable_lists_only_what_is_still_open(self):
        quote = self.quote()
        award = self.approve(quote)
        first, second = self.award_lines(award)
        basket = rfq_purchase.receivable(self.con, self.admin, award)[0]
        self.assertEqual((basket["supplier"], basket["payment_days"]), ("Supplier", 30))
        self.assertEqual([(x["id"], x["remaining"], x["dot"]) for x in basket["lines"]],
                         [(first, 10, "2324"), (second, 5, "2324")])
        self.convert(award, quote, [(first, 10), (second, 2)])
        self.assertEqual([x["remaining"] for x in rfq_purchase.receivable(self.con, self.admin, award)[0]["lines"]],
                         [0, 3])
        self.convert(award, quote, [(second, 3)])
        self.assertEqual(rfq_purchase.receivable(self.con, self.admin, award), [])

    def test_price_history_lists_quotes_and_actual_purchases_without_mixing_them(self):
        quote = self.quote()
        award = self.approve(quote)
        first, second = self.award_lines(award)
        self.convert(award, quote, [(first, 4)])
        everything = rfq_prices.history(self.con, self.admin)
        self.assertEqual(sorted(p.kind for p in everything), ["invoice", "invoice", "quote", "quote"])
        invoices = sorted((p for p in everything if p.kind == "invoice"), key=lambda p: -p.unit_price)
        # four units cross the graduated tier boundary, so the invoice holds two price segments
        self.assertEqual([(p.qty, p.unit_price, p.status, p.dot) for p in invoices],
                         [(3, 10007, "من اعتماد عروض", "2324"), (1, 9000, "من اعتماد عروض", "2324")])
        offered = next(p for p in everything if p.kind == "quote" and p.item == "Tire 0")
        self.assertEqual((offered.unit_price, offered.status, offered.basis, offered.dot),
                         (10007, "ساري", "بلا ضريبة", "2324"))
        only = rfq_prices.history(self.con, self.admin, source="invoice", item_id=self.items[0])
        self.assertEqual([p.kind for p in only], ["invoice", "invoice"])
        self.assertEqual(rfq_prices.history(self.con, self.admin, item_id=self.items[1], source="invoice"), [])
        self.assertEqual({p.item for p in rfq_prices.history(self.con, self.admin, item_text="tire 1")}, {"Tire 1"})
        self.assertEqual({p.item for p in rfq_prices.history(self.con, self.admin, item_text="TR-0")}, {"Tire 0"})
        self.assertEqual(rfq_prices.history(self.con, self.admin, item_text="%"), [])
        self.assertEqual(rfq_prices.history(self.con, self.admin, start="2999-01-01"), [])
        pages = [rfq_prices.history(self.con, self.admin, limit=1, offset=i) for i in range(4)]
        self.assertEqual([len(p) for p in pages], [1, 1, 1, 1])
        self.assertEqual(len({(p[0].kind, p[0].item, p[0].unit_price, p[0].qty) for p in pages}), 4)
        self.assertEqual(rfq_prices.history(self.con, self.admin, limit=1, offset=4), [])
        del second

    def test_price_history_hides_actual_cost_without_cost_permission_and_requires_view(self):
        quote = self.quote()
        award = self.approve(quote)
        first, _ = self.award_lines(award)
        self.convert(award, quote, [(first, 4)])
        self.assertEqual({p.kind for p in rfq_prices.history(self.con, self.cashier)}, {"quote"})
        with self.assertRaises(RfqError):
            rfq_prices.history(self.con, self.cashier, limit=1000)
        with self.assertRaises(RfqError):
            rfq_prices.history(self.con, None)
        self.assertEqual({p.status for p in rfq_prices.history(self.con, self.admin, today="2999-01-01")
                          if p.kind == "quote"}, {"منتهٍ"})

    def test_request_table_lists_needs_without_naming_any_supplier(self):
        table = rfq_documents.request_table(self.con, self.admin, self.request.request_id)
        self.assertEqual([r[1][1:] for r in table.rows], [("Tire 0", "10", "2024", ""), ("Tire 1", "5", "", "")])
        self.assertIn("RFQ-", table.title)
        text = repr(table)
        self.assertNotIn("Supplier", text)
        with self.assertRaises(RfqError):
            rfq_documents.request_table(self.con, None, self.request.request_id)


if __name__ == "__main__":
    unittest.main()
