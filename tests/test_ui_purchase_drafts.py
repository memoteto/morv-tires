"""Purchase invoice suspend and resume: round trip, review, interruption safety and cancel choices."""
import sqlite3
import unittest
from unittest import mock

from morv.infra import drafts, settings, users
from morv.ui import purchase_drafts
from tests.draft_fixture import PurchaseFixture, ledger_rows, purchase_signature
from tests.qt_app import require_qt


@require_qt()
class PurchaseDraftTest(PurchaseFixture):
    def resume_first(self, drafts_flow):
        self.assertTrue(drafts_flow.resume(drafts_flow.others()[0].id))
        return " | ".join(self.reviews.call_args.args[1]) if self.reviews.called else ""

    def test_suspend_opens_a_new_empty_form_and_touches_no_accounting_table(self):
        page = self.purchases_page()
        form = page.form_page
        self.fill_purchase(form)
        before, key = ledger_rows(self.con), form._request_key
        self.assertTrue(form.drafts.suspend())
        self.assertEqual(ledger_rows(self.con), before)
        fresh = page.form_page
        self.assertIsNot(fresh, form)
        self.assertEqual((fresh._rows, fresh._supplier_id, fresh.inv_no.text()), ([], None, ""))
        self.assertNotEqual(fresh._request_key, key)
        self.assertEqual(fresh.drafts.count, 1)
        self.assertEqual(len(drafts.list_mine(self.con, self.admin, "purchase")), 1)

    def test_resume_restores_every_field_and_posts_what_the_same_invoice_posts_undrafted(self):
        baseline_con = self.clone_db()
        from morv.ui.purchases_page import PurchasesPage
        from morv.ui.session import Session
        from morv.ui.widgets import dispose
        other_page = PurchasesPage(Session(baseline_con, users.get_user(baseline_con, self.admin.id)))
        self.addCleanup(dispose, other_page, self.app)
        other_page.open_form()
        other = other_page.form_page
        self.fill_purchase(other, paid=False)
        other.post()
        self.assertIsNotNone(other.posted, other.notice.text())
        expected = purchase_signature(baseline_con)

        page = self.purchases_page()
        form = page.form_page
        self.fill_purchase(form, paid=False)
        original = purchase_drafts.capture(form)
        form.drafts.suspend()
        fresh = page.form_page
        self.assertTrue(fresh.drafts.resume(fresh.drafts.others()[0].id))
        self.assertEqual(purchase_drafts.capture(fresh), original)
        self.reviews.assert_not_called()
        fresh.post()
        self.assertIsNotNone(fresh.posted, fresh.notice.text())
        self.assertEqual(purchase_signature(self.con), expected)
        self.assertEqual(drafts.list_mine(self.con, self.admin, "purchase"), [])

    def test_payment_inputs_come_back_with_the_draft(self):
        page = self.purchases_page()
        self.fill_purchase(page.form_page)
        original = purchase_drafts.capture(page.form_page)
        self.assertEqual(original["paid"], "500.00")
        page.form_page.drafts.suspend()
        fresh = page.form_page
        fresh.drafts.resume(fresh.drafts.others()[0].id)
        self.assertEqual((fresh.paid.text(), fresh.pay_method.currentData()),
                         ("500.00", original["pay_method"]))

    def test_two_suspended_purchases_and_a_reopened_database(self):
        page = self.purchases_page()
        for note in ("الأولى", "الثانية"):
            page.form_page.notes.setText(note)
            page.form_page._pick_supplier(self.supplier.id, self.supplier.name, self.supplier.mobile)
            page.form_page.drafts.suspend()
        self.con.close()
        from morv.infra.db.bootstrap import open_main_db
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(self.con.close)
        from morv.ui.purchases_page import PurchasesPage
        from morv.ui.session import Session
        from morv.ui.widgets import dispose
        fresh_page = PurchasesPage(Session(self.con, users.get_user(self.con, self.admin.id)))
        self.addCleanup(dispose, fresh_page, self.app)
        fresh_page.open_form()
        form = fresh_page.form_page
        self.assertEqual((form.has_draft(), form.drafts.count), (False, 2))
        first = min(form.drafts.others(), key=lambda i: i.id)
        self.assertTrue(form.drafts.resume(first.id))
        self.assertEqual(form.notes.text(), "الأولى")
        self.assertEqual(form.drafts.count, 1)

    def test_item_supplier_vat_and_date_changes_are_flagged(self):
        page = self.purchases_page()
        form = page.form_page
        self.fill_purchase(form, paid=False)
        form.drafts.suspend()
        info = page.form_page.drafts.others()[0]
        payload = {**drafts.load(self.con, self.admin, info.id, "purchase").payload,
                   "received_date": "2026-01-02"}
        drafts.save(self.con, self.admin, kind="purchase", payload=payload, draft_id=info.id,
                    expected_version=info.version)
        self.con.execute("UPDATE items SET active=0 WHERE id=?", (self.ids["battery"],))
        self.con.execute("UPDATE suppliers SET active=0 WHERE id=?", (self.supplier.id,))
        settings.put(self.con, "tax.enabled", "1")
        page.open_form()
        text = self.resume_first(page.form_page.drafts)
        self.assertIn("موقوف", text)
        self.assertIn("المورد", text)
        self.assertIn("ضريبة", text)
        self.assertIn("تاريخ الاستلام", text)
        self.assertIn("2026-01-02", page.form_page.recv_date.toolTip())
        self.assertIn(page.form_page._received_date, page.form_page.recv_date.text())
        self.assertTrue(any(r["name_lbl"].text().startswith("⚠") for r in page.form_page._rows))
        before = ledger_rows(self.con)
        page.form_page.post()
        self.assertIsNone(page.form_page.posted)
        self.assertEqual(ledger_rows(self.con), before)

    def test_a_crash_after_posting_never_duplicates_the_invoice(self):
        page = self.purchases_page()
        form = page.form_page
        self.fill_purchase(form, paid=False)
        form.drafts.autosave()
        draft = drafts.list_mine(self.con, self.admin, "purchase")[0]
        with mock.patch("morv.infra.drafts.delete", side_effect=sqlite3.OperationalError("disk gone")):
            form.post()
        self.assertIsNotNone(form.posted)
        self.assertEqual(len(drafts.list_mine(self.con, self.admin, "purchase")), 1)
        rows, signature = ledger_rows(self.con), purchase_signature(self.con)
        page.open_form()
        fresh = page.form_page
        with mock.patch("morv.ui.draft_ui.ask", return_value=True) as confirm:
            self.assertFalse(fresh.drafts.resume(draft.id))
        self.assertIn(form.posted.number, confirm.call_args.args[2])
        self.assertEqual((fresh._rows, drafts.list_mine(self.con, self.admin, "purchase")), ([], []))
        self.assertEqual((ledger_rows(self.con), purchase_signature(self.con)), (rows, signature))

    def test_autosave_writes_only_changes_into_the_same_draft(self):
        page = self.purchases_page()
        form = page.form_page
        self.assertFalse(form.drafts.autosave())
        self.fill_purchase(form)
        self.assertTrue(form.drafts.autosave())
        self.assertFalse(form.drafts.autosave())
        form.notes.setText("تعديل")
        self.assertTrue(form.drafts.autosave())
        listed = drafts.list_mine(self.con, self.admin, "purchase")
        self.assertEqual([(i.id, i.version) for i in listed], [(form.drafts.id, 2)])

    def test_posting_deletes_the_autosaved_draft(self):
        page = self.purchases_page()
        form = page.form_page
        self.fill_purchase(form, paid=False)
        form.drafts.autosave()
        form.post()
        self.assertIsNotNone(form.posted)
        self.assertEqual(drafts.list_mine(self.con, self.admin, "purchase"), [])

    def test_a_posted_purchase_form_is_never_autosaved_as_a_draft_again(self):
        page = self.purchases_page()
        form = page.form_page
        self.fill_purchase(form, paid=False)
        form.post()
        self.assertIsNotNone(form.posted)
        self.assertFalse(form.drafts.autosave())
        self.assertEqual(drafts.list_mine(self.con, self.admin, "purchase"), [])

    def test_going_back_offers_suspend_and_discard_drops_the_draft(self):
        page = self.purchases_page()
        form = page.form_page
        self.fill_purchase(form, paid=False)
        form.drafts.autosave()
        with mock.patch("morv.ui.modal.ask", return_value=True) as confirm:
            page.back_to_list()
        self.assertEqual(confirm.call_args.kwargs["alternative"][0], "تعليق بدل الإلغاء")
        self.assertEqual(drafts.list_mine(self.con, self.admin, "purchase"), [])
        page.open_form()
        self.fill_purchase(page.form_page, paid=False)
        with mock.patch("morv.ui.modal.ask") as confirm, mock.patch("morv.ui.draft_ui.notify"):
            confirm.side_effect = lambda *_a, **kw: kw["alternative"][1]()
            page.back_to_list()
        self.assertEqual(len(drafts.list_mine(self.con, self.admin, "purchase")), 1)
        self.assertEqual(self.con.execute("SELECT count(*) FROM purchase_invoices").fetchone()[0], 2)

    def test_a_malformed_purchase_draft_fails_safely(self):
        page = self.purchases_page()
        form = page.form_page
        self.fill_purchase(form, paid=False)
        good = purchase_drafts.capture(form)
        for bad in ({**good, "rows": [{**good["rows"][0], "qty": "x"}]}, {**good, "freight_basis": "nope"},
                    {**good, "invoice_date": "31/12/2026"}, {**good, "vat": []}, {"schema": 1}):
            info = drafts.save(self.con, self.admin, kind="purchase", payload={"schema": 1, **bad},
                               request_key=f"bad-{id(bad)}-key")
            before = purchase_drafts.capture(form)
            with mock.patch("morv.ui.draft_ui.ask", return_value=True):
                self.assertFalse(form.drafts.resume(info.id))
            self.assertEqual(purchase_drafts.capture(page.form_page), before)
            self.assertIs(page.form_page, form)
            self.assertIn("المسودة", form.notice.text())


if __name__ == "__main__":
    unittest.main()
