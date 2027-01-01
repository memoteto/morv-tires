"""Stock adjustment dialogs: review before approval, cost rules shown, history with reversal."""
import os
import shutil
import tempfile
import unittest

from PySide6.QtCore import QItemSelectionModel
from pathlib import Path

from tests.qt_app import get_app, require_qt


@require_qt()
class StockAdjustmentDialogsUiTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import purchasing, users
        from morv.infra.db.bootstrap import open_main_db
        from morv.infra.purchasing import PurchaseLine
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.session = Session(self.con, self.admin)
        self.app = get_app()
        sup = self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) "
                               "VALUES ('مورد وهمي','مورد وهمي','01000000001') RETURNING id").fetchone()[0]
        self.tire = self.item("TR-1")
        self.fresh = self.item("TR-2")
        purchasing.post_invoice(self.con, self.admin, request_key="ui-buy-0001", supplier_id=sup,
                                supplier_invoice_no="S-1", invoice_date="2026-11-01",
                                lines=[PurchaseLine(self.tire, 4, 100000, "2324")])

    def item(self, code):
        return self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('tire',?,?,?,100,100,100) RETURNING id", (code, code, code.lower())).fetchone()[0]

    def dialog(self, item_id):
        from morv.ui.stock_adjustment_dialogs import StockAdjustmentDialog
        from morv.ui.widgets import dispose
        dlg = StockAdjustmentDialog(self.session, item_id)
        self.addCleanup(dispose, dlg, self.app)
        return dlg

    def test_posting_needs_a_review_first(self):
        dlg = self.dialog(self.tire)
        dlg.reason.setText("جرد شهري")
        dlg.add_line()
        self.assertFalse(dlg.post_btn.isEnabled())
        dlg.save()
        self.assertIsNone(dlg.saved)
        dlg.review()
        self.assertTrue(dlg.post_btn.isEnabled())
        self.assertIn("5270", " ".join(row[0] for row in dlg.journal_model.rows))
        dlg.save()
        self.assertEqual(dlg.saved.loss_total, 100000)

    def test_a_stopped_item_never_opens_the_dialog_on_another_item(self):
        from morv.infra import items
        items.set_active(self.con, self.admin, self.tire, False)         # stopping an item with stock is allowed
        dlg = self.dialog(self.tire)
        self.assertIsNone(dlg.item.currentData())                          # not the first item that is left
        self.assertIn("موقوف", dlg.notice.text())
        dlg.reason.setText("جرد شهري")
        dlg.add_line()
        dlg.review()
        self.assertEqual(dlg.lines, [])
        self.assertFalse(dlg.post_btn.isEnabled())
        dlg.save()
        self.assertIsNone(dlg.saved)
        self.assertEqual(self.con.execute("SELECT count(*) FROM stock_adjustments").fetchone()[0], 0)

    def test_the_review_shows_the_entry_the_post_books_when_a_writedown_is_released(self):
        from morv.core.money import fmt
        from morv.infra import inventory_writedowns as nw
        from morv.infra import settings
        settings.put(self.con, "inventory.nrv_enabled", "1")
        layer = self.con.execute("SELECT id FROM cost_layers WHERE item_id=?", (self.tire,)).fetchone()[0]
        draft = nw.prepare(self.con, self.admin, request_key="nw-ui-0001", valuation_date="2026-11-05",
                           reason="هبوط السوق", basis="عروض", lines=[nw.LineIn(layer, 80000, 0)])
        nw.approve(self.con, self.admin, writedown_id=draft.id)       # 4 x 1,000.00 written down to 800.00 each
        dlg = self.dialog(self.tire)
        dlg.reason.setText("جرد شهري")
        dlg.review()
        shown = {row[0][:4]: row[1:] for row in dlg.journal_model.rows}
        dlg.save()
        posted = self.con.execute(
            "SELECT l.account_code, l.debit, l.credit FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id "
            "WHERE e.source_type = 'stock_adjustment' ORDER BY l.line_no").fetchall()
        self.assertEqual(sorted(code for code, _d, _c in posted), ["1410", "1490", "5270"])
        self.assertEqual(shown, {code: (fmt(debit) if debit else "—", fmt(credit) if credit else "—")
                                 for code, debit, credit in posted})
        self.assertEqual((shown["5270"], shown["1490"]), (("800.00", "—"), ("200.00", "—")))

    def test_a_typed_item_that_was_not_added_is_not_left_out_of_the_review_unnoticed(self):
        dlg = self.dialog(self.tire)
        dlg.reason.setText("جرد شهري")
        dlg.add_line()
        dlg.review()
        self.assertTrue(dlg.post_btn.isEnabled())
        dlg.item.setCurrentIndex(dlg.item.findData(self.fresh))        # typed, but the add button was not pressed
        dlg.direction.setCurrentIndex(dlg.direction.findData("gain"))
        dlg.qty.setText("2")
        dlg.cost.setText("500.00")
        dlg.review()
        self.assertEqual([x.item_id for x in dlg.lines], [self.tire])
        self.assertFalse(dlg.post_btn.isEnabled(), "an old review must not stay approvable")
        self.assertIn("لم يُضف", dlg.notice.text())
        dlg.add_line()
        dlg.review()
        self.assertEqual([x.item_id for x in dlg.lines], [self.tire, self.fresh])
        self.assertTrue(dlg.post_btn.isEnabled())
        dlg.save()
        self.assertEqual((dlg.saved.loss_total, dlg.saved.gain_total), (100000, 100000))

    def test_a_database_failure_while_saving_shows_a_notice_and_a_retry_posts_once(self):
        import sqlite3
        from unittest import mock

        from morv.infra import stock_adjustments
        dlg = self.dialog(self.tire)
        dlg.reason.setText("جرد شهري")
        dlg.add_line()
        dlg.review()
        with mock.patch.object(stock_adjustments, "post_adjustment",
                               side_effect=sqlite3.OperationalError("database is locked")):
            dlg.save()
        self.assertIsNone(dlg.saved)
        self.assertIn("لم يُحفظ شيء", dlg.notice.text())
        self.assertTrue(dlg.post_btn.isEnabled(), "the review is still valid for a retry")
        dlg.save()
        dlg.save()
        count = self.con.execute("SELECT count(*) FROM stock_adjustments").fetchone()[0]
        self.assertEqual(count, 1)

    def test_review_without_the_cost_right_shows_no_cost_figure_but_still_posts(self):
        from morv.infra import users
        from morv.ui.session import Session
        keeper = users.create_user(self.con, self.admin, "keeper", "أمين مخزن", "Keeper12345", "cashier")
        users.set_permission(self.con, self.admin, keeper.id, "stock.adjust", True)
        self.assertFalse(users.has_permission(self.con, keeper, "items.cost_view"))
        self.assertFalse(users.has_permission(self.con, keeper, "purchases.post"))

        def reviewed(session):
            self.session = session
            dlg = self.dialog(self.tire)
            dlg.reason.setText("جرد شهري")
            dlg.add_line()
            dlg.review()
            cells = [str(c) for row in dlg.line_model.rows + dlg.journal_model.rows for c in row]
            return dlg, cells + [label.text() for label in dlg.total_labels]

        dlg, cells = reviewed(Session(self.con, keeper))
        self.assertEqual([c for c in cells if "1,000.00" in c], [], "the FIFO cost is visible without the right")
        self.assertTrue(dlg.totals.isHidden())
        self.assertTrue(dlg.post_btn.isEnabled())
        dlg.save()
        self.assertEqual(dlg.saved.loss_total, 100000)         # posting is unchanged, at the real cost
        _dlg, cells = reviewed(Session(self.con, self.admin))
        self.assertTrue([c for c in cells if "1,000.00" in c], "a cost viewer lost the figures")

    def test_a_stale_preview_names_the_costs_only_to_a_user_who_may_see_them(self):
        from morv.core.sales_rules import Payment
        from morv.infra import purchasing, sales, users
        from morv.infra.purchasing import PurchaseLine
        from morv.infra.sales import SaleLineIn
        from morv.ui.session import Session
        purchasing.post_invoice(self.con, self.admin, request_key="ui-buy-0002", supplier_id=1,
                                supplier_invoice_no="S-2", invoice_date="2026-11-02",
                                lines=[PurchaseLine(self.tire, 4, 150000, "2424")])
        keeper = users.create_user(self.con, self.admin, "keeper", "أمين مخزن", "Keeper12345", "cashier")
        users.set_permission(self.con, self.admin, keeper.id, "stock.adjust", True)
        dialogs = {}
        for name, user in (("hidden", keeper), ("shown", self.admin)):
            self.session = Session(self.con, user)
            dlg = self.dialog(self.tire)
            dlg.date.setText("2026-11-10")
            dlg.reason.setText("جرد شهري")
            dlg.add_line()
            dlg.review()
            dialogs[name] = dlg
        sales.post_sale(self.con, self.admin, request_key="ui-sale-0001", customer_id=None,
                        lines=[SaleLineIn(self.tire, 4, 200000)],
                        payments=[Payment("cash", 800000, received=800000)], sale_date="2026-11-05")
        seen = {}
        for name, dlg in dialogs.items():
            dlg.save()
            self.assertIsNone(dlg.saved)
            seen[name] = dlg.notice.text()
        self.assertEqual(seen["hidden"], "تغيّر المخزون منذ المعاينة، أعد المعاينة")
        self.assertIn("1,000.00", seen["shown"])
        self.assertIn("1,500.00", seen["shown"])

    def test_history_hides_the_cost_figures_from_a_user_without_the_cost_right(self):
        from morv.infra import users
        from morv.ui.session import Session
        from morv.ui.stock_adjustment_dialogs import AdjustmentsHistoryDialog
        from morv.ui.widgets import dispose
        dlg = self.dialog(self.tire)
        dlg.reason.setText("جرد شهري")
        dlg.add_line()
        dlg.review()
        dlg.save()
        keeper = users.create_user(self.con, self.admin, "keeper", "أمين مخزن", "Keeper12345", "cashier")
        users.set_permission(self.con, self.admin, keeper.id, "stock.adjust", True)

        def texts(session):
            hist = AdjustmentsHistoryDialog(session)
            self.addCleanup(dispose, hist, self.app)
            model = hist.model
            shown = [str(model.data(model.index(r, c))) for r in range(model.rowCount())
                     for c in range(model.columnCount())]
            return hist, shown + [r.details for r in hist._records(self.con)]

        hist, shown = texts(Session(self.con, keeper))
        self.assertEqual(hist.model.rowCount(), 1)
        self.assertEqual([t for t in shown if "1,000.00" in t or "100000" in t], [], "the shortfall is visible")
        _hist, full = texts(self.session)
        self.assertTrue([t for t in full if "1,000.00" in t], "a cost viewer lost the figures")

    def test_a_gain_without_a_cost_reference_asks_for_a_manual_cost(self):
        dlg = self.dialog(self.fresh)
        dlg.direction.setCurrentIndex(dlg.direction.findData("gain"))
        dlg.reason.setText("زيادة وُجدت")
        dlg.review()
        self.assertFalse(dlg.post_btn.isEnabled())
        self.assertIn("تكلفة", dlg.notice.text())
        dlg2 = self.dialog(self.fresh)
        dlg2.direction.setCurrentIndex(dlg2.direction.findData("gain"))
        dlg2.cost.setText("500.00")
        dlg2.reason.setText("زيادة وُجدت")
        dlg2.review()
        self.assertTrue(dlg2.post_btn.isEnabled())
        self.assertIn("4220", " ".join(row[0] for row in dlg2.journal_model.rows))
        dlg2.save()
        self.assertEqual(dlg2.saved.gain_total, 50000)

    def test_history_lists_the_adjustment_and_reverses_it(self):
        from morv.infra import stock_adjustments
        from morv.infra.stock_adjustments import AdjustLine
        from morv.ui.stock_adjustment_dialogs import AdjustmentsHistoryDialog, ReverseAdjustmentDialog
        from morv.ui.widgets import dispose
        r = stock_adjustments.post_adjustment(self.con, self.admin, request_key="adj-ui-0001", adjust_date=None,
                                              reason="جرد", lines=[AdjustLine(self.tire, "loss", 1)])
        hist = AdjustmentsHistoryDialog(self.session)
        self.addCleanup(dispose, hist, self.app)
        self.assertEqual(hist.model.rowCount(), 1)
        self.assertFalse(hist.reverse_btn.isEnabled())
        hist.view.selectionModel().select(
                            hist.proxy.index(0, 0), QItemSelectionModel.SelectionFlag.ClearAndSelect |
                            QItemSelectionModel.SelectionFlag.Rows)
        self.assertTrue(hist.reverse_btn.isEnabled())
        rev = ReverseAdjustmentDialog(self.session, r.id)
        self.addCleanup(dispose, rev, self.app)
        rev.reason.setText("خطأ في العد")
        rev.save()
        self.assertIsNotNone(rev.saved)
        hist._fill()
        self.assertEqual(hist.model.rowCount(), 2)
        self.assertFalse(hist.reverse_btn.isEnabled())
