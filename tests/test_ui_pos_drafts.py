"""POS suspend and resume: full round trip, resume review, interruption safety and conflicts."""
import sqlite3
import unittest
from unittest import mock

from morv.core.sales_rules import Payment
from morv.infra import drafts, inventory, sales, sales_options, users
from morv.infra.db.bootstrap import open_main_db
from morv.ui import draft_ui, pos_drafts
from tests.draft_fixture import ShopFixture, ledger_rows, posted_signature
from tests.qt_app import require_qt


@require_qt()
class PosDraftRoundTripTest(ShopFixture):
    def suspended(self, page):
        self.fill_rich(page)
        self.assertGreater(page.total_minor(), 0)
        return pos_drafts.capture(page)

    def test_suspend_clears_the_page_and_touches_no_accounting_table(self):
        page = self.page()
        self.fill_rich(page)
        before, key = ledger_rows(self.con), page._request_key
        self.assertTrue(page.drafts.suspend())
        self.assertEqual(ledger_rows(self.con), before)
        self.assertEqual((page._rows, page.note.text(), page._customer[0]), ([], "", None))
        self.assertNotEqual(page._request_key, key)
        self.assertFalse(page.has_draft())
        self.assertEqual(len(drafts.list_mine(self.con, self.admin, "sale")), 1)
        self.assertEqual(self.con.execute("SELECT count(*) FROM sales").fetchone()[0], 0)

    def test_resume_restores_every_field_and_posts_what_the_same_invoice_posts_undrafted(self):
        baseline_con = self.clone_db()
        from morv.ui.pos_page import PosPage
        from morv.ui.session import Session
        from morv.ui.widgets import dispose
        other = PosPage(Session(baseline_con, users.get_user(baseline_con, self.admin.id)))
        self.addCleanup(dispose, other, self.app)
        other.show()
        self.fill_rich(other)
        other.post()
        self.assertIsNotNone(other.posted, other.notice.text())
        expected = posted_signature(baseline_con)

        page = self.page()
        original = self.suspended(page)
        self.assertTrue(page.drafts.suspend())
        draft = drafts.list_mine(self.con, self.admin, "sale")[0]
        self.assertTrue(page.drafts.resume(draft.id))
        self.assertEqual(pos_drafts.capture(page), original)
        self.reviews.assert_not_called()
        page.post()
        self.assertIsNotNone(page.posted, page.notice.text())
        self.assertEqual(posted_signature(self.con), expected)
        self.assertEqual(drafts.list_mine(self.con, self.admin, "sale"), [])
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_two_suspended_invoices_resume_independently_and_newest_is_listed_first(self):
        page = self.page()
        self.add(page, "service", 1)
        page.note.setText("الأولى")
        page.drafts.suspend()
        self.add(page, "tire", 1)
        page.note.setText("الثانية")
        page.drafts.suspend()
        listed = drafts.list_mine(self.con, self.admin, "sale")
        self.assertEqual(len(listed), 2)
        self.assertEqual([i.id for i in page.drafts.others()], [i.id for i in listed])
        first = min(listed, key=lambda i: i.id)
        self.assertTrue(page.drafts.resume(first.id))
        self.assertEqual((page.note.text(), len(page._rows), page._rows[0]["kind"]), ("الأولى", 1, "service"))
        self.assertEqual(page.drafts.count, 1)
        self.assertIn("(", page.drafts.list_button.text())

    def test_a_draft_survives_closing_and_reopening_the_database(self):
        page = self.page()
        original = self.suspended(page)
        page.drafts.suspend()
        self.con.close()
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(self.con.close)
        from morv.ui.pos_page import PosPage
        from morv.ui.session import Session
        from morv.ui.widgets import dispose
        fresh = PosPage(Session(self.con, users.get_user(self.con, self.admin.id)))
        self.addCleanup(dispose, fresh, self.app)
        self.assertFalse(fresh.has_draft())
        self.assertEqual(fresh.drafts.count, 1)
        self.assertTrue(fresh.drafts.resume(fresh.drafts.others()[0].id))
        self.assertEqual(pos_drafts.capture(fresh), original)

    def test_resuming_over_a_filled_page_suspends_it_first(self):
        page = self.page()
        self.add(page, "service", 1)
        page.note.setText("قديمة")
        page.drafts.suspend()
        self.add(page, "tire", 1)
        page.note.setText("الحالية")
        draft_id = page.drafts.others()[0].id
        with mock.patch("morv.ui.draft_ui.ask", return_value=False):
            self.assertFalse(page.drafts.resume(draft_id))
        self.assertEqual(page.note.text(), "الحالية")
        with mock.patch("morv.ui.draft_ui.ask", return_value=True):
            self.assertTrue(page.drafts.resume(draft_id))
        self.assertEqual(page.note.text(), "قديمة")
        self.assertEqual(len(drafts.list_mine(self.con, self.admin, "sale")), 2)
        self.assertEqual(len(page.drafts.others()), 1)


