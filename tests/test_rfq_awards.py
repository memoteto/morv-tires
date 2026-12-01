"""RFQ approvals: server-side pricing, replay, single effective plan, cancellations and immutability."""
from datetime import date, timedelta
from pathlib import Path
import sqlite3
import tempfile
import unittest

from morv.core.rfq import QuoteLine, QuoteTerms, RequestLine, RfqError
from morv.infra import rfq, rfq_awards, users
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import migrate


class AwardTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.con = open_db(Path(tmp.name) / "awards.db", create=True)
        self.addCleanup(self.con.close)
        migrate(self.con)
        self.admin = users.create_user(self.con, None, "admin", "Admin", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        self.sup = tuple(self.con.execute("INSERT INTO suppliers(name,name_norm,mobile) VALUES(?,?,?)",
                         (f"Supplier {i}", f"supplier {i}", f"0100000000{i}")).lastrowid for i in range(3))
        self.items = tuple(self.con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES('tire',?,?,?,100,100,100)", (f"TR-{i}", f"Tire {i}", f"tire {i}")).lastrowid for i in range(2))
        self.today = date.today().isoformat()
        self.later = (date.today() + timedelta(days=10)).isoformat()
        self.seq = 0
        saved = rfq.save_request(self.con, self.admin, request_key=self.key(), issued=self.today, expires=self.later,
                                 lines=(RequestLine("a", self.items[0], 10, 2024), RequestLine("b", self.items[1], 5)),
                                 supplier_ids=self.sup)
        self.saved = saved
        self.lines = [x["id"] for x in rfq.get_request(self.con, self.admin, saved.request_id)["lines"]]
        self.a = self.quote(self.sup[0], 10000, 20000)
        self.b = self.quote(self.sup[1], 9000, 21000)

    def key(self):
        self.seq += 1
        return f"award-test-{self.seq:08d}"

    def quote(self, supplier, price_a, price_b, qty_a=10, expires=None, previous=None):
        saved = rfq.save_quote(
            self.con, self.admin, request_key=self.key(), rfq_revision_id=self.saved.revision_id, supplier_id=supplier,
            reference="Q", issued=self.today, expires=expires or self.later, terms=QuoteTerms(price_mode="none"),
            expected_quote=previous, reason="update" if previous else "",
            lines=(QuoteLine(self.lines[0], "l1", qty_a, price_a, dot="2324", conformity="match"),
                   QuoteLine(self.lines[1], "l2", 5, price_b, dot="2324", conformity="match")))
        return saved.revision_id

    def line_ids(self, quote_id):
        return [r[0] for r in self.con.execute(
            "SELECT id FROM supplier_quote_lines WHERE quote_revision_id=? ORDER BY line_no", (quote_id,))]

    def approve(self, picks, method="manual", by=None, **kw):
        args = dict(request_id=self.saved.request_id, expected_revision=self.saved.revision_id, expected_award=None,
                    request_key=self.key(), method=method, picks=picks, reason="test reason")
        args.update(kw)
        return rfq_awards.approve(self.con, by or self.admin, **args)

    def full(self, quote_id):
        first, second = self.line_ids(quote_id)
        return [(first, 10), (second, 5)]

    def test_best_complete_prices_on_server_and_has_no_accounting_side_effects(self):
        tables = ("journal_entries", "journal_lines", "purchase_invoices", "stock_lots", "cost_layers",
                  "stock_movements", "items", "suppliers")
        before = {t: self.con.execute(f"SELECT * FROM {t}").fetchall() for t in tables}
        award = self.approve(self.full(self.b), "best_complete")
        self.assertEqual(award.award_no, 1)
        got = rfq_awards.get_awards(self.con, self.admin, self.saved.request_id)[0]
        self.assertEqual((got["economic"], got["payable"], got["effective"]), (195000, 195000, True))
        self.assertEqual([(x["qty"], x["cost"]) for x in got["lines"]], [(10, 90000), (5, 105000)])
        self.assertEqual(before, {t: self.con.execute(f"SELECT * FROM {t}").fetchall() for t in tables})

    def test_best_complete_label_refused_for_a_dearer_offer(self):
        with self.assertRaises(RfqError):
            self.approve(self.full(self.a), "best_complete")

    def test_replay_and_key_reuse_with_other_payload(self):
        key = self.key()
        first = self.approve(self.full(self.b), request_key=key)
        again = self.approve(self.full(self.b), request_key=key)
        self.assertEqual((again.award_id, again.replayed), (first.award_id, True))
        with self.assertRaises(RfqError):
            self.approve(self.full(self.a), request_key=key)

    def test_one_effective_plan_and_reapproval_after_full_cancellation(self):
        first = self.approve(self.full(self.b))
        with self.assertRaises(RfqError):
            self.approve(self.full(self.a), expected_award=first.award_id)
        with self.assertRaises(sqlite3.DatabaseError), self.con:
            self.con.execute("INSERT INTO rfq_awards(request_id,rfq_revision_id,award_no,previous_award_id,request_key,"
                             "payload_hash,method,economic,payable,baskets_json,search_json,warnings_json,reason,user_id)"
                             " VALUES(?,?,2,?,?,'h','manual',1,1,'[]','{}','[]','r',1)",
                             (self.saved.request_id, self.saved.revision_id, first.award_id, self.key()))
        rfq_awards.cancel_award(self.con, self.admin, award_id=first.award_id, request_key=self.key(), reason="changed")
        self.assertFalse(rfq_awards.get_awards(self.con, self.admin, self.saved.request_id)[0]["effective"])
        with self.assertRaises(RfqError):
            self.approve(self.full(self.a), expected_award=None)
        second = self.approve(self.full(self.a), expected_award=first.award_id)
        self.assertEqual(second.award_no, 2)

    def test_partial_cancel_keeps_remainder_effective_and_blocks_request_changes(self):
        award = self.approve(self.full(self.b))
        line = rfq_awards.get_awards(self.con, self.admin, self.saved.request_id)[0]["lines"][0]["id"]
        rfq_awards.cancel_award(self.con, self.admin, award_id=award.award_id, request_key=self.key(),
                                reason="part", lines=[(line, 4)])
        got = rfq_awards.get_awards(self.con, self.admin, self.saved.request_id)[0]
        self.assertEqual([x["remaining"] for x in got["lines"]], [6, 5])
        self.assertTrue(got["effective"])
        with self.assertRaises(RfqError):
            rfq_awards.cancel_award(self.con, self.admin, award_id=award.award_id, request_key=self.key(),
                                    reason="too much", lines=[(line, 7)])
        with self.assertRaises(RfqError):
            rfq.cancel_request(self.con, self.admin, request_id=self.saved.request_id,
                               expected_revision=self.saved.revision_id, request_key=self.key(), reason="cancel")
        with self.assertRaises(RfqError):
            rfq.save_request(self.con, self.admin, request_key=self.key(), issued=self.today, expires=self.later,
                             lines=(RequestLine("a", self.items[0], 9),), supplier_ids=self.sup[:1],
                             request_id=self.saved.request_id, expected_revision=self.saved.revision_id, reason="edit")

    def test_split_between_suppliers_and_over_buying_refused(self):
        a1, _ = self.line_ids(self.a)
        _, b2 = self.line_ids(self.b)
        self.approve([(a1, 10), (b2, 5)])
        for picks in ([(a1, 11)], [(a1, 6), (self.line_ids(self.b)[0], 5)]):
            with self.assertRaises(RfqError):
                self.approve(picks, request_key=self.key())

    def test_manual_partial_needs_reason_and_records_shortfall(self):
        first, _ = self.line_ids(self.b)
        with self.assertRaises(RfqError):
            self.approve([(first, 4)], reason="")
        award = self.approve([(first, 4)], reason="only part")
        self.assertEqual(rfq_awards.get_awards(self.con, self.admin, self.saved.request_id)[0]["lines"][0]["qty"], 4)
        self.assertTrue(award.award_id)

    def test_stale_expired_and_withdrawn_offers_are_refused(self):
        old = self.line_ids(self.b)
        newer = self.quote(self.sup[1], 8000, 20000, previous=self.b)
        with self.assertRaises(RfqError):
            self.approve([(old[0], 10)])
        award = self.approve(self.full(newer))
        rfq_awards.cancel_award(self.con, self.admin, award_id=award.award_id, request_key=self.key(), reason="redo")
        # A withdrawn latest revision has no lines to pick from.
        rfq.withdraw_quote(self.con, self.admin, quote_id=self.a, request_key=self.key(), reason="withdrawn")
        with self.assertRaises(RfqError):
            self.approve([(self.line_ids(self.a)[0], 1)], request_key=self.key(), expected_award=award.award_id)

    def test_permissions_defaults_and_settings_control(self):
        self.assertTrue(users.has_permission(self.con, self.cashier, "purchases.rfq.approve"))
        award = self.approve(self.full(self.b), by=self.cashier)
        with self.assertRaises(RfqError):
            rfq_awards.cancel_award(self.con, self.cashier, award_id=award.award_id, request_key=self.key(), reason="no")
        users.set_permission(self.con, self.admin, self.cashier.id, "purchases.rfq.approve", False)
        with self.assertRaises(RfqError):
            self.approve(self.full(self.b), by=self.cashier, expected_award=award.award_id)
        with self.assertRaises(RfqError):
            self.approve(self.full(self.b), by=None)

    def test_stored_records_are_immutable(self):
        award = self.approve(self.full(self.b))
        rfq_awards.cancel_award(self.con, self.admin, award_id=award.award_id, request_key=self.key(), reason="stored")
        for sql in ("UPDATE rfq_awards SET economic=1", "DELETE FROM rfq_awards", "UPDATE rfq_award_lines SET qty=1",
                    "DELETE FROM rfq_award_lines", "UPDATE rfq_award_cancellations SET qty=1",
                    "DELETE FROM rfq_award_cancellations"):
            with self.subTest(sql), self.assertRaises(sqlite3.DatabaseError), self.con:
                self.con.execute(sql)


if __name__ == "__main__":
    unittest.main()
