"""Lots and stocktake tabs: display, filtering, permissions and previews."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import get_app, require_qt


@require_qt()
class StockTabsTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import inventory, purchasing, users
        from morv.infra.db.bootstrap import open_main_db
        from morv.infra.purchasing import PurchaseLine
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "karim", "كريم", "Karim12345", "cashier")
        self.session = Session(self.con, self.admin)
        self.cashier_session = Session(self.con, self.cashier)
        self.app = get_app()
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        self.sup = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        self.tire = self.item("tire", "TR-1", "اطار وهمي", min_qty=10)
        self.tire2 = self.item("tire", "TR-2", "اطار بلا رصيد")
        self.battery = self.item("battery", "BT-1", "بطارية وهمية")
        purchasing.post_invoice(self.con, self.admin, request_key="key-000001", supplier_id=self.sup,
                                supplier_invoice_no="S-1", invoice_date="2026-11-01",
                                lines=[PurchaseLine(self.tire, 4, 100000, "2124"), PurchaseLine(self.tire, 2, 90000, "2024"),
                                       PurchaseLine(self.battery, 3, 50000)])
        inventory.issue(self.con, self.admin, self.tire, 1, source_type="t", source_id=1, source_line_id=1)

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def item(self, kind, code, name, min_qty=0):
        return self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super, min_qty) "
            "VALUES (?,?,?,?,100,100,100,?)", (kind, code, name, name, min_qty)).lastrowid

    def destroy_on_cleanup(self, widget):
        def _destroy():
            from PySide6.QtCore import QEvent
            widget.deleteLater()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()
        self.addCleanup(_destroy)
        return widget

    def lots_page(self, session=None):
        from morv.ui.stock_pages import LotsPage
        return self.destroy_on_cleanup(LotsPage(session or self.session))

    def stock_page(self, session=None):
        from morv.ui.stock_pages import StockPage
        return self.destroy_on_cleanup(StockPage(session or self.session))

    def test_lots_oldest_dot_first_with_remaining(self):
        page = self.lots_page()
        rows = page.model.rows
        tire_rows = [r for r in rows if r[3] == "TR-1"]
        self.assertEqual([(r[4], r[7]) for r in tire_rows], [("2024", 1), ("2124", 4)])
        self.assertEqual(len(rows), 3)
        self.assertTrue(page.add_btn.isHidden())
        self.assertIn("8", page.count_label.text())     # 1 + 4 + 3

    def test_lots_filter_all_includes_exhausted_and_search_by_dot(self):
        from morv.infra import inventory
        inventory.issue(self.con, self.admin, self.tire, 1, source_type="t", source_id=2, source_line_id=1)
        page = self.lots_page()
        self.assertEqual(page.model.rowCount(), 2)      # the 2024 lot is empty
        page.set_filter("all")
        self.assertEqual(page.model.rowCount(), 3)
        page.search.setText("2124")
        page.reload()
        self.assertEqual([r[4] for r in page.model.rows], ["2124"])

    def test_lot_preview_shows_movements(self):
        from PySide6.QtWidgets import QTableView
        from morv.core.text import ltr
        from morv.ui.tokens import LAYOUT
        from PySide6.QtWidgets import QHeaderView
        page = self.lots_page()
        row = next(r for r in page.model.rows if r[4] == "2024")
        page.show_preview(row)
        table = page.preview_body.findChild(QTableView, "summaryTable")
        self.assertIsNotNone(table)
        self.assertEqual(table.model().columnCount(), 3)
        self.assertEqual(table.model().rowCount(), 2)
        kinds = [table.model().data(table.model().index(i, 0))
                 for i in range(table.model().rowCount())]
        self.assertEqual(kinds, ["استلام", "صرف"])
        qty = [table.model().data(table.model().index(i, 1))
               for i in range(table.model().rowCount())]
        self.assertEqual(qty, [ltr("2"), ltr("-1")])
        from PySide6.QtCore import Qt
        date = table.model().data(table.model().index(0, 2))
        self.assertNotIn("\n", date)
        self.assertIn(" ", date)
        self.assertFalse(table.wordWrap())
        self.assertEqual(table.verticalHeader().defaultSectionSize(),
                         LAYOUT["summary_table_row_height"])
        self.assertEqual(table.horizontalHeader().sectionResizeMode(2),
                         QHeaderView.ResizeMode.ResizeToContents)
        centered = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter
        self.assertEqual(table.model().data(table.model().index(0, 1),
                                            Qt.ItemDataRole.TextAlignmentRole), centered)
        self.assertEqual(table.model().headerData(1, Qt.Orientation.Horizontal,
                                                  Qt.ItemDataRole.TextAlignmentRole), centered)

    def test_item_prices_use_central_metric_cards(self):
        from PySide6.QtWidgets import QFrame, QLabel
        from morv.ui.inventory_page import ItemsPage
        page = self.destroy_on_cleanup(ItemsPage(self.session))
        page.show_preview_id(self.tire)
        metrics = [frame for frame in page.preview_body.findChildren(QFrame)
                   if frame.objectName() == "summaryMetric"]
        captions = [lbl.text() for frame in metrics for lbl in frame.findChildren(QLabel)
                    if lbl.objectName() == "muted"]
        for price_name in ("قطاعي", "جملة", "جملة الجملة"):
            self.assertIn(price_name, captions)

    def test_lot_return_uses_arabic_label(self):
        from morv.ui.stock_pages import MOVE_LABELS
        self.assertEqual(MOVE_LABELS["return"], "مرتجع")

    def test_cashier_sees_quantities_but_not_costs(self):
        lots = self.lots_page(self.cashier_session)
        self.assertEqual(lots.model.rowCount(), 3)
        self.assertTrue(all(r[8] is None for r in lots.model.rows))
        self.assertEqual({lots.columns[6][1](r) for r in lots.model.rows}, {"—"})
        stock = self.stock_page(self.cashier_session)
        self.assertTrue(all(r[6] is None for r in stock.model.rows))
        self.assertNotIn("القيمة", stock.count_label.text())
        self.assertIsNone(stock.match_btn, "matching is hidden without the cost permission")

    def test_cost_is_for_purchase_posters_and_cost_viewers_only(self):
        from morv.infra import users
        from morv.ui.session import Session
        self.assertFalse(self.cashier_session.can_see_cost())
        for right in ("items.cost_view", "purchases.post"):
            users.set_permission(self.con, self.admin, self.cashier.id, right, True)
            self.assertTrue(Session(self.con, self.cashier).can_see_cost(), right)
            users.set_permission(self.con, self.admin, self.cashier.id, right, False)
        users.set_permission(self.con, self.admin, self.cashier.id, "reports.view", True)
        self.assertFalse(Session(self.con, self.cashier).can_see_cost(), "reading reports is not seeing cost")

    def test_stock_summary_quantities_and_value(self):
        from morv.infra import inventory
        page = self.stock_page()
        by_code = {r[2]: r for r in page.model.rows}
        self.assertEqual(by_code["TR-1"][4], 5)
        self.assertEqual(by_code["TR-1"][5], 2)
        self.assertEqual(by_code["TR-1"][6], inventory.book_value(self.con, self.tire))
        self.assertEqual(by_code["BT-1"][4], 3)
        self.assertEqual(by_code["TR-2"][4], 0)
        self.assertIn("جنيه", page.count_label.text())

    def test_stock_filters(self):
        page = self.stock_page()
        page.set_filter("stock")
        self.assertEqual({r[2] for r in page.model.rows}, {"TR-1", "BT-1"})
        page.set_filter("low")
        self.assertEqual([r[2] for r in page.model.rows], ["TR-1"])

    def test_a_posted_adjustment_that_takes_the_row_off_the_filter_closes_the_preview(self):
        from unittest import mock

        from morv.ui.stock_adjustment_dialogs import StockAdjustmentDialog
        page = self.stock_page()
        page.set_filter("stock")
        page.show_preview_id(self.battery)

        def post_the_shortage(dialog):
            dialog.reason.setText("جرد وهمي")
            dialog.qty.setText("3")
            dialog.review()
            dialog.save()
            return dialog.result()

        with mock.patch.object(StockAdjustmentDialog, "exec", post_the_shortage):
            page.open_adjustment(self.battery)         # all three leave the shelf: the row leaves the filter
        self.assertEqual({r[2] for r in page.model.rows}, {"TR-1"})
        self.assertIsNone(page.current_id)
        self.assertTrue(page.preview.isHidden())

    def test_a_preview_asked_for_a_row_that_is_not_listed_is_closed_instead_of_failing(self):
        from morv.infra import inventory
        lots = self.lots_page()
        gone = next(r[0] for r in lots.model.rows if r[4] == "2024")
        inventory.issue(self.con, self.admin, self.tire, 1, source_type="t", source_id=2, source_line_id=1)
        lots.reload(keep_id=gone)                      # the exhausted lot is not in the default filter
        self.assertNotIn(gone, [r[0] for r in lots.model.rows])
        self.assertIsNone(lots.current_id)
        stock = self.stock_page()
        stock.set_filter("stock")
        stock.reload(keep_id=self.tire2)               # no stock, so not in this filter
        self.assertIsNone(stock.current_id)
        self.assertTrue(stock.preview.isHidden())

    def test_reconcile_button_reports_ok_and_problems(self):
        from morv.ui import stock_pages
        shown = []
        original = stock_pages.info
        stock_pages.info = lambda _p, title, text, error=False: shown.append((title, text, error))
        self.addCleanup(setattr, stock_pages, "info", original)
        from unittest.mock import patch
        toasts = []
        notifier = patch.object(stock_pages, "notify", side_effect=lambda _p, text: toasts.append(text))
        notifier.start()
        self.addCleanup(notifier.stop)
        page = self.stock_page()
        self.assertIsNone(page.add_btn, "matching is a check, so it must not sit in the create slot")
        page.match_btn.click()
        self.assertEqual(shown, [])
        self.assertEqual(len(toasts), 1)
        self.assertIn("متطابق", toasts[0])
        self.con.execute("UPDATE stock_lots SET qty_on_hand = qty_on_hand - 1 WHERE item_id = ?", (self.battery,))
        page.match_btn.click()
        self.assertEqual(len(toasts), 1)
        self.assertEqual(shown[-1][0], "المطابقة")
        self.assertTrue(shown[-1][2])
        self.assertIn("فروق", shown[-1][1])

    def test_inventory_tabs_wired_and_refresh_on_open(self):
        from morv.infra import inventory
        from morv.ui.inventory_page import InventoryPage
        from morv.ui.stock_pages import LotsPage, StockPage
        page = self.destroy_on_cleanup(InventoryPage(self.session))
        # Tabs are lazy: placeholder QWidgets until first selection.
        self.assertNotIsInstance(page.tabs.widget(1), LotsPage)
        self.assertNotIsInstance(page.tabs.widget(2), StockPage)
        # First selection builds and loads the real tab.
        inventory.issue(self.con, self.admin, self.battery, 3, source_type="t", source_id=3, source_line_id=1)
        page.tabs.setCurrentIndex(1)
        self.assertIsInstance(page.tabs.widget(1), LotsPage)
        self.assertEqual(len(page.lots_tab.model.rows), 2)      # the battery lot is empty and leaves the in-stock filter
        # Second tab also builds on first selection.
        page.tabs.setCurrentIndex(2)
        self.assertIsInstance(page.tabs.widget(2), StockPage)

    def test_item_and_supplier_previews_show_real_numbers(self):
        from PySide6.QtWidgets import QLabel
        from morv.ui.inventory_page import ItemsPage
        from morv.ui.suppliers_page import SuppliersPage
        items_page = self.destroy_on_cleanup(ItemsPage(self.session))
        items_page.show_preview_id(self.tire)
        texts = " ".join(lb.text() for lb in items_page.preview_body.findChildren(QLabel))
        self.assertIn("الرصيد", texts)
        self.assertIn("القيمة الدفترية", texts)
        sup_page = self.destroy_on_cleanup(SuppliersPage(self.session))
        sup_page.show_preview_id(self.sup)
        texts = " ".join(lb.text() for lb in sup_page.preview_body.findChildren(QLabel))
        self.assertIn("فواتير الشراء", texts)
        self.assertIn("1", texts)


if __name__ == "__main__":
    unittest.main()