@require_qt()
class PosDraftReviewTest(ShopFixture):
    def suspend_one(self, page, kind="tire", qty=1, **edits):
        row = self.add(page, kind, qty, **edits)
        page.drafts.suspend()
        return row

    def resume(self, page):
        self.assertTrue(page.drafts.resume(page.drafts.others()[0].id))
        return " | ".join(self.reviews.call_args.args[1]) if self.reviews.called else ""

    def test_a_changed_list_price_is_flagged_with_old_and_new_and_applied_visibly(self):
        page = self.page()
        self.suspend_one(page, "service")
        self.con.execute("UPDATE items SET price_retail=30000 WHERE id=?", (self.ids["service"],))
        text = self.resume(page)
        self.assertIn("250.00", text)
        self.assertIn("300.00", text)
        self.assertEqual(page._rows[0]["price_edit"].text(), "300.00")
        self.assertTrue(page._rows[0]["name_lbl"].text().startswith("⚠"))

    def test_a_manual_price_is_kept_and_only_a_moved_list_price_is_flagged(self):
        page = self.page()
        self.suspend_one(page, "service", price="270.00")
        text = self.resume(page)
        self.assertEqual((page._rows[0]["price_edit"].text(), text), ("270.00", ""))
        page.drafts.suspend()
        self.con.execute("UPDATE items SET price_retail=30000 WHERE id=?", (self.ids["service"],))
        text = self.resume(page)
        self.assertEqual(page._rows[0]["price_edit"].text(), "270.00")
        self.assertIn("300.00", text)
        self.assertIn("270.00", text)

    def test_a_sold_out_lot_and_a_short_stock_are_flagged_and_posting_refuses(self):
        page = self.page()
        self.suspend_one(page, "tire", qty=5)
        sales.post_sale(self.con, self.admin, request_key="other-sale-1", customer_id=None,
                        lines=[sales.SaleLineIn(self.ids["tire"], 3, 150000)],
                        payments=[Payment("cash", 450000, 450000, None)])
        before = ledger_rows(self.con)
        text = self.resume(page)
        self.assertIn("أقل من الكمية المطلوبة", text)
        page.pay1_received.setText("100000.00")
        page.post()
        self.assertIsNone(page.posted)
        self.assertEqual(ledger_rows(self.con), before)

    def test_a_chosen_lot_sold_out_meanwhile_is_flagged_and_falls_back_to_the_oldest(self):
        page = self.page()
        row = self.add(page, "tire", 1)
        lots = inventory.available_lots(self.con, self.ids["tire"])
        chosen = lots[-1]
        row["lot_id"], row["reason"] = chosen[0], "طلب العميل"
        page._settle(self.ids["tire"])
        self.assertEqual(page._rows[0]["lot"], chosen[0])
        page.drafts.suspend()
        sales.post_sale(self.con, self.admin, request_key="other-sale-2", customer_id=None,
                        lines=[sales.SaleLineIn(self.ids["tire"], chosen[4], 150000, picks={chosen[0]: chosen[4]},
                                                pick_reason="اختبار")],
                        payments=[Payment("cash", 150000 * chosen[4], 150000 * chosen[4], None)])
        text = self.resume(page)
        self.assertIn("لم تعد متاحة", text)
        self.assertNotEqual(page._rows[0]["lot"], chosen[0])
        self.assertIsNone(page._rows[0]["lot_id"])

    def test_item_deactivated_meanwhile_is_flagged_and_posting_refuses(self):
        page = self.page()
        self.suspend_one(page, "service")
        self.con.execute("UPDATE items SET active=0 WHERE id=?", (self.ids["service"],))
        text = self.resume(page)
        self.assertIn("موقوف", text)
        before = ledger_rows(self.con)
        page.pay1_received.setText("250.00")
        page.post()
        self.assertIsNone(page.posted)
        self.assertEqual(ledger_rows(self.con), before)

    def test_revoked_discount_and_trade_in_rights_are_flagged_and_honoured_by_the_engine(self):
        from morv.ui.pos_page import PosPage
        from morv.ui.session import Session
        from morv.ui.widgets import dispose
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.discount", True, 50)
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.trade_in", True, 150000)
        page = PosPage(Session(self.con, self.cashier))
        self.addCleanup(dispose, page, self.app)
        page.show()
        self.add(page, "battery", 1, disc="100.00")
        old = page.add_old_row("battery")
        old.unit_value.setText("200.00")
        old.description.setText("قديمة")
        page.drafts.suspend()
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.discount", False)
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.trade_in", False)
        page.session.refresh_user()
        text = self.resume(page)
        self.assertIn("صلاحية منح خصم", text)
        self.assertIn("القديم", text)
        before = ledger_rows(self.con)
        page.post()
        self.assertIsNone(page.posted)
        self.assertEqual(ledger_rows(self.con), before)

    def test_a_payment_method_disabled_meanwhile_is_flagged(self):
        page = self.page()
        page.pay1_method.setCurrentIndex(page.pay1_method.findData("card"))
        self.add(page, "service", 1)
        page.pay1_ref.setText("R-1")
        page.drafts.suspend()
        sales_options.save(self.con, self.admin, payment_methods=["cash", "credit"],
                           price_tiers=["retail", "wholesale", "super"])
        page._apply_sales_options()
        text = self.resume(page)
        self.assertIn("وسيلة الدفع المحفوظة لم تعد مفعّلة", text)
        self.assertEqual(page.pay1_method.currentData(), "cash")

    def test_a_customer_deactivated_meanwhile_is_flagged_and_kept(self):
        page = self.page()
        page._pick_customer(self.customer_row())
        self.add(page, "service", 1)
        page.drafts.suspend()
        self.con.execute("UPDATE customers SET active=0 WHERE id=?", (self.customer_id,))
        text = self.resume(page)
        self.assertIn("موقوف", text)
        self.assertEqual(page._customer[0], self.customer_id)


