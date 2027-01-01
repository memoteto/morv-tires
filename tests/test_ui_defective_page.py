"""Defective stock tab: visibility, cards, filters, actions through the engines, refusals and permissions."""
import time

from morv.infra import defective_disposals as dd
from morv.infra.defective_disposals import SegmentIn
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

    def test_noncached_table_scrollbar_matches_real_overflow_after_resize_and_preview(self):
        from morv.ui.defective_page import DefectivePage
        from tests.qt_app import assert_no_widget_leaks, own_widget, wait_until

        assert_no_widget_leaks(self)
        page = own_widget(self, DefectivePage(self.session))
        self.assertFalse(page.cache_column_widths)
        header = page.view.horizontalHeader()
        viewport = page.view.viewport()
        bar = page.view.horizontalScrollBar()

        def geometry():
            return (page.width(), viewport.width(), header.length(), bar.maximum(), bar.isVisible())

        def fits():
            return (page.view.isVisible() and header.length() <= viewport.width()
                    and bar.maximum() == 0 and not bar.isVisible())

        def overflows():
            return (page.view.isVisible() and header.length() > viewport.width()
                    and bar.maximum() > 0 and bar.isVisible())

        page.resize(1920, 1080)
        page.show()
        self.assertTrue(wait_until(fits), geometry())
        wide = viewport.width()

        page.resize(650, 768)
        self.assertTrue(wait_until(overflows), geometry())
        self.assertLess(viewport.width(), wide)

        page.resize(1366, 768)
        self.assertTrue(wait_until(fits), geometry())
        normal = viewport.width()

        page.show_preview_id(self.seg)
        self.assertTrue(wait_until(lambda: page.preview.isVisible() and viewport.width() < normal
                                   and (fits() or overflows())), geometry())

        page.hide_preview()
        self.assertTrue(wait_until(lambda: not page.preview.isVisible()
                                   and viewport.width() == normal and fits()), geometry())

    def test_cards_and_table_cover_all_data(self):
        page = self.page()
        self.assertEqual(page.model.rowCount(), 1)
        self.assertIn("4", page._cards["qty"].text())
        self.assertIn("4", page._cards["pending"].text())
        self.assertIn("0", page._cards["safety"].text())

    def reader(self, *perms):
        from morv.ui.session import Session
        for perm in perms:
            users.set_permission(self.con, self.admin, self.cashier.id, perm, True)
        return Session(self.con, self.cashier)

    def figures(self, page):
        from PySide6.QtWidgets import QLabel
        page.show_preview_id(self.seg)
        cells = [str(page.model.data(page.model.index(0, c))) for c in range(page.model.columnCount())]
        return cells + [page._cards["value"].text()] + [w.text() for w in page.findChildren(QLabel)]

    def test_reading_the_tab_without_the_cost_right_hides_every_cost_figure(self):
        from morv.core.money import fmt
        from morv.infra import defective_view
        book = fmt(defective_view.totals(self.con)["value"])
        historic = fmt(defective_view.origin(self.con, self.seg)["hist_in"])
        reader = self.reader("reports.view")
        self.assertFalse(users.has_permission(self.con, self.cashier, "items.cost_view"))
        page = self.page(reader)
        self.assertEqual(page.model.rowCount(), 1)
        shown = self.figures(page)
        for figure in (book, historic):
            self.assertEqual([t for t in shown if figure in t], [], f"{figure} is visible without the cost right")
        self.assertNotIn("التكلفة التاريخية للكمية الداخلة", shown)
        self.assertIn("4", page._cards["qty"].text())            # quantities are not cost

    def test_a_cost_viewer_still_sees_the_figures(self):
        from morv.core.money import fmt
        from morv.infra import defective_view
        book = fmt(defective_view.totals(self.con)["value"])
        historic = fmt(defective_view.origin(self.con, self.seg)["hist_in"])
        for who in (self.session, self.reader("reports.view", "items.cost_view")):
            shown = self.figures(self.page(who))
            for figure in (book, historic):
                self.assertTrue([t for t in shown if figure in t], f"{figure} hidden from a cost viewer")
            self.assertIn("التكلفة التاريخية للكمية الداخلة", shown)

    def history_texts(self, session):
        from morv.ui.defective_dialogs import DefectiveHistoryDialog
        history = self.keep(DefectiveHistoryDialog(session))
        model = history.model
        shown = [str(model.data(model.index(r, c))) for r in range(model.rowCount()) for c in range(model.columnCount())]
        records = history._records(self.con)
        return history, shown + [r.details for r in records] + [str(c) for r in records for c in r.cells]

    def test_history_hides_the_cost_figures_from_a_reader_without_the_cost_right(self):
        from morv.core.money import fmt
        from morv.infra import defective_view
        self.classify()
        dd.impair(self.con, self.admin, request_key="imp-u5-0001", lines=[SegmentIn(self.seg, 40000)],
                  disposal_date=DAY, reason="تقييم", reference="فحص-2")
        rows = defective_view.history(self.con)
        figures = {fmt(v) for r in rows for v in (r[5],) if v} | {
            fmt(v) for r in rows for _n, _d, _q, v in defective_view.disposal_lines(self.con, r[0]) if v}
        self.assertTrue(figures)
        history, shown = self.history_texts(self.reader("reports.view"))
        self.assertEqual(history.model.rowCount(), len(rows))
        for figure in figures:
            self.assertEqual([t for t in shown if figure in t], [], f"{figure} is visible without the cost right")
        _history, full = self.history_texts(self.reader("reports.view", "items.cost_view"))
        for figure in figures:
            self.assertTrue([t for t in full if figure in t], f"{figure} hidden from a cost viewer")

    def test_segment_dialog_header_shows_book_value_only_with_the_cost_right(self):
        from PySide6.QtWidgets import QLabel
        from morv.ui.defective_dialogs import ClassifyDialog
        for perms, visible in ((("inventory.defective.classify",), False),
                               (("inventory.defective.classify", "items.cost_view"), True)):
            with self.subTest(perms=perms):
                texts = [w.text() for w in self.keep(ClassifyDialog(self.reader(*perms), self.seg)).findChildren(QLabel)]
                self.assertEqual(any("القيمة الدفترية" in t for t in texts), visible)

    def test_value_dialog_shows_limit_and_result_only_with_the_cost_right_but_still_posts(self):
        from PySide6.QtWidgets import QLabel
        from morv.ui.defective_dialogs import ValueDialog
        self.classify()

        def opened(session):
            dialog = self.keep(ValueDialog(session, self.seg, "impair"))
            self.fill(dialog, amount="100.00")
            texts = [w.text() for w in dialog.findChildren(QLabel)]
            return dialog, [t for t in texts if "الحد الأقصى" in t or "القيمة بعد العملية" in t]

        dialog, shown = opened(self.reader("inventory.defective.dispose"))
        self.assertFalse(dialog.session.can_see_cost())
        self.assertEqual(shown, [])
        dialog.save()
        self.assertIsNotNone(dialog.saved)                       # the operation itself still works
        self.assertEqual(self.con.execute("SELECT carried_remaining FROM defective_stock").fetchone()[0], 370000)
        _dialog, shown = opened(self.session)
        self.assertEqual(len(shown), 2)

    def test_repair_dialog_hides_value_and_loss_without_the_cost_right_but_still_posts(self):
        from morv.ui.defective_dialogs import RepairDialog
        self.classify()

        def reviewed(session):
            dialog = self.keep(RepairDialog(session, self.seg))
            self.fill(dialog)
            dialog.qty.setText("1")
            dialog.nrv.setText("1000.00")
            dialog.review()
            cells = [str(c) for row in dialog.line_model.rows + dialog.journal_model.rows for c in row]
            return dialog, cells + [label.text() for label in dialog.total_labels]

        dialog, cells = reviewed(self.reader("inventory.defective.dispose"))
        self.assertFalse(dialog.session.can_see_cost())
        self.assertEqual([c for c in cells if "." in c], [], "a cost figure is visible without the right")
        self.assertTrue(dialog.totals.isHidden())
        self.assertEqual(dialog.journal_model.rows, [])
        self.assertTrue(dialog.post_btn.isEnabled())
        dialog.save()
        self.assertIsNotNone(dialog.saved)                       # posting is unchanged
        dialog, cells = reviewed(self.session)
        self.assertTrue([c for c in cells if "." in c], "a cost viewer lost the figures")
        self.assertFalse(dialog.totals.isHidden())
        self.assertTrue(dialog.journal_model.rows)

    def test_supplier_return_hides_value_and_settlement_without_the_cost_right(self):
        from types import SimpleNamespace
        from unittest import mock
        from morv.ui.defective_dialogs import SupplierReturnDialog
        quote = SimpleNamespace(book_total=95000, default_settlement=95000)
        for session, visible in ((self.reader("inventory.defective.dispose"), False), (self.session, True)):
            with self.subTest(visible=visible), mock.patch(
                    "morv.ui.defective_dialogs.purchase_returns.preview_return", return_value=quote):
                dialog = self.keep(SupplierReturnDialog(session, self.seg))
                dialog.info = {**dialog.info, "supplier_id": 1}
                dialog._update()
                self.assertEqual("950.00" in dialog.quote.text(), visible)
                self.assertEqual("التسوية المتوقعة" in dialog.quote.text(), visible)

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
        from tools.record_action_checks import record_actions
        page = self.page()
        page.show_preview(page.model.rows[0])
        texts = set(record_actions(page))
        self.assertTrue(page._cards_box.isHidden())
        self.assertNotIn("بيع", texts)
        self.assertNotIn("إصلاح وإعادة للسليم", texts)
        self.classify()
        page.reload()
        page.show_preview(page.model.rows[0])
        texts = set(record_actions(page))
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
