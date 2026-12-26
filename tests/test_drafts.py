"""Unposted drafts: private to the owner, versioned, and with no stock, entry or number effect."""
import os
import sqlite3
import shutil
import tempfile
import unittest
import uuid
from pathlib import Path

from morv.infra import drafts, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.drafts import DraftConflict, DraftError

DOC = {"schema": 1, "lines": [{"item_id": 1, "qty": 2}], "note": "ملاحظة"}


def key() -> str:
    return uuid.uuid4().hex


class DraftsTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "d.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.cash1 = users.create_user(self.con, self.admin, "cash1", "كاشير1", "Cash12345", "cashier")
        self.cash2 = users.create_user(self.con, self.admin, "cash2", "كاشير2", "Cash12345", "cashier")

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def ledger_rows(self):
        return {t: self.con.execute(f"SELECT * FROM {t}").fetchall() for t in
                ("sales", "sale_lines", "purchase_invoices", "journal_entries", "journal_lines", "stock_lots",
                 "stock_movements", "cost_layers")}

    def test_saving_resuming_and_deleting_a_draft_touch_no_stock_entry_or_number(self):
        before = self.ledger_rows()
        saved = drafts.save(self.con, self.cash1, kind="sale", payload=DOC, title="عميل أ", request_key=key())
        self.assertEqual((saved.version, saved.title), (1, "عميل أ"))
        again = drafts.save(self.con, self.cash1, kind="sale", payload={**DOC, "note": "جديد"},
                            draft_id=saved.id, expected_version=1)
        self.assertEqual(again.version, 2)
        self.assertEqual(drafts.load(self.con, self.cash1, saved.id, "sale").payload["note"], "جديد")
        self.assertEqual([d.id for d in drafts.list_mine(self.con, self.cash1, "sale")], [saved.id])
        drafts.delete(self.con, self.cash1, saved.id, "sale", 2)
        self.assertEqual(drafts.list_mine(self.con, self.cash1, "sale"), [])
        self.assertEqual(self.ledger_rows(), before)

    def test_a_draft_is_private_to_its_owner_even_from_a_manager(self):
        saved = drafts.save(self.con, self.cash1, kind="sale", payload=DOC, request_key=key())
        for other in (self.cash2, self.admin):
            self.assertEqual(drafts.list_mine(self.con, other, "sale"), [])
            with self.assertRaises(DraftError):
                drafts.load(self.con, other, saved.id, "sale")
            with self.assertRaises(DraftError):
                drafts.delete(self.con, other, saved.id, "sale", 1)
            with self.assertRaises(DraftError):
                drafts.save(self.con, other, kind="sale", payload=DOC, draft_id=saved.id, expected_version=1)
        self.assertEqual(len(drafts.list_mine(self.con, self.cash1, "sale")), 1)

    def test_a_stale_copy_cannot_overwrite_or_delete_a_newer_save(self):
        saved = drafts.save(self.con, self.cash1, kind="sale", payload=DOC, request_key=key())
        drafts.save(self.con, self.cash1, kind="sale", payload={**DOC, "note": "من نافذة"},
                    draft_id=saved.id, expected_version=1)
        with self.assertRaises(DraftConflict):
            drafts.save(self.con, self.cash1, kind="sale", payload=DOC, draft_id=saved.id, expected_version=1)
        with self.assertRaises(DraftConflict):
            drafts.delete(self.con, self.cash1, saved.id, "sale", 1)
        self.assertEqual(drafts.load(self.con, self.cash1, saved.id, "sale").payload["note"], "من نافذة")

    def test_delete_needs_the_current_version_and_never_removes_a_newer_or_foreign_draft(self):
        saved = drafts.save(self.con, self.cash1, kind="sale", payload=DOC, request_key=key())
        newer = drafts.save(self.con, self.cash1, kind="sale", payload={**DOC, "note": "أحدث"},
                            draft_id=saved.id, expected_version=1)
        rows = lambda: self.con.execute("SELECT id, owner_id, version, payload FROM document_drafts").fetchall()  # noqa: E731
        before = rows()
        with self.assertRaises(TypeError):                   # the version is not optional
            drafts.delete(self.con, self.cash1, saved.id, "sale")
        for bad in (None, "2", 1, 3):
            with self.assertRaises(DraftError):
                drafts.delete(self.con, self.cash1, saved.id, "sale", bad)
        for other in (self.cash2, self.admin):
            with self.assertRaises(DraftError):
                drafts.delete(self.con, other, saved.id, "sale", newer.version)
        self.assertEqual(rows(), before)
        drafts.delete(self.con, self.cash1, saved.id, "sale", newer.version)
        self.assertEqual(rows(), [])

    def test_an_id_is_never_reused_so_a_stale_window_cannot_reach_a_newer_draft(self):
        old = drafts.save(self.con, self.cash1, kind="sale", payload=DOC, request_key=key())
        drafts.delete(self.con, self.cash1, old.id, "sale", old.version)
        fresh = drafts.save(self.con, self.cash1, kind="sale", payload={**DOC, "note": "جديدة"}, request_key=key())
        self.assertGreater(fresh.id, old.id)
        with self.assertRaises(DraftError):
            drafts.save(self.con, self.cash1, kind="sale", payload=DOC, draft_id=old.id, expected_version=old.version)
        with self.assertRaises(DraftError):
            drafts.delete(self.con, self.cash1, old.id, "sale", old.version)
        self.assertEqual(drafts.load(self.con, self.cash1, fresh.id, "sale").payload["note"], "جديدة")
        for sql in ("UPDATE document_drafts SET id=id+100, version=version+1",
                    "UPDATE document_drafts SET created_at='2020-01-01 00:00:00', version=version+1",
                    "UPDATE document_drafts SET request_key='another-key-1', version=version+1"):
            with self.assertRaises(sqlite3.DatabaseError):
                self.con.execute(sql)

    def test_creating_twice_with_one_request_key_is_one_draft_and_a_different_content_is_refused(self):
        one = key()
        first = drafts.save(self.con, self.cash1, kind="sale", payload=DOC, request_key=one)
        again = drafts.save(self.con, self.cash1, kind="sale", payload=DOC, request_key=one)
        self.assertEqual((again.id, again.version), (first.id, first.version))
        self.assertEqual(len(drafts.list_mine(self.con, self.cash1, "sale")), 1)
        with self.assertRaises(DraftConflict):
            drafts.save(self.con, self.cash1, kind="sale", payload={**DOC, "note": "آخر"}, request_key=one)
        other = drafts.save(self.con, self.cash2, kind="sale", payload=DOC, request_key=one)     # keys are per owner
        self.assertNotEqual(other.id, first.id)
        for bad in (None, "", "short"):
            with self.assertRaises(DraftError):
                drafts.save(self.con, self.cash1, kind="sale", payload=DOC, request_key=bad)

    def test_the_kind_needs_its_posting_right_and_the_database_keeps_owner_and_kind(self):
        with self.assertRaises(DraftError):               # a cashier cannot post purchases, so keeps no purchase drafts
            drafts.save(self.con, self.cash1, kind="purchase", payload=DOC, request_key=key())
        self.assertEqual(len(drafts.list_mine(self.con, self.admin, "purchase")), 0)
        saved = drafts.save(self.con, self.admin, kind="purchase", payload=DOC, request_key=key())
        for sql in ("UPDATE document_drafts SET kind='sale', version=version+1",
                    f"UPDATE document_drafts SET owner_id={self.cash1.id}, version=version+1",
                    "UPDATE document_drafts SET payload='{}'"):
            with self.assertRaises(sqlite3.DatabaseError):
                self.con.execute(sql)
        with self.assertRaises(DraftError):
            drafts.load(self.con, self.admin, saved.id, "sale")

    def test_bad_payloads_and_the_per_kind_limit_are_refused(self):
        for bad in (None, [], {"lines": []}, {"schema": "1"}, {"schema": 1, "x": object()}):
            with self.assertRaises(DraftError):
                drafts.save(self.con, self.cash1, kind="sale", payload=bad, request_key=key())
        with self.assertRaises(DraftError):
            drafts.save(self.con, self.cash1, kind="sale", payload={"schema": 1, "x": "ي" * drafts.MAX_PAYLOAD}, request_key=key())
        for _ in range(drafts.MAX_PER_KIND):
            drafts.save(self.con, self.cash1, kind="sale", payload=DOC, request_key=key())
        with self.assertRaises(DraftError):
            drafts.save(self.con, self.cash1, kind="sale", payload=DOC, request_key=key())

    def test_a_draft_survives_closing_and_reopening_the_database(self):
        saved = drafts.save(self.con, self.cash1, kind="sale", payload=DOC, title="باقٍ", request_key=key())
        self.con.close()
        self.con = open_main_db(self.dir / "d.db")
        self.assertEqual(drafts.load(self.con, self.cash1, saved.id, "sale").title, "باقٍ")


if __name__ == "__main__":
    unittest.main()
