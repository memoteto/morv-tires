"""Regression tests for the independent engineering review of the smart reorder list (PR 497)."""
from datetime import date, timedelta
from fractions import Fraction
from unittest.mock import patch

from morv.core.rfq import Discount, QuoteLine, QuoteTerms, RequestLine
from morv.infra import items, reorder_list, reorder_settings, rfq, supplier_offers, users
from morv.infra import purchase_requests as requests
from morv.infra.db.connection import open_db
from tests.qt_app import own_widget, require_qt, wait_until
from tests.reorder_ui_base import SmartUiBase

ADVISORY_TABLES = ("journal_entries", "journal_lines", "stock_lots", "stock_movements", "cost_layers",
                   "purchase_invoices", "purchase_lines", "sales", "sale_lines", "purchase_requests",
                   "purchase_request_lines", "rfq_requests", "rfq_awards", "comparison_cycles", "comparison_offers",
                   "supplier_quotes", "supplier_quote_revisions")


@require_qt()
class AuditFixesUiTest(SmartUiBase):
    def snapshot(self):
        return {t: self.con.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in ADVISORY_TABLES}

    def quote(self, supplier, key, lines, *, terms=None, request_revision=None, reference="Q"):
        today = date.today()
        return rfq.save_quote(self.con, self.admin, request_key=key, rfq_revision_id=request_revision,
                              supplier_id=supplier, reference=reference, issued=today.isoformat(),
                              expires=(today + timedelta(days=10)).isoformat(),
                              terms=terms or QuoteTerms(price_mode="none", lead_days=3), lines=tuple(lines))

    @staticmethod
    def line(item, price, qty=100, **extra):
        return QuoteLine(None, f"lot-{item}-{price}", qty, price, offered_item_id=item, conformity="match", **extra)

    def settle(self, window):
        self.assertTrue(wait_until(lambda: window.data is not None and window.ready_serial == window.serial))
        return window

    def advisory(self, found, basket, stockout, parent=None):
        from morv.ui.rfq_decision import DecisionDialog
        window = own_widget(self, DecisionDialog(self.session, found, parent, advisory=True,
                                                 reference_date=date.today().isoformat(), basket=basket,
                                                 stockout_days=stockout))
        window.show()
        return self.settle(window)

    # ---- 1. the timing follows the plan's real picks -------------------------------------------------------------

    def test_timing_judges_each_offer_only_on_the_items_the_plan_buys_from_it(self):
        slow = self.supplier("مورد بعيد")
        near = self.supplier("مورد قريب")
        self.quote(slow, "aud-timing-0001", [self.line(self.b, 1000), self.line(self.c, 99000)],
                   terms=QuoteTerms(price_mode="none", lead_days=14))
        self.quote(near, "aud-timing-0002", [self.line(self.c, 95000)], terms=QuoteTerms(price_mode="none", lead_days=2))
        found, _ = supplier_offers.comparison_offers(self.con, self.admin, [self.b, self.c])
        window = self.advisory(found, [dict(id=self.b, name="B", qty=8), dict(id=self.c, name="C", qty=40)],
                               {self.b: None, self.c: Fraction(10, 3)})
        rows = window.plan_offer_items(window.plan)
        names = {window.data.offers[i].name.split(" · ")[0]: items_ for i, items_ in rows.items()}
        self.assertEqual(names, {"مورد بعيد": {self.b: 8}, "مورد قريب": {self.c: 40}})     # a split plan
        self.assertEqual(len(window.timing_info), 1)                 # item C arrives in time from the near supplier
        self.assertIn("مورد قريب", window.timing_info[0])
        text = "\n".join(window.timing_warnings)                     # the slow offer is not charged for item C, and
        self.assertNotIn("بعد النفاد", text)                          # item B has no data: no confirmed verdict
        self.assertRegex(text, "مورد بعيد.*لا توجد بيانات نفاد موثوقة")

    def test_a_split_plan_with_one_late_supplier_is_flagged_for_that_supplier_only(self):
        slow = self.supplier("مورد بطيء")
        near = self.supplier("مورد سريع")
        self.quote(slow, "aud-timing-0003", [self.line(self.c, 90000)], terms=QuoteTerms(price_mode="none", lead_days=14))
        self.quote(near, "aud-timing-0004", [self.line(self.b, 90000)], terms=QuoteTerms(price_mode="none", lead_days=2))
        found, _ = supplier_offers.comparison_offers(self.con, self.admin, [self.b, self.c])
        window = self.advisory(found, [dict(id=self.b, name="B", qty=8), dict(id=self.c, name="C", qty=40)],
                               {self.b: Fraction(30), self.c: Fraction(10, 3)})
        text = "\n".join(window.timing_warnings)
        self.assertIn("مورد بطيء", text)
        self.assertNotIn("مورد سريع", text)
        self.assertTrue(any("مورد سريع" in line for line in window.timing_info))

    def test_missing_stockout_data_gives_no_confirmed_verdict(self):
        both = self.supplier("مورد كلاهما")
        self.quote(both, "aud-timing-0005", [self.line(self.b, 1000), self.line(self.c, 95000)],
                   terms=QuoteTerms(price_mode="none", lead_days=2))
        found, _ = supplier_offers.comparison_offers(self.con, self.admin, [self.b, self.c])
        window = self.advisory(found, [dict(id=self.b, name="B", qty=8), dict(id=self.c, name="C", qty=40)],
                               {self.b: None, self.c: Fraction(10, 3)})
        self.assertEqual(window.timing_info, [])                                      # not "in time"
        self.assertIn("لا توجد بيانات نفاد موثوقة لبقية الأصناف", "\n".join(window.timing_warnings))

    # ---- 2. no stale comparison results ---------------------------------------------------------------------------

    def test_a_refresh_and_a_failed_refresh_clear_the_previous_results_and_warnings(self):
        slow = self.supplier("مورد بطيء")
        self.quote(slow, "aud-clear-0001", [self.line(self.c, 90000)], terms=QuoteTerms(price_mode="none", lead_days=14))
        found, _ = supplier_offers.comparison_offers(self.con, self.admin, [self.c])
        window = self.advisory(found, [dict(id=self.c, name="C", qty=40)], {self.c: Fraction(10, 3)})
        self.assertTrue(window.timing_alert and not window.timing_warning.isHidden())
        self.assertFalse(window.result_card.isHidden())
        window.invalidate("suggestion")                                   # a refresh starts: nothing old is shown
        self.assertEqual((window.timing_notes, window.timing_alert, window.feedback), ([], False, ""))
        self.assertTrue(window.timing_warning.isHidden() and window.timing_label.isHidden())
        self.assertTrue(window.result_card.isHidden())
        self.settle(window)
        self.assertTrue(window.timing_alert)
        with patch("morv.ui.rfq_decision.rfq_comparison.load", side_effect=RuntimeError("boom")):
            window.invalidate("suggestion")
            self.assertTrue(wait_until(lambda: not window.running and "تعذر" in window.feedback))
        self.assertEqual(window.timing_notes, [])
        self.assertTrue(window.result_card.isHidden() and window.timing_warning.isHidden())
        self.assertFalse(window.advisory_proven)

    # ---- 3. cancelled requests are excluded with the reason, the rest still compare -------------------------------

    def cancelled_offer(self):
        today = date.today()
        request = rfq.save_request(self.con, self.admin, request_key="aud-cancel-req-1", issued=today.isoformat(),
                                   expires=(today + timedelta(days=9)).isoformat(),
                                   lines=(RequestLine("a", self.c, 10),), supplier_ids=(self.sup,))
        line_id = rfq.get_request(self.con, self.admin, request.request_id)["lines"][0]["id"]
        saved = rfq.save_quote(self.con, self.admin, request_key="aud-cancel-0001", rfq_revision_id=request.revision_id,
                               supplier_id=self.sup, reference="CANCELLED", issued=today.isoformat(),
                               expires=(today + timedelta(days=10)).isoformat(), terms=QuoteTerms(price_mode="none"),
                               lines=(QuoteLine(line_id, "lot-c", 100, 80000, conformity="match"),))
        rfq.cancel_request(self.con, self.admin, request_id=request.request_id, expected_revision=request.revision_id,
                           request_key="aud-cancel-req-2", reason="test")
        return saved

    def test_offers_of_cancelled_requests_are_excluded_with_a_reason_and_the_others_still_compare(self):
        from morv.ui.rfq_decision import DecisionDialog
        self.cancelled_offer()
        self.quote(self.supplier("مورد سليم"), "aud-cancel-0002", [self.line(self.c, 95000)])
        pairs = supplier_offers.offers_for_item(self.con, self.admin, self.c)
        self.assertEqual(len(pairs), 2)
        eligible, excluded = supplier_offers.comparison_offers(self.con, self.admin, [self.c])
        self.assertEqual(len(eligible), 1)
        self.assertEqual([(e.supplier, e.reason) for e in excluded], [(self.con.execute(
            "SELECT name FROM suppliers WHERE id=?", (self.sup,)).fetchone()[0], supplier_offers.CANCELLED_REQUEST)])
        dlg = self.dialog()
        dlg.view.setCurrentIndex(dlg.model.index(self.position(dlg, self.c), 1))
        seen = {}
        with patch.object(DecisionDialog, "exec", autospec=True,
                          side_effect=lambda w: seen.update(found=len(w.selection)) or 0):
            dlg.compare_offers()
        self.assertEqual(seen.get("found"), 1)                            # the eligible offer is compared
        self.assertIn(supplier_offers.CANCELLED_REQUEST, dlg.notice.text())
        window = self.advisory(eligible, [dict(id=self.c, name="C", qty=12)], {})
        self.assertEqual(len(window.data.offers), 1)

    def test_a_basket_made_only_of_cancelled_offers_says_so_and_opens_nothing(self):
        from morv.ui.rfq_decision import DecisionDialog
        self.cancelled_offer()
        dlg = self.dialog()
        with patch.object(DecisionDialog, "exec", autospec=True, return_value=0) as opened:
            dlg.compare_basket()
        opened.assert_not_called()
        self.assertIn(supplier_offers.CANCELLED_REQUEST, dlg.notice.text())

    # ---- 4. atomic supply settings --------------------------------------------------------------------------------

    def other_connection(self):
        con = open_db(self.dir / "t.db")
        self.addCleanup(con.close)
        return con

    def test_general_and_item_settings_are_saved_together_or_not_at_all(self):
        actions = ("settings.reorder", "item.reorder_settings")
        count = lambda: self.con.execute("SELECT count(*) FROM audit_log WHERE action IN (?,?)", actions).fetchone()[0]
        start = count()
        reorder_settings.save(self.con, self.admin, general_change=((10, 5), (12, 6)), item_change=(self.c, (None, None), (3, 1)))
        self.assertEqual(count() - start, 2)
        self.assertEqual(reorder_settings.general(self.con), (12, 6))
        self.assertEqual(reorder_settings.overrides(self.con)[self.c], (3, 1))

    def test_a_failure_in_the_second_part_leaves_the_first_unwritten(self):
        settings_only = self.user("setonly", perms=("settings.edit",))
        before = (reorder_settings.general(self.con), reorder_settings.overrides(self.con))
        with self.assertRaises(reorder_settings.ReorderSettingsError):          # no right to the item override
            reorder_settings.save(self.con, settings_only, general_change=((10, 5), (20, 9)),
                                  item_change=(self.c, (None, None), (3, 1)))
        with self.assertRaises(reorder_settings.ReorderSettingsError):          # bad value in the item part
            reorder_settings.save(self.con, self.admin, general_change=((10, 5), (20, 9)),
                                  item_change=(self.c, (None, None), (3.5, 1)))
        with self.assertRaises(reorder_settings.ReorderSettingsError):          # the item does not exist
            reorder_settings.save(self.con, self.admin, general_change=((10, 5), (20, 9)),
                                  item_change=(99999, (None, None), (3, 1)))
        self.assertEqual((reorder_settings.general(self.con), reorder_settings.overrides(self.con)), before)

    def test_a_value_changed_by_another_session_refuses_the_whole_save(self):
        other = self.other_connection()
        reorder_settings.set_general(other, self.admin, 20, 8)                 # another session saved meanwhile
        with self.assertRaises(reorder_settings.ReorderSettingsError):
            reorder_settings.save(self.con, self.admin, general_change=((10, 5), (12, 6)),
                                  item_change=(self.c, (None, None), (3, 1)))
        self.assertEqual(reorder_settings.general(self.con), (20, 8))           # their edit is not overwritten
        self.assertNotIn(self.c, reorder_settings.overrides(self.con))
        reorder_settings.set_item(other, self.admin, self.c, 7, 7)
        with self.assertRaises(reorder_settings.ReorderSettingsError):
            reorder_settings.save(self.con, self.admin, item_change=(self.c, (None, None), (3, 1)))
        self.assertEqual(reorder_settings.overrides(self.con)[self.c], (7, 7))

    def test_the_supply_dialog_saves_through_one_central_call_and_keeps_its_values_on_a_refusal(self):
        from morv.ui.reorder_supply_dialog import SupplyDialog
        dialog = own_widget(self, SupplyDialog(self.session, (self.c, "C-1")))
        dialog.lead.setValue(15)
        dialog.own_lead.setValue(4)
        reorder_settings.set_general(self.other_connection(), self.admin, 30, 30)       # a concurrent change
        with patch.object(reorder_settings, "save", wraps=reorder_settings.save) as save:
            dialog.save()
        self.assertEqual(save.call_count, 1)
        self.assertNotEqual(dialog.result(), dialog.DialogCode.Accepted)
        self.assertIn("جلسة أخرى", dialog.notice.text())
        self.assertEqual(reorder_settings.general(self.con), (30, 30))
        self.assertNotIn(self.c, reorder_settings.overrides(self.con))                  # no partial save

    def open_card(self):
        """The card of a small accessory (few required fields) whose minimum is 10."""
        from morv.ui.inventory_page import ItemDialog
        made = items.create(self.con, self.admin, items.Item(None, "accessory", "ACC-1", "ممسحة", brand="Bosch", price_retail=35000,
                                                              min_qty=10))
        self.card_id = made.id
        return own_widget(self, ItemDialog(self.session, items.get(self.con, made.id)))

    # ---- 5. the approved minimum is protected ---------------------------------------------------------------------

    def test_a_card_opened_before_an_approval_does_not_bring_the_old_minimum_back(self):
        card = self.open_card()
        reorder_list.approve_minimums(self.con, self.admin, [(self.card_id, 10, 25)])         # approved from the list
        card.widgets["notes"].setText("ملاحظة غير متعلقة")
        card.save()
        self.assertIsNotNone(card.saved)
        self.assertEqual(self.minimum(self.card_id), 25)                                # the approval survives
        self.assertEqual(items.get(self.con, self.card_id).notes, "ملاحظة غير متعلقة")

    def test_a_card_that_changed_the_minimum_is_refused_when_it_changed_elsewhere(self):
        card = self.open_card()
        reorder_list.approve_minimums(self.con, self.admin, [(self.card_id, 10, 25)])
        card.widgets["min_qty"].setValue(12)
        card.save()
        self.assertIsNone(card.saved)
        self.assertEqual(self.minimum(self.card_id), 25)
        self.assertIn("جلسة أخرى", card.notice.text())

    def test_one_maximum_for_the_engine_the_card_and_the_approval(self):
        from morv.ui.inventory_page import ItemDialog
        top = items.MAX_MIN_QTY
        card = own_widget(self, ItemDialog(self.session, items.get(self.con, self.c)))
        self.assertEqual(card.widgets["min_qty"].maximum(), top)
        it = items.get(self.con, self.c)
        it.min_qty = top + 1
        with self.assertRaises(items.ItemError):
            items.update(self.con, self.admin, it)
        with self.assertRaises(reorder_list.MinimumChangeError):
            reorder_list.approve_minimums(self.con, self.admin, [(self.c, 10, top + 1)])
        reorder_list.approve_minimums(self.con, self.admin, [(self.c, 10, top)])
        self.assertEqual(self.minimum(self.c), top)

    def test_a_suggestion_above_the_maximum_is_refused_loudly_never_lowered_silently(self):
        dlg = self.dialog()
        suggested = dlg.model.suggested_changes()
        self.assertTrue(suggested)
        with patch.object(items, "MAX_MIN_QTY", 5), patch.object(dlg, "confirm", return_value=True) as ask:
            dlg.approve_minimums()
        ask.assert_not_called()
        self.assertIn("يتجاوز الأقصى", dlg.notice.text())
        self.assertEqual((self.minimum(self.b), self.minimum(self.c)), (30, 10))

    # ---- 6. stale data and honest messages --------------------------------------------------------------------------

    def test_a_minimum_changed_in_another_session_makes_the_list_stale_for_every_action(self):
        from morv.ui.rfq_decision import DecisionDialog
        self.quote(self.supplier("مورد"), "aud-stale-0001", [self.line(self.c, 95000)])
        actions = {"approve": lambda d: d.approve_minimums(), "compare": lambda d: d.compare_offers(),
                   "basket": lambda d: d.compare_basket(), "create": lambda d: d.create_request()}
        for name, action in actions.items():
            with self.subTest(name):
                dlg = self.dialog()                                         # a fresh list per action
                dlg.view.setCurrentIndex(dlg.model.index(self.position(dlg, self.c), 1))
                self.con.execute("UPDATE items SET min_qty=min_qty+1 WHERE id=?", (self.c,))
                self.assertFalse(dlg.stale)                                 # nothing noticed it yet
                opened, run = self.request_run(lambda d: d.save())
                with patch.object(dlg, "confirm", return_value=True) as ask, run, \
                        patch.object(DecisionDialog, "exec", autospec=True, return_value=0) as compared:
                    action(dlg)
                ask.assert_not_called()
                compared.assert_not_called()
                self.assertEqual(opened, [])
                self.assertTrue(dlg.stale)
                self.assertIn("جلسة أخرى", dlg.notice.text())
                self.assertFalse(dlg.create_btn.isEnabled() or dlg.approve_btn.isEnabled() or dlg.compare_btn.isEnabled())
                self.assertTrue(dlg.reload_keep_edits())                    # refreshing makes it usable again
                self.assertFalse(dlg.stale)
        self.assertEqual(self.con.execute("SELECT count(*) FROM purchase_requests").fetchone()[0], 0)

    def test_a_supply_setting_changed_in_another_session_also_makes_the_list_stale(self):
        dlg = self.dialog()
        reorder_settings.set_general(self.other_connection(), self.admin, 40, 9)
        self.assertFalse(dlg.check_current())
        self.assertTrue(dlg.stale)

    def test_a_successful_approval_shows_success_and_no_failure_wording(self):
        dlg = self.dialog()
        with patch.object(dlg, "confirm", return_value=True):
            dlg.approve_minimums()
        self.assertIn("تم اعتماد حد الطلب", dlg.notice.text())
        self.assertNotIn("تعذر", dlg.notice.text())
        self.assertFalse(dlg.stale)
        self.assertEqual(self.minimum(self.c), 23)

    def test_a_failed_refresh_after_an_approval_keeps_the_success_and_shows_the_real_reason(self):
        failing = self.dialog()
        with patch.object(failing, "confirm", return_value=True), \
                patch.object(reorder_list, "build", side_effect=reorder_list.ReorderListError("سبب الفشل الحقيقي")):
            failing.approve_minimums()
        self.assertIn("تم اعتماد حد الطلب", failing.notice.text())
        self.assertIn("سبب الفشل الحقيقي", failing.notice.text())
        self.assertTrue(failing.stale)

    # ---- 7. no silent loss of a chosen item ---------------------------------------------------------------------------

    def test_an_item_made_inactive_before_the_request_dialog_is_named_and_the_dialog_does_not_open(self):
        from morv.ui import reorder_list_dialog as ui
        dlg = self.dialog()
        dlg.model.setData(dlg.model.index(self.position(dlg, self.c), ui.C_QTY), 31)
        self.con.execute("UPDATE items SET active=0 WHERE id=?", (self.c,))
        opened, run = self.request_run(lambda d: None)
        with run:
            dlg.create_request()
        self.assertEqual(opened, [])
        self.assertIn("C-1", dlg.notice.text())
        self.assertIn("غير نشط", dlg.notice.text())
        self.assertEqual(dlg.parked[self.c][:2], ("C-1", 31))                         # the typed quantity is kept
        self.assertEqual(self.con.execute("SELECT count(*) FROM purchase_requests").fetchone()[0], 0)

    def test_the_request_dialog_blocks_saving_when_a_preset_item_vanished(self):
        from morv.ui.purchase_request_dialog import Preset, PurchaseRequestDialog
        self.con.execute("UPDATE items SET active=0 WHERE id=?", (self.c,))
        dialog = own_widget(self, PurchaseRequestDialog(self.session, preset=Preset(
            ((self.b, 5), (self.c, 7)), "", ((self.b, "B-1"), (self.c, "C-1")))))
        self.assertEqual(dialog.skipped, [self.c])
        self.assertIn("C-1", dialog.notice.text())
        self.assertFalse(dialog.save_btn.isEnabled())

    # ---- 8. edits come back from a cancelled request dialog -----------------------------------------------------------

    def cancel_with(self, dlg, change):
        opened, run = self.request_run(change)
        with run:
            dlg.create_request()
        return opened[0]

    def test_a_quantity_edited_and_unticked_in_the_request_dialog_returns_unticked_with_its_quantity(self):
        from morv.ui import reorder_list_dialog as ui
        dlg = self.dialog()

        def change(d):
            row = next(i for i, r in enumerate(d.model.rows) if r[0] == self.c)
            d.model.setData(d.model.index(row, d.model.QTY), 44)
            d.model.checked_ids.discard(self.c)
        self.cancel_with(dlg, change)
        row = self.rows(dlg)[self.c]
        self.assertEqual(row[ui.R_QTY], 44)
        self.assertNotIn(self.c, dlg.model.checked_ids)
        self.assertIn(self.c, dlg.model.edited_ids)

    def test_an_item_removed_in_the_request_dialog_is_unticked_in_the_list(self):
        dlg = self.dialog()
        self.assertIn(self.b, dlg.model.checked_ids)

        def change(d):
            d.model.rows = [r for r in d.model.rows if r[0] != self.b]
            d.model.checked_ids.discard(self.b)
        self.cancel_with(dlg, change)
        self.assertNotIn(self.b, dlg.model.checked_ids)
        self.assertIn(self.c, dlg.model.checked_ids)

    def test_a_quantity_typed_for_an_item_that_had_none_returns_to_the_list(self):
        from morv.ui import reorder_list_dialog as ui
        dlg = self.dialog()
        position = self.position(dlg, self.b)
        dlg.model.rows[position] = (*dlg.model.rows[position][:ui.R_QTY], 0, *dlg.model.rows[position][ui.R_QTY + 1:])
        dlg.model.checked_ids.discard(self.b)
        dlg.model.checked_ids.add(self.c)

        def change(d):
            row = next(i for i, r in enumerate(d.model.rows) if r[0] == self.b)
            d.model.setData(d.model.index(row, d.model.QTY), 9)
        self.cancel_with(dlg, change)
        self.assertEqual(self.rows(dlg)[self.b][ui.R_QTY], 9)
        self.assertNotIn(self.b, dlg.model.checked_ids)                                 # the tick is independent

    def test_untouched_rows_keep_their_list_quantity_when_a_request_dialog_is_cancelled(self):
        from morv.ui import reorder_list_dialog as ui
        dlg = self.dialog()
        dlg.model.setData(dlg.model.index(self.position(dlg, self.b), ui.C_QTY), 25)       # typed, then unticked
        dlg.model.checked_ids.discard(self.b)
        before = self.rows(dlg)[self.b][ui.R_QTY]
        self.cancel_with(dlg, lambda d: None)                                               # only C was sent
        self.assertEqual(self.rows(dlg)[self.b][ui.R_QTY], before)
        self.assertNotIn(self.b, dlg.model.checked_ids)

    def test_the_supplier_filter_is_never_a_stray_window_when_the_offers_right_arrives_later(self):
        user = self.user("later", perms=("purchases.requests.view",))
        from morv.ui.session import Session
        dlg = self.dialog(Session(self.con, user))
        self.assertFalse(dlg.offers_visible)
        self.assertFalse(dlg.supplier_filter.isWindow())
        for right in ("purchases.rfq.view", "items.cost_view", "purchases.post"):
            users.set_permission(self.con, self.admin, user.id, right, True)
        dlg.reload()
        self.assertFalse(dlg.supplier_filter.isWindow())

    def test_a_revoked_approval_right_is_found_before_the_confirmation_is_asked(self):
        user = self.user("approver", role="manager", perms=("purchases.requests.view", "items.manage"))
        from morv.ui.session import Session
        dlg = self.dialog(Session(self.con, user))
        if not dlg.can_approve:
            self.skipTest("fixture user cannot approve on this build")
        with patch.object(users, "is_active_manager", return_value=False), \
                patch.object(dlg, "confirm", return_value=True) as ask:
            dlg.approve_minimums()
        ask.assert_not_called()

    # ---- 9. earlier requests are re-read before saving ----------------------------------------------------------------

    def test_a_request_saved_after_the_dialog_opened_is_warned_about_before_saving(self):
        from morv.ui.purchase_request_dialog import Preset, PurchaseRequestDialog
        dialog = own_widget(self, PurchaseRequestDialog(self.session, preset=Preset(((self.c, 7),), "")))
        self.assertTrue(dialog.earlier.isHidden())
        requests.save(self.other_connection(), self.admin, request_key="aud-earlier-0001", day=date.today().isoformat(),
                      lines=((self.c, 3),), supplier_id=self.sup)
        dialog.save()
        self.assertIsNone(dialog.saved)                                             # first click: warn, do not save
        self.assertFalse(dialog.earlier.isHidden())
        self.assertIn("مدرجة في طلبات شراء سابقة", dialog.earlier.text())
        dialog.save()
        self.assertIsNotNone(dialog.saved)                                          # advisory: the second click saves
        self.assertEqual(self.con.execute("SELECT count(*) FROM purchase_requests").fetchone()[0], 2)

    def test_a_failed_lookup_is_shown_as_not_verified_never_as_no_earlier_requests(self):
        from morv.ui.purchase_request_dialog import Preset, PurchaseRequestDialog
        with patch.object(requests, "earlier_requests", side_effect=requests.RequestError("خطأ")):
            dialog = own_widget(self, PurchaseRequestDialog(self.session, preset=Preset(((self.c, 7),), "")))
            self.assertFalse(dialog.earlier.isHidden())
            self.assertIn("تعذر التحقق", dialog.earlier.text())
            self.assertNotIn("مدرجة في طلبات شراء سابقة، وتنفيذها", dialog.earlier.text().split("\n")[1])
        ok = own_widget(self, PurchaseRequestDialog(self.session, preset=Preset(((self.c, 7),), "")))
        self.assertTrue(ok.earlier.isHidden())
        with patch.object(requests, "earlier_requests", side_effect=requests.RequestError("خطأ")):
            ok.save()                                                              # the re-read fails this time
            self.assertIsNone(ok.saved)
            self.assertIn("تعذر التحقق", ok.earlier.text())
            ok.save()
        self.assertIsNotNone(ok.saved)                                             # still advisory: never blocks

    # ---- 10. permissions are re-read while the window is open -------------------------------------------------------

    def test_a_right_lost_while_open_takes_effect_on_the_next_refresh_and_action(self):
        from morv.ui import reorder_list_dialog as ui
        self.quote(self.supplier("مورد"), "aud-perm-0001", [self.line(self.c, 95000)])
        user = self.user("clerk2", perms=("purchases.requests.view", "purchases.requests.manage", "purchases.rfq.view",
                                           "purchases.post", "items.cost_view"))
        from morv.ui.session import Session
        dlg = self.dialog(Session(self.con, user))
        if not dlg.offers_visible:
            self.skipTest("the cost viewer fixture needs the offers right on this build")
        dlg.view.setCurrentIndex(dlg.model.index(self.position(dlg, self.c), 1))
        dlg.show_detail()
        self.assertIn("العروض السارية", dlg.detail.text())
        users.set_permission(self.con, self.admin, user.id, "purchases.post", False)
        users.set_permission(self.con, self.admin, user.id, "items.cost_view", False)
        dlg.show_detail()
        self.assertNotIn("العروض السارية", dlg.detail.text())
        self.assertNotIn("آخر شراء", dlg.detail.text())
        self.assertTrue(dlg.reload_keep_edits())
        self.assertFalse(dlg.model.index(self.position(dlg, self.c), ui.C_OFFER).data(Qt_tooltip()))
        self.assertFalse(dlg.offers_visible)
        self.assertTrue(dlg.compare_btn.isHidden() and dlg.basket_btn.isHidden())
        self.assertTrue(all(r[ui.R_SOURCE].offers == () for r in dlg.model.rows))
        users.set_permission(self.con, self.admin, user.id, "purchases.requests.manage", False)
        opened, run = self.request_run(lambda d: d.save())
        with run:
            dlg.create_request()
        self.assertEqual(opened, [])
        self.assertTrue(dlg.create_btn.isHidden())

    def test_losing_the_view_right_empties_the_list_and_blocks_every_action(self):
        user = self.user("clerk3", perms=("purchases.requests.view", "purchases.requests.manage"))
        from morv.ui.session import Session
        dlg = self.dialog(Session(self.con, user))
        self.assertTrue(dlg.model.rows)
        users.set_permission(self.con, self.admin, user.id, "purchases.requests.view", False)
        users.set_permission(self.con, self.admin, user.id, "purchases.requests.manage", False)
        self.assertFalse(dlg.reload())
        self.assertEqual(dlg.model.rows, [])
        self.assertTrue(dlg.stale)
        self.assertIn("لم تعد تملك", dlg.notice.text())

    # ---- the numbers of a multi-supplier basket, and nothing written ----------------------------------------------------

    def test_a_multi_supplier_basket_is_priced_with_discount_tax_freight_quantity_and_timing(self):
        from morv.ui import reorder_list_dialog as ui
        from morv.ui.rfq_decision import DecisionDialog
        one, two = self.supplier("مورد الإطارات"), self.supplier("مورد المخزون")
        self.quote(one, "aud-basket-0001", [self.line(self.c, 90000, qty=100, tax_rate_bp=1400, deductible=True)],
                   terms=QuoteTerms(price_mode="exclusive", lead_days=14, invoice_discount=Discount("percent", 500),
                                    freight_amount=20000))
        self.quote(two, "aud-basket-0002", [self.line(self.b, 99000, qty=100)],
                   terms=QuoteTerms(price_mode="none", lead_days=2))
        dlg = self.dialog()
        dlg.model.setData(dlg.model.index(self.position(dlg, self.c), ui.C_QTY), 40)
        dlg.model.setData(dlg.model.index(self.position(dlg, self.b), ui.C_QTY), 8)
        before = self.snapshot()
        holder = {}

        def run(window):
            window.show()
            holder["w"] = self.settle(window)
            return 0
        with patch.object(DecisionDialog, "exec", autospec=True, side_effect=run):
            dlg.compare_basket()
        window = holder["w"]
        plan = window.plan
        self.assertTrue(plan.complete)
        # Supplier one: 40 x 900.00 = 3,600,000; 5% invoice discount 180,000 -> 3,420,000 before tax;
        # 14% tax 478,800 (deductible); freight 20,000 untaxed. Supplier two: 8 x 990.00 = 792,000 flat.
        self.assertEqual(plan.payable, 3_420_000 + 478_800 + 20_000 + 792_000)
        self.assertEqual(plan.economic, 3_420_000 + 20_000 + 792_000)
        self.assertEqual(sorted((p.qty for p in plan.picks)), [8, 40])
        self.assertEqual(plan.shortfalls, ())
        self.assertEqual(sorted(window.plan_offer_items(plan).values(), key=lambda d: sorted(d)),
                         sorted([{self.c: 40}, {self.b: 8}], key=lambda d: sorted(d)))
        late = "\n".join(window.timing_warnings)                      # C runs out in 3.33 days, supplier one needs 14
        self.assertIn("مورد الإطارات", late)
        self.assertNotRegex(late, "مورد المخزون.*بعد النفاد")        # B has no trusted stock-out date: no verdict at all
        self.assertRegex(late, "مورد المخزون.*لا توجد بيانات نفاد موثوقة")
        self.assertEqual(self.snapshot(), before)

    def test_advisory_use_writes_nothing_to_stock_costs_journal_requests_awards_or_comparisons(self):
        from morv.ui.rfq_decision import DecisionDialog
        self.quote(self.supplier("مورد"), "aud-nowrite-0001", [self.line(self.c, 95000), self.line(self.b, 99000)])
        dlg = self.dialog()
        before = self.snapshot()
        with patch.object(DecisionDialog, "exec", autospec=True, side_effect=lambda w: self.settle(w) and 0):
            dlg.compare_offers()
            dlg.compare_basket()
        dlg.reload_keep_edits()
        dlg.check_current()
        self.assertEqual(self.snapshot(), before)


def Qt_tooltip():
    from PySide6.QtCore import Qt
    return Qt.ItemDataRole.ToolTipRole
