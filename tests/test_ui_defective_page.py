"""Defective stock tab: visibility, cards, filters, actions through the engines, refusals and permissions."""
import time

from morv.infra import defective_disposals as dd
from morv.infra import inventory, users
from tests.defective_helpers import Stage1Base
from tests.qt_app import get_app, require_qt

DAY = "2026-11-15"


@require_qt()
class DefectivePageTest(Stage1Base):
    def setUp(self):
        from morv.ui.session import Session
        super().setUp()
        self.writedown([self.layers[0]], 95000)
        sale, line = self.sell(4, "sale-u5-0001")
        self.defect(sale, line, 4, "ret-u5-0001")
        self.seg = self.con.execute("SELECT id FROM defective_stock").fetchone()[0]
        self.session = Session(self.con, self.admin)
        self.cashier = users.create_user(self.con, self.admin, "cashieru", "كاشير", "Cash12345", "cashier")
        self.app = get_app()

    def keep(self, widget):
        def _destroy():
            from PySide6.QtCore import QEvent
            widget.deleteLater()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.addCleanup(_destroy)
        return widget

    def page(self, session=None):
        from morv.ui.defective_page import DefectivePage
        return self.keep(DefectivePage(session or self.session))

    def classify(self, status="cosmetic"):
        dd.classify(self.con, self.admin, request_key="cls-u5-" + status, segment_ids=[self.seg], status=status,
                    disposal_date=DAY, reason="فحص", reference="فحص-1")

    def fill(self, dialog, **fields):
        dialog.reference.setText("مرجع-1")
        dialog.reason.setText("سبب")
        for name, value in fields.items():
            getattr(dialog, name).setText(value)

    def test_tab_visible_only_with_permission(self):
        from morv.ui.defective_page import can_view
        from morv.ui.session import Session
        self.assertTrue(can_view(self.session))
        self.assertFalse(can_view(Session(self.con, self.cashier)))

    def test_cards_and_table_cover_all_data(self):
        page = self.page()
        self.assertEqual(page.model.rowCount(), 1)
        self.assertIn("4", page._cards["qty"].text())
        self.assertIn("4", page._cards["pending"].text())
        self.assertIn("0", page._cards["safety"].text())

    def test_filter_search_and_empty_state(self):
        page = self.page()
        page.set_filter("cosmetic")
        self.assertEqual(page.model.rowCount(), 0)
        self.classify()
        page.reload()
        self.assertEqual(page.model.rowCount(), 1)
        page.set_filter("pending")
        self.assertEqual(page.model.rowCount(), 0)
        page.set_filter("all")
        self.assertEqual(page.model.rowCount(), 1)
        page.search.setText("لا-يوجد-أبدا")
        page.reload()
        self.assertEqual(page.model.rowCount(), 0)

    def test_classify_dialog_posts_once_and_cards_follow(self):
        from morv.ui.defective_dialogs import ClassifyDialog
        dialog = self.keep(ClassifyDialog(self.session, self.seg))
        self.fill(dialog)
        dialog.save()
        dialog.save()                                           # same key: replay, never a second document
        self.assertEqual(self.con.execute("SELECT count(*) FROM defective_disposals WHERE kind='classify'").fetchone()[0], 1)
        page = self.page()
        self.assertIn("4", page._cards["cosmetic"].text())

    def test_impair_then_recover_and_refusal_stays_in_dialog(self):
        from morv.ui.defective_dialogs import ValueDialog
        self.classify()
        dialog = self.keep(ValueDialog(self.session, self.seg, "impair"))
        self.fill(dialog, amount="99999999.00")
        dialog.save()
        self.assertIsNone(dialog.saved)
        self.assertEqual(self.con.execute("SELECT count(*) FROM defective_disposals WHERE kind='impair'").fetchone()[0], 0)
        dialog = self.keep(ValueDialog(self.session, self.seg, "impair"))
        self.fill(dialog, amount="100.00")
        dialog.save()
        self.assertEqual(self.con.execute("SELECT carried_remaining FROM defective_stock").fetchone()[0], 370000)
        dialog = self.keep(ValueDialog(self.session, self.seg, "recover"))
        self.fill(dialog, amount="50.00")
        dialog.save()
        self.assertEqual(self.con.execute("SELECT carried_remaining FROM defective_stock").fetchone()[0], 375000)

    def test_actions_hidden_by_status_and_permission(self):
        from PySide6.QtWidgets import QPushButton
        page = self.page()
        page.show_preview(page.model.rows[0])
        texts = {b.text() for b in page.findChildren(QPushButton)}
        self.assertTrue(page._cards_box.isHidden())
        self.assertNotIn("بيع", texts)
        self.assertNotIn("إصلاح وإعادة للسليم", texts)
        self.classify()
        page.reload()
        page.show_preview(page.model.rows[0])
        texts = {b.text() for b in page.findChildren(QPushButton)}
        self.assertIn("بيع", texts)
        self.assertIn("إصلاح وإعادة للسليم", texts)

    def test_repair_dialog_reconciles_with_stock(self):
        from morv.ui.defective_dialogs import RepairDialog
        self.classify()
        before = inventory.on_hand(self.con, self.tire)
        dialog = self.keep(RepairDialog(self.session, self.seg))
        self.fill(dialog)
        dialog.qty.setText("1")
        dialog.nrv.setText("1000.00")
        dialog.add_line()
        dialog.review()
        dialog.save()
        self.assertEqual(inventory.on_hand(self.con, self.tire), before + 1)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_history_lists_classification_as_reversible(self):
        from morv.ui.defective_dialogs import ClassifyDialog, DefectiveHistoryDialog
        dialog = self.keep(ClassifyDialog(self.session, self.seg))
        self.fill(dialog)
        dialog.save()
        history = self.keep(DefectiveHistoryDialog(self.session))
        records = history._records(self.con)
        self.assertEqual(len(records), 1)
        self.assertTrue(records[0].reversible)
        self.assertEqual(records[0].cells[2], "تصنيف")

    def test_thousands_of_rows_load_fast(self):
        for i in range(2000):
            self.con.execute("INSERT INTO defective_stock (return_line_id, segment_no, item_id, layer_id, lot_id, "
                             "qty_in, qty_remaining, hist_in, base_in, carried_remaining, status, received_date) "
                             "SELECT return_line_id, ?, item_id, layer_id, lot_id, 1, 1, 1, 1, 1, 'pending', "
                             "received_date FROM defective_stock WHERE id=?", (100 + i, self.seg))
        started = time.perf_counter()
        page = self.page()
        self.assertLessEqual(page.model.rowCount(), 300)
        self.assertLess(time.perf_counter() - started, 5)
