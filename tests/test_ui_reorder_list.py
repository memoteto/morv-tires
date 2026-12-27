"""Suggested purchase list dialog: columns by right, session-only edits, confirmed request and geometry."""
from datetime import date, timedelta
from unittest.mock import Mock, patch

from morv.core.rfq import QuoteLine, QuoteTerms
from morv.infra import purchase_requests as requests, rfq, users
from tests.nrv_helpers import NrvBase
from tests.qt_app import get_app, own_widget, require_qt

SIZES = ((1024, 640), (1366, 768), (1920, 1080))
TABLES = ("journal_entries", "journal_lines", "stock_lots", "stock_movements", "cost_layers", "purchase_invoices",
          "purchase_lines", "sales", "sale_lines", "sale_returns", "items")


@require_qt()
class ReorderListUiTest(NrvBase):
    def setUp(self):
        super().setUp()
        from morv.ui.session import Session
        self.app = get_app()
        self.session = Session(self.con, self.admin)
        self.b = self.item("B-1")
        self.buy(self.b, 20, 100000, "2024", "ui-buy-b", day="2026-09-01")
        self.c = self.item("C-1")
        self.buy(self.c, 50, 100000, "2024", "ui-buy-c", day="2026-09-01")
        self.sell(45, "ui-sale-c", day=(date.today() - timedelta(days=5)).isoformat(), item=self.c)
        self.con.execute("UPDATE items SET min_qty=30 WHERE id=?", (self.b,))
        self.con.execute("UPDATE items SET min_qty=10 WHERE id=?", (self.c,))
        self.con.execute("UPDATE items SET min_qty=0 WHERE id=?", (self.tire,))
        today = date.today()
        rfq.save_quote(self.con, self.admin, request_key="ui-offer-0001", rfq_revision_id=None,
                       supplier_id=self.sup, reference="REF-UI", issued=today.isoformat(),
                       expires=(today + timedelta(days=10)).isoformat(), terms=QuoteTerms(price_mode="none"),
                       lines=(QuoteLine(None, "stable-ui", 10, 11000, offered_item_id=self.b, dot="2324"),))

    def dialog(self, session=None, size=None):
        from morv.ui.reorder_list_dialog import ReorderListDialog
        dlg = own_widget(self, ReorderListDialog(session or self.session))
        if size:
            from PySide6.QtCore import QRect
            from tools.ui_audit import _settle
            screen = Mock()
            screen.availableGeometry.return_value = QRect(0, 0, *size)
            dlg.show()
            dlg._apply_screen_limits(screen)
            _settle(self.app)
        return dlg

    def rows(self, dlg):
        return {r[0]: r for r in dlg.model.rows}

    def snapshot(self):
        return {t: self.con.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in TABLES}

    def limited_session(self, name, perms):
        from morv.ui.session import Session
        user = self.user(name, perms=perms)
        for perm in ("purchases.rfq.view", "items.cost_view"):
            if perm not in perms:
                users.set_permission(self.con, self.admin, user.id, perm, False)
        return Session(self.con, user)

    def test_rows_show_stock_minimum_speed_suggestion_and_reason(self):
        from PySide6.QtCore import Qt
        from morv.ui import reorder_list_dialog as ui
        dlg = self.dialog()
        rows = self.rows(dlg)
        self.assertEqual(set(rows), {self.b, self.c})
        b, c = rows[self.b], rows[self.c]
        self.assertEqual((b[ui.R_ON_HAND], b[ui.R_MIN], b[ui.R_SOLD], b[ui.R_QTY]), (20, 30, 0, 10))
        self.assertEqual((c[ui.R_ON_HAND], c[ui.R_MIN], c[ui.R_SOLD], c[ui.R_QTY]), (5, 10, 45, 40))
        self.assertIn("45", c[ui.R_REASON])
        self.assertEqual(dlg.model.checked_ids, {self.b, self.c})
        headers = [dlg.model.headerData(i, Qt.Orientation.Horizontal) for i in range(dlg.model.columnCount())]
        self.assertEqual(headers, ["", "الصنف", "الرصيد", "حد الطلب", "البيع في الفترة", "المقترح", "سبب الاقتراح",
                                   "عروض سارية"])
        self.assertIn("110.00", b[ui.R_OFFER])
        self.assertEqual(c[ui.R_OFFER], "لا عروض سارية")

    def test_unknown_stock_shows_unknown_and_is_not_selected(self):
        from morv.ui import reorder_list_dialog as ui
        fresh = self.item("NEW-1")
        self.con.execute("UPDATE items SET min_qty=5 WHERE id=?", (fresh,))
        dlg = self.dialog()
        row = self.rows(dlg)[fresh]
        self.assertIsNone(row[ui.R_QTY])
        self.assertEqual(dlg.model.index(dlg.model.rows.index(row), ui.C_QTY).data(), ui.UNKNOWN)
        self.assertEqual(dlg.model.index(dlg.model.rows.index(row), ui.C_ON_HAND).data(), ui.UNKNOWN)
        self.assertNotIn(fresh, dlg.model.checked_ids)
        position = dlg.model.rows.index(row)
        self.assertFalse(dlg.model.setData(dlg.model.index(position, 0), 2, 10))      # cannot select without a quantity
        self.assertTrue(dlg.model.setData(dlg.model.index(position, ui.C_QTY), 3))
        self.assertIn(fresh, dlg.model.checked_ids)

    def test_opening_and_leaving_an_unknown_quantity_keeps_it_unknown_and_unselected(self):
        from morv.ui import reorder_list_dialog as ui
        fresh = self.item("NEW-2")
        self.con.execute("UPDATE items SET min_qty=5 WHERE id=?", (fresh,))
        dlg = self.dialog(size=(1366, 768))
        dlg.show()
        for item_id, shown in ((fresh, None), (self.b, 10)):   # an unknown row and a known suggestion
            position = [r[0] for r in dlg.model.rows].index(item_id)
            index = dlg.model.index(position, ui.C_QTY)
            checked = set(dlg.model.checked_ids)
            if shown is None:
                checked.discard(item_id)
            dlg.view.setCurrentIndex(index)
            dlg.view.edit(index)
            delegate = dlg.view.itemDelegate()
            self.assertIsNotNone(delegate.active_editor)
            delegate.finish()                                   # leaving the cell without typing
            self.assertEqual(dlg.model.rows[position][ui.R_QTY], shown)
            self.assertEqual(dlg.model.checked_ids & {fresh}, set())
        dlg.view.edit(dlg.model.index([r[0] for r in dlg.model.rows].index(fresh), ui.C_QTY))
        dlg.view.itemDelegate().active_editor.setValue(4)       # an explicit valid quantity does select it
        dlg.view.itemDelegate().finish()
        self.assertEqual(dlg.model.rows[[r[0] for r in dlg.model.rows].index(fresh)][ui.R_QTY], 4)
        self.assertIn(fresh, dlg.model.checked_ids)

    def test_offers_on_different_price_bases_are_not_ranked_as_best(self):
        from morv.ui import reorder_list_dialog as ui
        today = date.today()
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد آخر','مورد آخر','01000000009')")
        other = self.con.execute("SELECT max(id) FROM suppliers").fetchone()[0]
        rfq.save_quote(self.con, self.admin, request_key="ui-offer-0002", rfq_revision_id=None,
                       supplier_id=other, reference="REF-UI2", issued=today.isoformat(),
                       expires=(today + timedelta(days=10)).isoformat(), terms=QuoteTerms(price_mode="inclusive"),
                       lines=(QuoteLine(None, "stable-ui2", 10, 9000, offered_item_id=self.b, dot="2324"),))
        dlg = self.dialog()
        row = self.rows(dlg)[self.b]
        self.assertEqual(len(row[ui.R_SOURCE].offers), 2)
        self.assertNotIn("90.00", row[ui.R_OFFER])
        self.assertNotIn("110.00", row[ui.R_OFFER])
        self.assertIn("أسس سعر مختلفة", row[ui.R_OFFER])
        self.assertIn("شامل الضريبة", "\n".join(ui.offer_lines(row[ui.R_SOURCE])))
        self.assertIn("بلا ضريبة", "\n".join(ui.offer_lines(row[ui.R_SOURCE])))

    def test_cost_and_supplier_columns_follow_the_rights(self):
        manager = self.dialog()
        self.assertEqual(manager.model.columnCount(), 8)
        cashier = self.dialog(self.limited_session("cashierlike", ("purchases.requests.view",)))
        self.assertEqual(cashier.model.columnCount(), 7)
        self.assertTrue(all(r[8] == "" and not r[9].offers for r in cashier.model.rows))
        texts = " ".join(str(cashier.model.index(r, c).data()) for r in range(len(cashier.model.rows))
                         for c in range(cashier.model.columnCount()))
        self.assertNotIn("مورد وهمي", texts)
        self.assertNotIn("عرض", texts.replace("عروض", ""))
        cashier.view.setCurrentIndex(cashier.model.index(0, 1))
        self.assertNotIn("العروض", cashier.detail.text())
        self.assertNotIn("مورد وهمي", cashier.detail.text())

    def test_edits_and_exclusions_stay_in_the_session(self):
        from morv.ui import reorder_list_dialog as ui
        dlg = self.dialog()
        position = [r[0] for r in dlg.model.rows].index(self.c)
        self.assertTrue(dlg.model.setData(dlg.model.index(position, ui.C_QTY), 99))
        dlg.model.setData(dlg.model.index([r[0] for r in dlg.model.rows].index(self.b), 0), 0, 10)
        self.assertEqual(dlg.model.selected_lines(), ((self.c, 99),))
        self.assertFalse(dlg.model.setData(dlg.model.index(position, ui.C_QTY), 0))
        again = self.dialog()
        self.assertEqual(again.model.selected_lines(), ((self.b, 10), (self.c, 40)))
        self.assertEqual(self.con.execute("SELECT count(*) FROM purchase_requests").fetchone()[0], 0)

    def test_changing_the_period_after_edits_asks_before_dropping_them(self):
        from morv.infra import reorder_list
        from morv.ui import reorder_list_dialog as ui
        dlg = self.dialog()
        position = [r[0] for r in dlg.model.rows].index(self.c)
        dlg.model.setData(dlg.model.index(position, ui.C_QTY), 99)
        with patch.object(ui.ReorderListDialog, "confirm", return_value=False) as ask:
            dlg.cover.setCurrentIndex(dlg.cover.findData(60))
        ask.assert_called_once()
        self.assertEqual(dlg.cover.currentData(), reorder_list.DEFAULT_COVER_DAYS)
        self.assertEqual(dlg.model.selected_lines()[-1], (self.c, 99))
        with patch.object(ui.ReorderListDialog, "confirm", return_value=True):
            dlg.cover.setCurrentIndex(dlg.cover.findData(60))
        self.assertEqual(dlg.cover_days, 60)
        self.assertNotIn(99, [q for _i, q in dlg.model.selected_lines()])
        with patch.object(ui.ReorderListDialog, "confirm") as ask:
            dlg.cover.setCurrentIndex(dlg.cover.findData(30))      # no edits left, so nothing to ask
        ask.assert_not_called()

    def test_period_change_recalculates_from_the_chosen_days(self):
        from morv.ui import reorder_list_dialog as ui
        dlg = self.dialog()
        dlg.period.setCurrentIndex(dlg.period.findData(ui.CUSTOM))
        self.assertFalse(dlg.custom.isHidden())
        dlg.custom.setValue(3)
        self.assertEqual(dlg.days, 3)
        self.assertEqual(self.rows(dlg)[self.c][ui.R_SOLD], 0)
        dlg.custom.setValue(7)
        self.assertEqual(self.rows(dlg)[self.c][ui.R_SOLD], 45)
        dlg.cover.setCurrentIndex(dlg.cover.findData(60))
        self.assertEqual(dlg.cover_days, 60)

    def request_dialog_run(self, save):
        """Replace the modal loop of the central request dialog: either press save or cancel."""
        from morv.ui.purchase_request_dialog import PurchaseRequestDialog
        opened = []

        def run(dialog):
            opened.append(dialog)
            if save:
                dialog.save()
            return PurchaseRequestDialog.DialogCode.Accepted if dialog.saved else PurchaseRequestDialog.DialogCode.Rejected
        return opened, patch.object(PurchaseRequestDialog, "exec", autospec=True, side_effect=run)

    def test_nothing_is_created_without_confirmation(self):
        dlg = self.dialog()
        before = self.snapshot()
        opened, run = self.request_dialog_run(save=False)
        with run, patch.object(requests, "save") as save:
            dlg.create_request()
        self.assertEqual(len(opened), 1)
        save.assert_not_called()
        self.assertIsNone(dlg.saved)
        self.assertEqual(self.con.execute("SELECT count(*) FROM purchase_requests").fetchone()[0], 0)
        self.assertEqual(self.snapshot(), before)

    def test_confirmed_request_uses_the_central_save_once_with_the_previewed_quantities(self):
        from morv.ui import reorder_list_dialog as ui
        dlg = self.dialog()
        dlg.model.setData(dlg.model.index([r[0] for r in dlg.model.rows].index(self.c), ui.C_QTY), 55)
        before = self.snapshot()
        opened, run = self.request_dialog_run(save=True)
        with run, patch.object(requests, "save", wraps=requests.save) as save:
            dlg.create_request()
            dlg.create_request()      # a second click must not create anything
        save.assert_called_once()
        self.assertEqual(len(opened), 1)
        self.assertEqual(set(opened[0].model.selected_lines()), {(self.b, 10), (self.c, 55)})
        rid = dlg.saved
        saved = requests.get(self.con, self.admin, rid)
        self.assertEqual({(l.item_id, l.qty) for l in saved.lines}, {(self.b, 10), (self.c, 55)})
        self.assertIn(str(dlg.days), saved.notes)
        self.assertEqual(self.con.execute("SELECT count(*) FROM purchase_requests").fetchone()[0], 1)
        self.assertEqual(self.snapshot(), before)      # no journal, stock, purchase or sale row changed
        self.assertEqual(self.con.execute("SELECT count(*) FROM purchase_request_revisions").fetchone()[0], 1)

    def test_same_key_replay_is_idempotent_in_the_central_path(self):
        from morv.ui.purchase_request_dialog import Preset, PurchaseRequestDialog
        dlg = own_widget(self, PurchaseRequestDialog(self.session, preset=Preset(((self.b, 10),), "")))
        dlg.save()
        first = dlg.saved
        dlg.saved = None      # even a forced second submit with the same key creates no second request
        dlg.save()
        self.assertEqual(dlg.saved, first)
        self.assertEqual(self.con.execute("SELECT count(*) FROM purchase_requests").fetchone()[0], 1)

    def test_create_button_needs_the_manage_right_and_a_selection(self):
        dlg = self.dialog()
        self.assertTrue(dlg.create_btn.isEnabled())
        dlg.model.select_all(False)
        self.assertFalse(dlg.create_btn.isEnabled())
        viewer = self.dialog(self.limited_session("viewonly", ("purchases.requests.view",)))
        self.assertIsNone(viewer.create_btn)
        with patch.object(requests, "save") as save:
            viewer.create_request()
        save.assert_not_called()

    def test_requests_page_offers_the_list_only_to_permitted_users(self):
        from morv.ui.purchase_requests_page import PurchaseRequestsPage
        page = own_widget(self, PurchaseRequestsPage(self.session))
        buttons = [b.text() for b in page.findChildren(type(page.add_btn)) if b.text() == "قائمة الشراء المقترحة"]
        self.assertEqual(buttons, ["قائمة الشراء المقترحة"])
        with patch("morv.ui.purchase_requests_page.open_reorder_list", return_value=None) as opened:
            page.open_suggested()
        opened.assert_called_once()
        nobody = self.limited_session("norights", ())
        plain = own_widget(self, PurchaseRequestsPage(nobody))
        self.assertFalse([b for b in plain.findChildren(type(plain.add_btn)) if b.text() == "قائمة الشراء المقترحة"])

    def test_geometry_in_both_themes_at_common_sizes(self):
        from morv.ui import theme
        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            for size in SIZES:
                with self.subTest(dark=dark, size=size):
                    dlg = self.dialog(size=size)
                    self.assertLessEqual(dlg.width(), size[0] - 40)
                    self.assertLessEqual(dlg.height(), size[1] - 60)
                    header, viewport = dlg.view.horizontalHeader(), dlg.view.viewport()
                    self.assertFalse(dlg.view.horizontalScrollBar().isVisible())
                    self.assertLessEqual(sum(header.sectionSize(i) for i in range(header.count())), viewport.width() + 1)
                    if size[1] >= 768:
                        self.assertFalse(dlg.view.verticalScrollBar().isVisible())
                    footer_bottom = dlg.footer.mapTo(dlg, dlg.footer.rect().bottomLeft()).y()
                    self.assertLessEqual(footer_bottom, dlg.height())
                    self.assertTrue(dlg.create_btn.isVisible())
                    dlg.close()