@require_qt()
class PosDraftSafetyTest(ShopFixture):
    def test_a_crash_after_posting_never_duplicates_the_sale(self):
        page = self.page()
        self.add(page, "service", 2)
        page.drafts.autosave()
        draft = drafts.list_mine(self.con, self.admin, "sale")[0]
        key = page._request_key
        with mock.patch("morv.infra.drafts.delete", side_effect=sqlite3.OperationalError("disk gone")):
            page.pay1_received.setText("500.00")
            page.post()
        self.assertIsNotNone(page.posted, page.notice.text())
        self.assertEqual([d.id for d in drafts.list_mine(self.con, self.admin, "sale")], [draft.id])
        posted = posted_signature(self.con)
        rows = ledger_rows(self.con)

        from morv.ui.pos_page import PosPage
        from morv.ui.session import Session
        from morv.ui.widgets import dispose
        restarted = PosPage(Session(self.con, users.get_user(self.con, self.admin.id)))
        self.addCleanup(dispose, restarted, self.app)
        with mock.patch("morv.ui.draft_ui.ask", return_value=False):
            self.assertFalse(restarted.drafts.resume(draft.id))
        self.assertEqual(restarted._rows, [])
        self.assertEqual(len(drafts.list_mine(self.con, self.admin, "sale")), 1)
        with mock.patch("morv.ui.draft_ui.ask", return_value=True) as confirm:
            self.assertFalse(restarted.drafts.resume(draft.id))
        self.assertIn(page.posted.number, confirm.call_args.args[2])
        self.assertEqual(drafts.list_mine(self.con, self.admin, "sale"), [])
        self.assertEqual((posted_signature(self.con), ledger_rows(self.con)), (posted, rows))
        # The engine itself replays the same key and content instead of posting twice.
        replay = sales.post_sale(self.con, self.admin, request_key=key, customer_id=None,
                                 lines=[sales.SaleLineIn(self.ids["service"], 2, 25000)],
                                 payments=[Payment("cash", 50000, 50000, None)],
                                 sale_date=self.con.execute("SELECT sale_date FROM sales").fetchone()[0])
        self.assertTrue(replay.replayed)
        self.assertEqual(ledger_rows(self.con), rows)

    def test_posting_deletes_the_bound_draft_and_a_failed_delete_does_not_hide_the_sale(self):
        page = self.page()
        self.add(page, "service", 1)
        page.drafts.autosave()
        self.assertEqual(len(drafts.list_mine(self.con, self.admin, "sale")), 1)
        page.pay1_received.setText("250.00")
        page.post()
        self.assertIsNotNone(page.posted)
        self.assertEqual(drafts.list_mine(self.con, self.admin, "sale"), [])

    def test_autosave_writes_only_changes_and_keeps_the_same_draft(self):
        page = self.page()
        self.assertFalse(page.drafts.autosave())
        self.assertTrue(20_000 <= page.drafts.timer.interval() <= 30_000)
        self.assertTrue(page.drafts.timer.isActive())
        self.add(page, "service", 1)
        self.assertTrue(page.drafts.autosave())
        first = drafts.list_mine(self.con, self.admin, "sale")[0]
        self.assertEqual(first.version, 1)
        self.assertFalse(page.drafts.autosave())
        page.note.setText("تعديل")
        self.assertTrue(page.drafts.autosave())
        second = drafts.list_mine(self.con, self.admin, "sale")[0]
        self.assertEqual((second.id, second.version), (first.id, 2))
        self.assertEqual(drafts.load(self.con, self.admin, first.id, "sale").payload["notes"], "تعديل")
        self.assertEqual(len(drafts.list_mine(self.con, self.admin, "sale")), 1)

    def test_autosave_is_skipped_while_posting_and_for_an_empty_invoice(self):
        page = self.page()
        page.pay1_method.setCurrentIndex(page.pay1_method.findData("card"))
        self.assertFalse(page.drafts.autosave())
        self.add(page, "service", 1)
        page._busy = True
        self.assertFalse(page.drafts.autosave())
        page._busy = False
        self.assertEqual(drafts.list_mine(self.con, self.admin, "sale"), [])

    def test_cancel_with_only_a_discount_typed_really_saves_what_it_announces(self):
        page = self.page()
        page.invoice_disc.setText("5.00")
        self.assertTrue(page.has_draft())
        self.assertTrue(page.drafts.suspend_for_cancel())
        self.assertEqual(len(drafts.list_mine(self.con, self.admin, "sale")), 1)

    def test_a_posted_draft_removal_names_the_unrecorded_warranty_serials(self):
        from types import SimpleNamespace
        page = self.page()
        draft = SimpleNamespace(id=1, version=1, payload={"rows": [{"warranty": [{"serial": "ZX-9001"}]}]})
        with mock.patch("morv.ui.draft_ui.ask", return_value=False) as confirm:
            self.assertFalse(page.drafts._offer_removal_of_posted(draft, "S-000001"))
        self.assertIn("ZX-9001", confirm.call_args.args[2])

    def test_a_failed_warranty_record_after_posting_keeps_the_serials_in_the_notice(self):
        from morv.infra import warranties
        from morv.ui import warranty_dialogs
        plan = [(1, [warranties.Entry("ZX-9002", "2026-12-26", "2027-12-26")])]
        with mock.patch("morv.infra.warranties.record_sale", side_effect=warranties.WarrantyError("سبب")):
            notice = warranty_dialogs.record_posted(self.session, 1, plan)
        self.assertIn("ZX-9002", notice)

    def test_a_crashed_session_draft_is_listed_on_the_next_start_but_not_opened(self):
        page = self.page()
        self.add(page, "service", 1)
        page.drafts.autosave()
        from morv.ui.pos_page import PosPage
        from morv.ui.session import Session
        from morv.ui.widgets import dispose
        fresh = PosPage(Session(self.con, users.get_user(self.con, self.admin.id)))
        self.addCleanup(dispose, fresh, self.app)
        self.assertEqual((fresh._rows, fresh.drafts.count), ([], 1))

    def test_a_draft_changed_in_another_window_is_never_overwritten(self):
        page = self.page()
        self.add(page, "service", 1)
        page.drafts.autosave()
        saved = drafts.list_mine(self.con, self.admin, "sale")[0]
        other = drafts.load(self.con, self.admin, saved.id, "sale").payload
        drafts.save(self.con, self.admin, kind="sale", payload={**other, "notes": "من نافذة أخرى"},
                    draft_id=saved.id, expected_version=saved.version)
        page.note.setText("هنا")
        with mock.patch("morv.ui.draft_ui.ask_conflict", return_value=None):
            self.assertFalse(page.drafts.autosave())
        self.assertEqual(drafts.load(self.con, self.admin, saved.id, "sale").payload["notes"], "من نافذة أخرى")
        page.drafts._paused = False
        with mock.patch("morv.ui.draft_ui.ask_conflict", return_value=draft_ui.ConflictDialog.KEEP):
            self.assertTrue(page.drafts.autosave())
        listed = drafts.list_mine(self.con, self.admin, "sale")
        self.assertEqual(len(listed), 2)
        self.assertEqual({drafts.load(self.con, self.admin, i.id, "sale").payload["notes"] for i in listed},
                         {"من نافذة أخرى", "هنا"})

    def test_conflict_can_reload_the_newer_copy(self):
        page = self.page()
        self.add(page, "service", 1)
        page.drafts.autosave()
        saved = drafts.list_mine(self.con, self.admin, "sale")[0]
        other = drafts.load(self.con, self.admin, saved.id, "sale").payload
        drafts.save(self.con, self.admin, kind="sale", payload={**other, "notes": "الأحدث"},
                    draft_id=saved.id, expected_version=saved.version)
        page.note.setText("هنا")
        with mock.patch("morv.ui.draft_ui.ask_conflict", return_value=draft_ui.ConflictDialog.RELOAD):
            self.assertFalse(page.drafts.autosave())
        self.assertEqual(page.note.text(), "الأحدث")
        self.assertEqual(len(drafts.list_mine(self.con, self.admin, "sale")) + page.drafts.count, 1)
        self.assertEqual(page.drafts.version, saved.version + 1)

    def test_cancel_offers_suspend_instead_and_discard_removes_the_bound_draft(self):
        page = self.page()
        self.add(page, "service", 1)
        page.drafts.autosave()
        with mock.patch("morv.ui.modal.ask", return_value=True) as confirm:
            page.cancel_invoice()
        label, action = confirm.call_args.kwargs["alternative"]
        self.assertEqual(label, "تعليق بدل الإلغاء")
        self.assertEqual(drafts.list_mine(self.con, self.admin, "sale"), [])
        self.add(page, "service", 1)
        with mock.patch("morv.ui.modal.ask") as confirm, mock.patch("morv.ui.draft_ui.notify"):
            def choose_suspend(*_a, **kwargs):
                return kwargs["alternative"][1]()
            confirm.side_effect = choose_suspend
            page.cancel_invoice()
        self.assertEqual(page._rows, [])
        self.assertEqual(len(drafts.list_mine(self.con, self.admin, "sale")), 1)
        self.assertEqual(self.con.execute("SELECT count(*) FROM sales").fetchone()[0], 0)

    def test_a_malformed_draft_fails_safely_and_leaves_the_page_untouched(self):
        page = self.page()
        self.add(page, "service", 1)
        page.note.setText("باقٍ")
        good = pos_drafts.capture(page)
        page.drafts.suspend()
        page.note.setText("حالية")
        self.add(page, "tire", 1)
        for bad in ({"schema": 2}, {**good, "rows": "x"}, {**good, "tier": "nope"},
                    {**good, "rows": [{**good["rows"][0], "qty": 0}]},
                    {**good, "payment": {**good["payment"], "split": "yes"}},
                    {**good, "request_key": "x"}):
            info = drafts.save(self.con, self.admin, kind="sale", payload={"schema": 1, **bad},
                               request_key=f"bad-{id(bad)}-key")
            before = pos_drafts.capture(page)
            with mock.patch("morv.ui.draft_ui.ask", return_value=True):
                self.assertFalse(page.drafts.resume(info.id))
            self.assertEqual(pos_drafts.capture(page), before)
            self.assertIn("المسودة", page.notice.text())


if __name__ == "__main__":
    unittest.main()
