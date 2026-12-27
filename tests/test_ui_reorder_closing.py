"""Closing regressions of PR 497: approval against changed settings, earlier requests, period change, freshness."""
from datetime import date
from unittest.mock import patch

from morv.infra import purchase_requests as requests
from morv.infra import reorder_list, reorder_settings
from morv.infra.db.connection import open_db
from tests.qt_app import require_qt
from tests.reorder_ui_base import SmartUiBase


@require_qt()
class ClosingTest(SmartUiBase):
    def other(self):
        con = open_db(self.dir / "t.db")
        self.addCleanup(con.close)
        return con

    def mins(self):
        return {i: self.minimum(i) for i in (self.b, self.c)}

    # ---- 1. approval re-verifies the planning settings inside its own transaction -------------------------------

    def test_the_central_approval_refuses_when_the_settings_changed_after_the_list_was_computed(self):
        signature = reorder_list.settings_signature(self.con)
        reorder_settings.set_general(self.other(), self.admin, 20, 8)
        before = self.mins()
        with self.assertRaises(reorder_list.StaleListError):
            reorder_list.approve_minimums(self.con, self.admin, [(self.b, 30, 31), (self.c, 10, 11)], settings=signature)
        self.assertEqual(self.mins(), before)                                    # nothing was written, not even one item
        self.assertEqual(reorder_list.approve_minimums(self.con, self.admin, [(self.c, 10, 11)],
                                                       settings=reorder_list.settings_signature(self.con)), 1)

    def test_a_setting_saved_while_the_manager_confirms_refuses_the_batch_and_refreshes_without_saving(self):
        dlg = self.dialog()
        old = dlg.settings
        before, tables = self.mins(), self.snapshot()
        other = self.other()

        def confirm(*_args):
            reorder_settings.set_item(other, self.admin, self.c, 3, 1)           # another session, mid-confirmation
            return True
        with patch.object(dlg, "confirm", side_effect=confirm):
            dlg.approve_minimums()
        self.assertEqual(self.mins(), before)
        self.assertEqual(self.snapshot(), tables)
        self.assertIn("تغيّرت إعدادات التخطيط", dlg.notice.text())
        self.assertIn("ولم يُحفظ شيء", dlg.notice.text())
        self.assertFalse(dlg.stale)
        self.assertNotEqual(dlg.settings, old)                                   # the list now rests on the new settings
        self.assertEqual(dlg.settings, reorder_list.settings_signature(self.con))

    def test_a_refresh_that_fails_after_the_refusal_leaves_the_list_stale_with_the_real_reason(self):
        dlg = self.dialog()
        other = self.other()

        def confirm(*_args):
            reorder_settings.set_general(other, self.admin, 25, 9)
            return True
        with patch.object(dlg, "confirm", side_effect=confirm), \
                patch.object(reorder_list, "build", side_effect=reorder_list.ReorderListError("سبب الفشل")):
            dlg.approve_minimums()
        self.assertTrue(dlg.stale)
        self.assertIn("سبب الفشل", dlg.notice.text())
        self.assertEqual(self.mins(), {self.b: 30, self.c: 10})

    # ---- 2. the earlier-requests warning compares the whole latest revision -----------------------------------------

    def preset_dialog(self):
        from morv.ui.purchase_request_dialog import Preset, PurchaseRequestDialog
        from tests.qt_app import own_widget
        return own_widget(self, PurchaseRequestDialog(self.session, preset=Preset(((self.c, 7),), "")))

    def earlier(self, by_con, key, qty, supplier=None, request=None):
        saved = requests.save(by_con, self.admin, request_key=key, day=date.today().isoformat(), lines=((self.c, qty),),
                              supplier_id=supplier or self.sup, request_id=request.id if request else None,
                              expected_revision=request.revision_id if request else None)
        return requests.get(by_con, self.admin, getattr(saved, "id", saved))

    def test_a_changed_quantity_on_the_same_earlier_request_redraws_the_warning_before_saving(self):
        first = self.earlier(self.con, "close-earlier-0001", 3)
        dialog = self.preset_dialog()
        self.assertIn("3", dialog.earlier.text())
        self.earlier(self.other(), "close-earlier-0002", 9, request=first)       # same request number, new quantity
        dialog.save()
        self.assertIsNone(dialog.saved)                                          # blocked once, never silently saved
        self.assertIn("9", dialog.earlier.text())
        dialog.save()
        self.assertIsNotNone(dialog.saved)                                       # advisory: the second click saves

    def test_a_changed_supplier_or_date_on_the_same_earlier_request_is_also_a_change(self):
        other_supplier = self.supplier("مورد آخر")
        first = self.earlier(self.con, "close-earlier-0003", 3)
        dialog = self.preset_dialog()
        shown = dialog.earlier_key([self.c])
        self.earlier(self.other(), "close-earlier-0004", 3, supplier=other_supplier, request=first)
        dialog.save()
        self.assertIsNone(dialog.saved)
        self.assertNotEqual(dialog.earlier_key([self.c]), shown)

    def test_an_unchanged_earlier_request_does_not_block_the_save(self):
        self.earlier(self.con, "close-earlier-0005", 3)
        dialog = self.preset_dialog()
        dialog.save()
        self.assertIsNotNone(dialog.saved)

    # ---- 3. a failed recalculation never brings the cancelled edits back --------------------------------------------

    def edit_two(self, dlg):
        from morv.ui import reorder_list_dialog as ui
        dlg.model.setData(dlg.model.index(self.position(dlg, self.c), ui.C_QTY), 77)
        dlg.model.checked_ids.discard(self.b)
        self.assertTrue(dlg.model.has_edits())

    def test_edits_the_user_agreed_to_drop_do_not_return_after_a_failed_then_successful_retry(self):
        from morv.ui import reorder_list_dialog as ui
        dlg = self.dialog()
        self.edit_two(dlg)
        with patch.object(dlg, "confirm", return_value=True), \
                patch.object(reorder_list, "build", side_effect=reorder_list.ReorderListError("فشل الحساب")):
            dlg.period.setCurrentIndex(1 if dlg.period.currentIndex() == 0 else 0)
        self.assertTrue(dlg.stale)
        self.assertFalse(dlg.model.has_edits())                                  # dropped at once, not kept for later
        self.assertNotEqual(self.rows(dlg)[self.c][ui.R_QTY], 77)
        self.assertTrue(dlg.reload_keep_edits())                                 # the successful retry
        row = self.rows(dlg)[self.c]
        self.assertEqual(row[ui.R_QTY], row[ui.R_SOURCE].qty if row[ui.R_SOURCE].qty is not None
                         else row[ui.R_SOURCE].suggestion.qty)                   # the calculated quantity, not 77
        self.assertIn(self.b, dlg.model.checked_ids)                             # the dropped untick did not return
        self.assertFalse(dlg.model.has_edits())
        self.assertEqual(dlg.parked, {})

    def test_declining_the_period_change_keeps_every_edit_and_the_old_period(self):
        from morv.ui import reorder_list_dialog as ui
        dlg = self.dialog()
        self.edit_two(dlg)
        period = dlg.period.currentIndex()
        with patch.object(dlg, "confirm", return_value=False):
            dlg.period.setCurrentIndex(1 if period == 0 else 0)
        self.assertEqual(dlg.period.currentIndex(), period)
        self.assertEqual(self.rows(dlg)[self.c][ui.R_QTY], 77)
        self.assertNotIn(self.b, dlg.model.checked_ids)

    # ---- 4. stock freshness is stated, and a cancel behaves like a refresh ------------------------------------------

    def test_the_list_states_when_its_stock_was_read_and_warns_once_when_the_stock_moved_on(self):
        dlg = self.dialog()
        self.assertIn("المخزون محسوب عند", dlg.summary.text())
        self.assertIn("آخر حركة مخزون", dlg.summary.text())
        self.assertTrue(dlg.check_current())
        self.assertFalse(dlg.stock_moved)
        self.sell(1, "close-fresh-sale", item=self.c)                            # stock posted after the list was read
        before = self.snapshot()
        self.assertTrue(dlg.check_current())                                     # advisory: it never blocks the decision
        self.assertTrue(dlg.stock_moved)
        self.assertIn("تغيّر المخزون بعد الحساب", dlg.summary.text())
        self.assertIn("تغيّر المخزون بعد حساب القائمة", dlg.notice.text())
        self.assertFalse(dlg.refresh_btn.isHidden())
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(dlg.reload_keep_edits())
        self.assertFalse(dlg.stock_moved)
        self.assertNotIn("تغيّر المخزون بعد الحساب", dlg.summary.text())

    def test_the_approval_and_the_request_note_carry_the_stock_time(self):
        dlg = self.dialog()
        asked = []
        with patch.object(dlg, "confirm", side_effect=lambda text, *a: asked.append(text) or False):
            dlg.approve_minimums()
        self.assertIn("المخزون محسوب عند", asked[0])
        opened, run = self.request_run(lambda d: None)
        with run:
            dlg.create_request()
        self.assertIn("المخزون محسوب عند", opened[0].notes.text())

    def state(self, dlg):
        from morv.ui import reorder_list_dialog as ui
        return {i: (r[ui.R_QTY], i in dlg.model.checked_ids, i in dlg.model.edited_ids) for i, r in self.rows(dlg).items()}

    def test_a_cancelled_request_dialog_and_a_refresh_give_the_same_quantities_and_ticks(self):
        from morv.ui import reorder_list_dialog as ui
        results = []
        for path in ("cancel", "refresh"):
            dlg = self.dialog()
            dlg.model.setData(dlg.model.index(self.position(dlg, self.c), ui.C_QTY), 44)
            dlg.model.setData(dlg.model.index(self.position(dlg, self.b), ui.C_QTY), 12)
            dlg.model.checked_ids.discard(self.b)
            if path == "cancel":
                opened, run = self.request_run(lambda d: None)
                with run:
                    dlg.create_request()
            else:
                dlg.reload_keep_edits()
            results.append(self.state(dlg))
        cancelled, refreshed = results
        self.assertEqual({i: v[:2] for i, v in cancelled.items()}, {i: v[:2] for i, v in refreshed.items()})
        self.assertEqual(cancelled[self.c][:2], (44, True))
        self.assertEqual(cancelled[self.b][:2], (12, False))
