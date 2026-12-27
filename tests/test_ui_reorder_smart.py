"""Smart purchase list dialog: priorities, filters, minimum approval, supply days and the central request path."""
import ast
from PySide6.QtCore import Qt
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from morv.infra import purchase_requests as requests, reorder_settings, users
from morv.infra.db.connection import open_db
from tests.nrv_helpers import NrvBase
from tests.qt_app import get_app, own_widget, require_qt

TABLES = ("journal_entries", "journal_lines", "stock_lots", "stock_movements", "cost_layers", "purchase_invoices",
          "purchase_lines", "sales", "sale_lines", "sale_returns")
ROOT = Path(__file__).resolve().parents[1]


@require_qt()
class SmartListUiTest(NrvBase):
    def setUp(self):
        super().setUp()
        from morv.ui.session import Session
        self.app = get_app()
        self.session = Session(self.con, self.admin)
        self.b = self.item("B-1")
        self.buy(self.b, 20, 100000, "2024", "sm-buy-b", day="2026-09-01")
        self.c = self.item("C-1")
        self.buy(self.c, 50, 100000, "2024", "sm-buy-c", day="2026-09-01")
        self.sell(45, "sm-sale-c", day=(date.today() - timedelta(days=5)).isoformat(), item=self.c)
        self.con.execute("UPDATE items SET min_qty=30 WHERE id=?", (self.b,))
        self.con.execute("UPDATE items SET min_qty=10 WHERE id=?", (self.c,))
        self.con.execute("UPDATE items SET min_qty=0 WHERE id=?", (self.tire,))
        reorder_settings.set_general(self.con, self.admin, 10, 5)

    def dialog(self, session=None):
        from morv.ui.reorder_list_dialog import ReorderListDialog
        return own_widget(self, ReorderListDialog(session or self.session))

    def rows(self, dlg):
        return {r[0]: r for r in dlg.model.rows}

    def position(self, dlg, item_id):
        return [r[0] for r in dlg.model.rows].index(item_id)

    def snapshot(self):
        return {t: self.con.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in TABLES}

    def minimum(self, item_id):
        return self.con.execute("SELECT min_qty FROM items WHERE id=?", (item_id,)).fetchone()[0]

    def limited_session(self, name, perms):
        from morv.ui.session import Session
        return Session(self.con, self.user(name, perms=perms))

    def request_run(self, action):
        from morv.ui.purchase_request_dialog import PurchaseRequestDialog
        opened = []

        def run(dialog):
            opened.append(dialog)
            action(dialog)
            return PurchaseRequestDialog.DialogCode.Accepted if dialog.saved else PurchaseRequestDialog.DialogCode.Rejected
        return opened, patch.object(PurchaseRequestDialog, "exec", autospec=True, side_effect=run)

    def test_priority_leads_the_reason_and_the_nearest_stock_out_comes_first(self):
        from morv.core import reorder_plan
        from morv.ui import reorder_list_dialog as ui
        dlg = self.dialog()
        first = dlg.model.rows[0]
        self.assertEqual(first[0], self.c)
        self.assertEqual(first[ui.R_SOURCE].priority, reorder_plan.URGENT)
        self.assertTrue(dlg.model.index(0, ui.C_REASON).data().startswith("عاجل — "))
        dlg.sort.setCurrentIndex(dlg.sort.findData(ui.SORT_CODE))
        self.assertEqual(dlg.model.rows[0][0], self.b)

    def test_changing_the_order_keeps_typed_quantities_and_selection(self):
        from morv.ui import reorder_list_dialog as ui
        dlg = self.dialog()
        dlg.model.setData(dlg.model.index(self.position(dlg, self.c), ui.C_QTY), 77)
        dlg.model.setData(dlg.model.index(self.position(dlg, self.b), 0), 0, 10)       # uncheck B
        dlg.sort.setCurrentIndex(dlg.sort.findData(ui.SORT_CODE))
        self.assertEqual(self.rows(dlg)[self.c][ui.R_QTY], 77)
        self.assertEqual(dlg.model.checked_ids, {self.c})

    def test_filters_hide_rows_and_hidden_rows_are_never_selected_or_saved(self):
        from morv.core import reorder_plan
        dlg = self.dialog()
        dlg.priority_filter.setCurrentIndex(dlg.priority_filter.findData(reorder_plan.URGENT))
        self.assertEqual(dlg.model.hidden_ids, {self.b})
        self.assertEqual(tuple(i for i, _q in dlg.model.selected_lines()), (self.c,))
        opened, run = self.request_run(lambda d: d.save())
        with run:
            dlg.create_request()
        self.assertEqual({line.item_id for line in requests.get(self.con, self.admin, dlg.saved).lines}, {self.c})
        dlg.priority_filter.setCurrentIndex(0)
        self.assertEqual(dlg.model.hidden_ids, set())
        self.assertIn(self.b, dlg.model.checked_ids)           # the hidden row kept its own selection

    def test_filters_by_brand_and_kind_use_what_the_rows_hold(self):
        self.con.execute("UPDATE items SET brand='ألفا' WHERE id=?", (self.b,))
        self.con.execute("UPDATE items SET brand='بيتا' WHERE id=?", (self.c,))
        dlg = self.dialog()
        dlg.brand_filter.setCurrentIndex(dlg.brand_filter.findData("ألفا"))
        self.assertEqual(dlg.model.hidden_ids, {self.c})
        self.assertGreater(dlg.kind_filter.count(), 1)

    def test_approving_the_suggested_minimum_changes_only_min_qty_and_is_audited(self):
        dlg = self.dialog()
        dlg.model.setData(dlg.model.index(self.position(dlg, self.b), 0), 0, 10)       # only C is selected
        before = self.snapshot()
        cursor = self.con.execute("SELECT * FROM items WHERE id=?", (self.c,))
        names = [d[0] for d in cursor.description]
        card = dict(zip(names, cursor.fetchone(), strict=True))
        suggested = self.rows(dlg)[self.c][-1].suggested_min
        self.assertGreater(suggested, 10)
        self.assertTrue(dlg.approve_btn.isEnabled())
        with patch.object(dlg, "confirm", return_value=True) as ask:
            dlg.approve_minimums()
        ask.assert_called_once()
        self.assertEqual((self.minimum(self.c), self.minimum(self.b)), (suggested, 30))
        after = dict(zip(names, self.con.execute("SELECT * FROM items WHERE id=?", (self.c,)).fetchone(), strict=True))
        self.assertEqual({k for k in card if card[k] != after[k]} - {"updated_at"}, {"min_qty"})
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(self.con.execute("SELECT 1 FROM audit_log WHERE action='item.min_qty' AND detail LIKE ?",
                                         (f"%10 → {suggested}%",)).fetchone())
        self.assertFalse(dlg.approve_btn.isEnabled())

    def test_declining_the_preview_changes_nothing(self):
        dlg = self.dialog()
        with patch.object(dlg, "confirm", return_value=False):
            dlg.approve_minimums()
        self.assertEqual(self.minimum(self.c), 10)

    def test_a_minimum_changed_in_another_session_is_never_overwritten(self):
        dlg = self.dialog()
        other = open_db(self.dir / "t.db")
        self.addCleanup(other.close)
        other.execute("UPDATE items SET min_qty=12 WHERE id=?", (self.c,))
        other.commit()
        with patch.object(dlg, "confirm", return_value=True):
            dlg.approve_minimums()
        self.assertEqual(self.minimum(self.c), 12)
        self.assertIn("تغيّر", dlg.notice.text())
        self.assertEqual(self.rows(dlg)[self.c][4], 10)         # the screen is not silently rewritten either

    def test_approval_needs_the_items_right(self):
        viewer = self.dialog(self.limited_session("viewonly", ("purchases.requests.view",)))
        self.assertTrue(viewer.approve_btn.isHidden())
        with patch.object(viewer, "confirm", return_value=True):
            viewer.approve_minimums()
        self.assertEqual(self.minimum(self.c), 10)

    def test_supply_dialog_saves_general_and_item_values_and_keeps_unset_apart_from_zero(self):
        from morv.ui.reorder_supply_dialog import UNSET, SupplyDialog
        dlg = SupplyDialog(self.session, (self.c, "C-1"))
        own_widget(self, dlg)
        self.assertEqual((dlg.lead.value(), dlg.safety.value()), (10, 5))
        self.assertEqual((dlg.own_lead.value(), dlg.own_safety.value()), (UNSET, UNSET))
        dlg.own_lead.setValue(0)
        dlg.save()
        self.assertEqual(reorder_settings.overrides(self.con)[self.c], (0, None))
        dlg.lead.setValue(UNSET)
        dlg.own_lead.setValue(UNSET)
        dlg.save()
        self.assertEqual(reorder_settings.general(self.con), (None, 5))
        self.assertNotIn(self.c, reorder_settings.overrides(self.con))

    def test_supply_dialog_is_locked_without_the_rights(self):
        from morv.ui.reorder_supply_dialog import SupplyDialog
        dlg = own_widget(self, SupplyDialog(self.limited_session("viewonly", ("purchases.requests.view",)),
                                            (self.c, "C-1")))
        self.assertFalse(dlg.save_btn.isEnabled())
        self.assertFalse(dlg.lead.isEnabled())
        self.assertIsNone(dlg.own_lead)

    def test_new_supply_days_recalculate_without_dropping_typed_quantities(self):
        from morv.ui import reorder_list_dialog as ui
        dlg = self.dialog()
        dlg.model.setData(dlg.model.index(self.position(dlg, self.c), ui.C_QTY), 66)
        reorder_settings.set_general(self.con, self.admin, 3, 1)
        dlg.reload_keep_edits()
        self.assertEqual(self.rows(dlg)[self.c][ui.R_QTY], 66)
        self.assertIn(self.c, dlg.model.checked_ids)

    def test_request_dialog_takes_only_confirmed_lines_and_forces_no_supplier(self):
        from morv.ui.purchase_request_dialog import Preset, PurchaseRequestDialog
        dlg = own_widget(self, PurchaseRequestDialog(self.session, preset=Preset(((self.c, 40),), "ملاحظة")))
        self.assertEqual(dlg.model.checked_ids, {self.c})
        self.assertEqual(dlg.notes.text(), "ملاحظة")
        self.assertIsNone(dlg.supplier_id)
        self.assertEqual(dlg.model.selected_lines(), ((self.c, 40),))
        dlg.save()
        saved = requests.get(self.con, self.admin, dlg.saved)
        self.assertEqual((saved.supplier_id, saved.supplier_name), (None, ""))

    def test_cancelling_the_request_returns_to_the_list_with_the_edits(self):
        from morv.ui import reorder_list_dialog as ui
        dlg = self.dialog()

        def edit(request):
            request.model.setData(request.model.index(0, request.model.QTY), 123)
            request.model.checked_ids.discard(self.b)
        before = self.snapshot()
        opened, run = self.request_run(edit)
        with run:
            dlg.create_request()
        self.assertIsNone(dlg.saved)
        self.assertEqual(self.rows(dlg)[self.c][ui.R_QTY], 123)
        self.assertEqual(dlg.model.checked_ids, {self.c})
        self.assertEqual(self.con.execute("SELECT count(*) FROM purchase_requests").fetchone()[0], 0)
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(dlg.create_btn.isEnabled())

    def test_an_earlier_request_warns_from_its_last_sealed_revision_and_never_blocks_or_deducts(self):
        from morv.ui.purchase_request_dialog import Preset, PurchaseRequestDialog
        first = requests.save(self.con, self.admin, request_key="earlier-key-01", day="2026-12-01",
                              lines=((self.c, 7),), supplier_id=self.sup)
        gone = requests.save(self.con, self.admin, request_key="earlier-key-02", day="2026-12-02",
                             lines=((self.c, 5),))
        requests.save(self.con, self.admin, request_key="earlier-key-03", day="2026-12-02", lines=((self.b, 5),),
                      request_id=gone, expected_revision=requests.get(self.con, self.admin, gone).revision_id)
        requests.save(self.con, self.admin, request_key="earlier-key-04", day="2026-12-01", lines=((self.c, 9),),
                      supplier_id=self.sup, request_id=first,
                      expected_revision=requests.get(self.con, self.admin, first).revision_id)
        dlg = own_widget(self, PurchaseRequestDialog(self.session, preset=Preset(((self.c, 40),), "")))
        text = dlg.earlier.text()
        self.assertFalse(dlg.earlier.isHidden())
        self.assertIn(f"PR-{first:06d}", text)
        self.assertIn("9", text)
        self.assertNotIn("7", text.replace("2026", ""))
        self.assertNotIn(f"PR-{gone:06d}", text)               # that request no longer lists the item
        self.assertIn("غير مؤكد", text)
        self.assertIn("مورد وهمي", text)
        self.assertEqual(dlg.model.selected_lines(), ((self.c, 40),))     # nothing was deducted from the need
        self.assertTrue(dlg.save_btn.isEnabled())
        editing = own_widget(self, PurchaseRequestDialog(self.session, original=requests.get(self.con, self.admin, first)))
        self.assertTrue(editing.earlier.isHidden())             # the request being edited is not its own duplicate
        dlg.save()
        self.assertIsNotNone(dlg.saved)

    def test_cost_data_follows_the_right_in_the_list_and_never_enters_the_request(self):
        from morv.ui import reorder_list_dialog as ui
        manager = self.dialog()
        manager.view.setCurrentIndex(manager.model.index(self.position(manager, self.c), 1))
        manager.show_detail()
        self.assertIn("آخر شراء حتى", manager.detail.text())
        self.assertIn("بلا ضريبة", manager.detail.text())
        viewer = self.dialog(self.limited_session("viewonly", ("purchases.requests.view",)))
        viewer.view.setCurrentIndex(viewer.model.index(self.position(viewer, self.c), 1))
        viewer.show_detail()
        self.assertNotIn("آخر شراء", viewer.detail.text())
        self.assertNotIn("ج.م", viewer.detail.text())
        columns = [r[1] for r in self.con.execute("PRAGMA table_info(purchase_request_lines)")]
        self.assertFalse([c for c in columns if "price" in c or "cost" in c])
        self.assertGreater(ui.C_OFFER, ui.C_REASON)

    def test_opening_filtering_sorting_and_saving_a_request_write_no_stock_cost_or_journal_rows(self):
        dlg = self.dialog()
        before = self.snapshot()
        dlg.sort.setCurrentIndex(1)
        dlg.priority_filter.setCurrentIndex(2)
        dlg.priority_filter.setCurrentIndex(0)
        opened, run = self.request_run(lambda d: d.save())
        with run:
            dlg.create_request()
        self.assertIsNotNone(dlg.saved)
        self.assertEqual(self.snapshot(), before)

    def test_the_smart_path_never_reaches_approval_reservation_or_invoice_conversion(self):
        banned = ("rfq_comparison", "rfq_decision", "rfq_award", "reservations", "supplier_offers_convert",
                  "purchasing", "purchase_drafts")
        for name in ("morv/ui/reorder_list_dialog.py", "morv/ui/reorder_supply_dialog.py",
                     "morv/ui/purchase_request_dialog.py", "morv/infra/reorder_list.py", "morv/infra/reorder_settings.py",
                     "morv/core/reorder_plan.py"):
            tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
            imported = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    imported |= {node.module or "", *(a.name for a in node.names)}
                elif isinstance(node, ast.Import):
                    imported |= {a.name for a in node.names}
            for word in banned:
                if word == "rfq_decision" and name.endswith("reorder_list_dialog.py"):
                    continue                    # the one allowed entry: the existing advisory comparison, checked below
                self.assertFalse([m for m in imported if m.split(".")[-1] == word], f"{name} imports {word}")
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "DecisionDialog":
                    self.assertTrue(any(k.arg == "advisory" and getattr(k.value, "value", None) is True
                                        for k in node.keywords), f"{name}: the comparison must stay advisory")

    def test_offer_comparison_still_opens_in_advisory_mode_from_offers_and_from_the_item(self):
        tree = ast.parse((ROOT / "morv/ui/rfq_page.py").read_text(encoding="utf-8"))
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "DecisionDialog"]
        self.assertEqual(len(calls), 2)
        for call in calls:
            self.assertTrue(any(k.arg == "advisory" and getattr(k.value, "value", None) is True for k in call.keywords))

    def test_permission_removed_before_saving_refuses_the_request_without_losing_the_list(self):
        from morv.ui import reorder_list_dialog as ui
        user = self.user("clerk", perms=("purchases.requests.view", "purchases.requests.manage"))
        from morv.ui.session import Session
        dlg = self.dialog(Session(self.con, user))
        dlg.model.setData(dlg.model.index(self.position(dlg, self.c), ui.C_QTY), 31)
        users.set_permission(self.con, self.admin, user.id, "purchases.requests.manage", False)
        opened, run = self.request_run(lambda d: d.save())
        with run:
            dlg.create_request()
        self.assertIsNone(dlg.saved)
        self.assertEqual(self.con.execute("SELECT count(*) FROM purchase_requests").fetchone()[0], 0)
        self.assertEqual(self.rows(dlg)[self.c][ui.R_QTY], 31)

    def test_a_non_manager_with_the_items_right_gets_no_approval_button_and_cannot_approve(self):
        dlg = self.dialog(self.limited_session("itemsonly", ("items.manage", "purchases.requests.view")))
        self.assertTrue(dlg.approve_btn.isHidden())
        with patch.object(dlg, "confirm", return_value=True):
            dlg.approve_minimums()
        self.assertEqual(self.minimum(self.c), 10)

    def test_a_lower_suggested_minimum_is_offered_for_approval(self):
        dlg = self.dialog()
        lowered = [c for c in dlg.model.suggested_changes() if c[0] == self.b]
        self.assertEqual(lowered[0][2:], (30, 0))             # B sells nothing, so the suggestion is below its minimum

    def test_approving_a_lower_minimum_recalculates_the_need_reason_and_priority(self):
        from morv.ui import reorder_list_dialog as ui
        dlg = self.dialog()
        self.assertEqual(self.rows(dlg)[self.b][ui.R_QTY], 10)                 # 20 on hand, minimum 30, no sales
        dlg.model.setData(dlg.model.index(self.position(dlg, self.c), 0), 0, 10)     # only B is selected
        with patch.object(dlg, "confirm", return_value=True):
            dlg.approve_minimums()
        self.assertEqual(self.minimum(self.b), 0)
        left = self.rows(dlg).get(self.b)
        self.assertTrue(left is None or not left[ui.R_QTY])                    # no stale quantity of 10 remains
        self.assertNotIn((self.b, 10), dlg.model.selected_lines())
        self.assertEqual(self.minimum(self.c), 10)

    def test_approving_a_new_minimum_refreshes_the_shown_minimum_and_keeps_typed_quantities(self):
        from morv.ui import reorder_list_dialog as ui
        dlg = self.dialog()
        dlg.model.setData(dlg.model.index(self.position(dlg, self.c), ui.C_QTY), 66)
        with patch.object(dlg, "confirm", return_value=True):
            dlg.approve_minimums()
        row = self.rows(dlg)[self.c]
        self.assertEqual(row[ui.R_MIN], self.minimum(self.c))
        self.assertEqual(row[ui.R_QTY], 66)                                    # the user's own edit is never erased

    def test_an_edited_row_that_leaves_the_list_is_parked_with_a_notice_and_comes_back_with_the_item(self):
        from morv.ui import reorder_list_dialog as ui
        dlg = self.dialog()
        dlg.model.setData(dlg.model.index(self.position(dlg, self.b), ui.C_QTY), 25)
        self.con.execute("UPDATE items SET min_qty=0 WHERE id=?", (self.b,))       # B is no longer short
        self.assertTrue(dlg.reload_keep_edits())
        self.assertNotIn(self.b, self.rows(dlg))
        self.assertEqual({i: v[:2] for i, v in dlg.parked.items()}, {self.b: ("B-1", 25)})
        self.assertIn("B-1", dlg.notice.text())
        self.assertIn("25", dlg.notice.text())
        self.assertIn("لم تُحفظ", dlg.notice.text())
        self.con.execute("UPDATE items SET min_qty=30 WHERE id=?", (self.b,))
        self.assertTrue(dlg.reload_keep_edits())
        self.assertEqual(self.rows(dlg)[self.b][ui.R_QTY], 25)                     # the typed quantity returns
        self.assertIn(self.b, dlg.model.checked_ids)
        self.assertEqual(dlg.parked, {})

    def test_a_row_the_user_unticked_after_editing_stays_unticked_after_a_refresh(self):
        from morv.ui import reorder_list_dialog as ui
        dlg = self.dialog()
        dlg.model.setData(dlg.model.index(self.position(dlg, self.c), ui.C_QTY), 55)        # edit ticks the row
        dlg.model.setData(dlg.model.index(self.position(dlg, self.c), 0), 0, 10)            # then untick it
        self.assertNotIn(self.c, dlg.model.checked_ids)
        dlg.reload_keep_edits()
        self.assertNotIn(self.c, dlg.model.checked_ids)
        self.assertEqual(self.rows(dlg)[self.c][ui.R_QTY], 55)                              # the typed quantity stays
        self.assertNotIn(self.c, [i for i, _q in dlg.model.selected_lines()])
        dlg.model.setData(dlg.model.index(self.position(dlg, self.c), 0), 2, 10)            # tick it again
        self.con.execute("UPDATE items SET min_qty=0 WHERE id=?", (self.c,))
        self.con.execute("UPDATE items SET min_qty=100 WHERE id=?", (self.c,))
        dlg.reload_keep_edits()
        self.assertIn(self.c, dlg.model.checked_ids)

    def test_a_parked_row_returns_with_the_selection_it_had(self):
        from morv.ui import reorder_list_dialog as ui
        dlg = self.dialog()
        dlg.model.setData(dlg.model.index(self.position(dlg, self.b), ui.C_QTY), 25)
        dlg.model.setData(dlg.model.index(self.position(dlg, self.b), 0), 0, 10)            # unticked, then it leaves
        self.con.execute("UPDATE items SET min_qty=0 WHERE id=?", (self.b,))
        dlg.reload_keep_edits()
        self.con.execute("UPDATE items SET min_qty=30 WHERE id=?", (self.b,))
        dlg.reload_keep_edits()
        self.assertEqual(self.rows(dlg)[self.b][ui.R_QTY], 25)
        self.assertNotIn(self.b, dlg.model.checked_ids)

    def test_a_failed_refresh_after_approval_blocks_creating_a_request_until_it_succeeds(self):
        from morv.infra import reorder_list
        dlg = self.dialog()
        dlg.model.setData(dlg.model.index(self.position(dlg, self.b), 0), 0, 10)       # only C is selected
        with patch.object(dlg, "confirm", return_value=True), \
                patch.object(reorder_list, "build", side_effect=reorder_list.ReorderListError("تعذر القراءة")):
            dlg.approve_minimums()
        self.assertNotEqual(self.minimum(self.c), 10)                       # the approval itself was saved
        self.assertTrue(dlg.stale)
        self.assertFalse(dlg.create_btn.isEnabled())
        self.assertFalse(dlg.approve_btn.isEnabled())
        self.assertFalse(dlg.refresh_btn.isHidden())
        self.assertIn("تعذر تحديث القائمة", dlg.notice.text())
        opened, run = self.request_run(lambda d: d.save())
        with run, patch.object(requests, "save") as save:
            dlg.create_request()
        self.assertEqual(opened, [])
        save.assert_not_called()
        self.assertTrue(dlg.refresh_btn.isEnabled())
        dlg.refresh_btn.click()
        self.assertFalse(dlg.stale)
        self.assertTrue(dlg.refresh_btn.isHidden())
        self.assertEqual(self.rows(dlg)[self.c][4], self.minimum(self.c))
        self.assertTrue(dlg.create_btn.isEnabled())

    def test_the_movement_filter_and_detail_use_the_real_classification(self):
        from morv.core import reorder_plan
        dlg = self.dialog()
        dlg.view.setCurrentIndex(dlg.model.index(self.position(dlg, self.c), 1))
        dlg.show_detail()
        self.assertIn("سريع", dlg.detail.text())                 # C sells 1.5 a day over 30 available days
        self.assertIn("يومًا متاحة", dlg.detail.text())
        dlg.move_filter.setCurrentIndex(dlg.move_filter.findData(reorder_plan.DEAD))
        self.assertEqual(dlg.model.hidden_ids, {self.c})          # B sold nothing: dead stock
        dlg.move_filter.setCurrentIndex(dlg.move_filter.findData(reorder_plan.FAST))
        self.assertEqual(dlg.model.hidden_ids, {self.b})

    def offer(self, item_id, supplier, *, key, price, qty=10, lead=None, expires_in=10):
        from morv.core.rfq import QuoteLine, QuoteTerms
        from morv.infra import rfq
        today = date.today()
        rfq.save_quote(self.con, self.admin, request_key=key, rfq_revision_id=None, supplier_id=supplier,
                       reference=key.upper(), issued=today.isoformat(),
                       expires=(today + timedelta(days=expires_in)).isoformat(),
                       terms=QuoteTerms(price_mode="none", lead_days=lead),
                       lines=(QuoteLine(None, f"lot-{key}", qty, price, offered_item_id=item_id, conformity="match"),))

    def test_the_comparison_opens_advisory_for_the_selected_item_with_its_quantity_and_reference_date(self):
        from morv.ui import reorder_list_dialog as ui
        self.offer(self.c, self.sup, key="cmp-offer-0001", price=95000, lead=14)
        dlg = self.dialog()
        dlg.model.setData(dlg.model.index(self.position(dlg, self.c), ui.C_QTY), 12)
        dlg.view.setCurrentIndex(dlg.model.index(self.position(dlg, self.c), 1))
        self.assertTrue(dlg.compare_btn.isEnabled())
        seen = {}

        def fake_exec(window):
            seen.update(advisory=window.advisory, focus=window.focus_item, reference=window.reference_date,
                        qty=[e["qty"] for e in window.entries])
            return 0
        from morv.ui.rfq_decision import DecisionDialog
        before = self.snapshot()
        with patch.object(DecisionDialog, "exec", autospec=True, side_effect=fake_exec):
            dlg.compare_offers()
        self.assertEqual(seen, {"advisory": True, "focus": self.c, "reference": dlg.end, "qty": [12]})
        self.assertEqual(self.snapshot(), before)

    def test_the_comparison_shows_lead_days_and_never_reads_a_missing_one_as_zero(self):
        from morv.infra import supplier_offers
        from morv.ui.rfq_decision import DecisionDialog
        from tests.qt_app import wait_until
        self.offer(self.c, self.sup, key="cmp-offer-0002", price=95000, lead=14)
        other = self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد ثان','مورد ثان','01000000002')"
                                 " RETURNING id").fetchone()[0]
        self.offer(self.c, other, key="cmp-offer-0003", price=97000, lead=None, qty=100)
        found = supplier_offers.offers_for_item(self.con, self.admin, self.c, today=date.today().isoformat())
        window = own_widget(self, DecisionDialog(self.session, found, advisory=True, reference_date=date.today().isoformat(),
                                                 item=dict(id=self.c, name="C-1", qty=40)))
        window.show()
        self.assertTrue(wait_until(lambda: window.data is not None and window.ready_serial == window.serial))
        headers = [h for h in (window.matrix.headerData(i, Qt.Orientation.Horizontal) for i in range(3, window.matrix.columnCount())) if h]
        self.assertEqual(sum("توريد 14 يومًا" in h.replace("\u2066", "").replace("\u2069", "") for h in headers), 1)
        self.assertEqual(sum("مدة التوريد غير مذكورة" in h for h in headers), 1)
        self.assertEqual([e["qty"] for e in window.entries], [40])

    def test_an_offer_that_expired_before_the_reference_date_is_not_compared(self):
        from morv.infra import supplier_offers
        self.offer(self.c, self.sup, key="cmp-offer-0004", price=95000, expires_in=3)
        today = date.today()
        self.assertEqual(len(supplier_offers.offers_for_item(self.con, self.admin, self.c, today=today.isoformat())), 1)
        later = (today + timedelta(days=5)).isoformat()
        self.assertEqual(supplier_offers.offers_for_item(self.con, self.admin, self.c, today=later), [])

    def supplier(self, name):
        return self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES (?, ?, ?) RETURNING id",
                                (name, name, f"0100{abs(hash(name)) % 10**7:07d}")).fetchone()[0]

    def timing_window(self, offers, *, stockout, qty=40):
        """Open the real advisory dialog on item C with the given offers; return it once it has calculated."""
        from morv.infra import supplier_offers
        from morv.ui.rfq_decision import DecisionDialog
        from tests.qt_app import wait_until
        self.timing_calls = getattr(self, "timing_calls", 0) + 1
        for index, (name, price, lead) in enumerate(offers):
            self.offer(self.c, self.supplier(name), key=f"timing-offer-{self.timing_calls}{index:03d}", price=price,
                       lead=lead, qty=100)
        today = date.today().isoformat()
        found = supplier_offers.offers_for_item(self.con, self.admin, self.c, today=today)
        window = own_widget(self, DecisionDialog(self.session, found, advisory=True, reference_date=today,
                                                 item=dict(id=self.c, name="C-1", qty=qty), stockout_days=stockout))
        window.show()
        self.assertTrue(wait_until(lambda: window.data is not None and window.ready_serial == window.serial))
        return window

    def test_every_offer_lookup_of_the_list_uses_the_reference_date_of_the_list(self):
        from morv.infra import reorder_list, supplier_offers
        self.offer(self.c, self.sup, key="ref-offer-0001", price=95000, expires_in=3)
        today = date.today()
        calls = []
        real = supplier_offers.offers_for_item

        def spy(*args, **kwargs):
            calls.append(kwargs.get("today"))
            return real(*args, **kwargs)
        later = (today + timedelta(days=5)).isoformat()
        with patch.object(supplier_offers, "offers_for_item", side_effect=spy):
            for day in (today.isoformat(), later):
                result = reorder_list.build(self.con, self.admin, today=day)
                row = next(r for r in result.rows if r.item_id == self.c)
                self.assertEqual(len(row.offers), 1 if day == today.isoformat() else 0)
        self.assertTrue(calls and set(calls) == {today.isoformat(), later})
        self.assertEqual(real(self.con, self.admin, self.c, today=later), [])        # the comparison agrees

    def test_a_confirmed_period_change_drops_parked_edits_for_good(self):
        from morv.ui import reorder_list_dialog as ui
        dlg = self.dialog()
        dlg.model.setData(dlg.model.index(self.position(dlg, self.b), ui.C_QTY), 25)
        self.con.execute("UPDATE items SET min_qty=0 WHERE id=?", (self.b,))
        dlg.reload_keep_edits()
        self.assertEqual(set(dlg.parked), {self.b})
        other = next(i for i in range(dlg.period.count()) if i != dlg.period.currentIndex()
                     and dlg.period.itemData(i) != ui.CUSTOM)
        with patch.object(dlg, "confirm", return_value=False) as ask:
            dlg.period.setCurrentIndex(other)                       # refused: the period and the parked rows stay
        self.assertTrue(ask.called)
        self.assertEqual(set(dlg.parked), {self.b})
        self.assertNotEqual(dlg.period.currentIndex(), other)
        with patch.object(dlg, "confirm", return_value=True) as ask:
            dlg.period.setCurrentIndex(other)
        self.assertTrue(ask.called)
        self.assertEqual(dlg.parked, {})
        self.assertNotIn("B-1", dlg.notice.text())
        self.con.execute("UPDATE items SET min_qty=30 WHERE id=?", (self.b,))
        dlg.reload_keep_edits()
        self.assertNotEqual(self.rows(dlg)[self.b][ui.R_QTY], 25)                   # the old typed quantity is gone
        self.assertNotIn(self.b, dlg.model.edited_ids)

    def test_the_basket_comparison_takes_every_ticked_line_in_one_advisory_dialog(self):
        from morv.ui import reorder_list_dialog as ui
        from morv.ui.rfq_decision import DecisionDialog
        self.offer(self.c, self.sup, key="bsk-offer-0001", price=95000, lead=7)
        self.offer(self.b, self.supplier("مورد السلة"), key="bsk-offer-0002", price=99000, lead=3)
        dlg = self.dialog()
        self.assertTrue(dlg.basket_btn.isEnabled())
        dlg.model.setData(dlg.model.index(self.position(dlg, self.c), ui.C_QTY), 12)
        dlg.model.setData(dlg.model.index(self.position(dlg, self.b), ui.C_QTY), 8)
        seen = {}

        def fake_exec(window):
            seen.update(advisory=window.advisory, focus=window.focus_item, reference=window.reference_date,
                        qty={e["item_id"]: e["qty"] for e in window.entries}, offers=len(window.selection),
                        stock=window.stockout_days)
            return 0
        before = self.snapshot()
        with patch.object(DecisionDialog, "exec", autospec=True, side_effect=fake_exec):
            dlg.compare_basket()
        self.assertEqual(seen["advisory"], True)
        self.assertIsNone(seen["focus"])                                           # a basket, not a single item
        self.assertEqual(seen["reference"], dlg.end)
        self.assertEqual(seen["qty"], {self.c: 12, self.b: 8})
        self.assertEqual(seen["offers"], 2)                                        # both items' offers, once each
        self.assertEqual(set(seen["stock"]), {self.c})                              # B has no trusted stock-out date
        self.assertEqual(self.snapshot(), before)

    def test_the_basket_dialog_prices_all_lines_with_the_central_engine_and_untick_removes_a_line(self):
        from morv.ui.rfq_decision import DecisionDialog
        from tests.qt_app import wait_until
        from morv.core.rfq import QuoteLine, QuoteTerms
        from morv.infra import rfq
        today = date.today()
        rfq.save_quote(self.con, self.admin, request_key="bsk-offer-0003", rfq_revision_id=None, supplier_id=self.sup,
                       reference="BSK3", issued=today.isoformat(), expires=(today + timedelta(days=10)).isoformat(),
                       terms=QuoteTerms(price_mode="none", lead_days=7),
                       lines=(QuoteLine(None, "lot-c", 100, 95000, offered_item_id=self.c, conformity="match"),
                              QuoteLine(None, "lot-b", 100, 99000, offered_item_id=self.b, conformity="match")))
        dlg = self.dialog()
        holder = {}

        def run(window):
            window.show()
            holder["w"] = window
            wait_until(lambda: window.data is not None and window.ready_serial == window.serial)
            return 0
        with patch.object(DecisionDialog, "exec", autospec=True, side_effect=run):
            dlg.compare_basket()
        window = holder["w"]
        self.assertEqual(sorted(n.item_id for n in window.data.needs), sorted([self.b, self.c]))
        self.assertEqual(len(window.data.offers), 1)
        self.assertTrue(window.ranking[0].plan.complete)                           # one supplier covers the basket
        dlg.model.setData(dlg.model.index(self.position(dlg, self.b), 0), 0, 10)    # untick B: it leaves the basket
        self.assertEqual([r[0] for r in dlg.basket()], [self.c])

    def test_a_late_cheapest_offer_is_flagged_and_the_cheapest_in_time_offer_is_named(self):
        from fractions import Fraction
        window = self.timing_window([("مورد بطيء", 90000, 14), ("مورد سريع", 97000, 2), ("مورد صامت", 99000, None)],
                                    stockout={self.c: Fraction(10, 3)})
        notes = "\n".join(window.timing_notes)
        self.assertIn("الأقل تكلفة: مورد بطيء", notes)
        self.assertIn("بعد النفاد المتوقع", notes)
        self.assertIn("الأقل تكلفة بين العروض التي تصل قبل النفاد: مورد سريع", notes)
        self.assertNotIn("مورد صامت", notes)
        self.assertTrue(window.timing_alert and window.advisory_alert)
        self.assertFalse(window.timing_label.isHidden())
        self.assertIn("توقيت التوريد", window.feedback)

    def test_a_cheapest_offer_without_a_lead_time_is_not_assumed_in_time(self):
        from fractions import Fraction
        window = self.timing_window([("مورد صامت", 90000, None), ("مورد سريع", 97000, 2)],
                                    stockout={self.c: Fraction(10, 3)})
        notes = "\n".join(window.timing_notes)
        self.assertRegex(notes.split("\n")[0], "^الأقل تكلفة: مورد صامت .* — مدة التوريد غير مذكورة")
        self.assertIn("الأقل تكلفة بين العروض التي تصل قبل النفاد: مورد سريع", notes)
        self.assertNotIn("يصل قبل النفاد المتوقع (", notes.split("\n")[0])

    def test_when_no_complete_offer_arrives_in_time_the_dialog_says_so(self):
        from fractions import Fraction
        window = self.timing_window([("مورد أول", 90000, 14), ("مورد ثان", 97000, None)],
                                    stockout={self.c: Fraction(3)})
        self.assertIn("لا يوجد عرض كامل مؤكد وصوله قبل النفاد المتوقع", "\n".join(window.timing_notes))

    def test_no_note_when_the_cheapest_arrives_in_time_or_no_stockout_is_expected(self):
        from fractions import Fraction
        window = self.timing_window([("مورد أول", 90000, 2), ("مورد ثان", 97000, 14)], stockout={self.c: Fraction(10)})
        self.assertEqual(len(window.timing_notes), 1)                              # in time: one line, no warning
        self.assertIn("يصل قبل النفاد المتوقع", window.timing_notes[0])
        self.assertNotIn("بعد النفاد", window.timing_notes[0])
        quiet = self.timing_window([("مورد ثالث", 91000, 30)], stockout={})
        self.assertEqual(quiet.timing_notes, [])
        self.assertTrue(quiet.timing_label.isHidden())
