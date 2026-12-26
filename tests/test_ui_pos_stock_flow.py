"""POS integration tests from item selection to posted stock, FIFO and ledger entries."""
from morv.ui.notifications import Toast
from morv.core.text import norm_ar
from morv.infra import customer_receipts, inventory, ledger, lot_prices, purchasing, suppliers

from tests.qt_app import require_qt
from tests.test_ui_pos_customer_lookup import PosFixture


@require_qt()
class PosStockFlowTest(PosFixture):
    def setUp(self):
        from unittest import mock
        super().setUp()
        # These stock/price scenarios sell without receiving old batteries.
        self.enterContext(mock.patch("morv.ui.pos_page.ask_forgotten_old_battery", return_value="none"))
        # A real refusal dialog would block the test run in exec(); tests read what it was asked to show.
        shown = mock.patch("morv.ui.pos_page.show_guidance", return_value=False)
        self.guidance_shown = shown.start()
        self.addCleanup(shown.stop)
        # The generic refusal helper looks the function up in its own module, so patch that name too.
        generic = mock.patch("morv.ui.guidance_dialog.show_guidance", new=self.guidance_shown)
        generic.start()
        self.addCleanup(generic.stop)
        self.ids = {}
        for kind, code, name, barcode, price in (
            ("tire", "TR-FLOW", "إطار تجريبي 205/60R16", "12345678", 150000),
            ("battery", "BT-FLOW", "بطارية تجريبية 70 أمبير", "87654321", 200000),
            ("service", "SV-FLOW", "خدمة تجريبية", "11223344", 25000),
        ):
            self.ids[kind] = self.con.execute(
                "INSERT INTO items (kind,code,name,name_norm,barcode,price_retail,price_wholesale,price_super) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (kind, code, name, norm_ar(name), barcode, price, price, price)).lastrowid
        supplier = suppliers.create(self.con, self.session.user,
                                    suppliers.Supplier(None, "مورد تجريبي", "01012345678"))
        # Physical DOT order deliberately differs from financial FIFO order.
        for key, lines in (
            ("pos-flow-buy-1", [purchasing.PurchaseLine(self.ids["tire"], 2, 80000, "2424"),
                                purchasing.PurchaseLine(self.ids["battery"], 2, 120000)]),
            ("pos-flow-buy-2", [purchasing.PurchaseLine(self.ids["tire"], 3, 90000, "2324")]),
        ):
            purchasing.post_invoice(self.con, self.session.user, request_key=key,
                                    supplier_id=supplier.id, supplier_invoice_no=key,
                                    invoice_date="2026-11-01", lines=lines)
        self.assertEqual(inventory.book_value(self.con), 670000)
        self.assertEqual(inventory.reconcile(self.con), [])

    def key(self, field, name):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        QTest.keyClick(field, getattr(Qt.Key, "Key_" + name))
        self.app.processEvents()

    def add_item(self, form, kind, query, qty, *, barcode=False):
        search = form.item_search
        count = len(form._rows)
        search.setFocus()
        search.setText(query)
        if not barcode:
            form._do_item_search()
            self.assertEqual(form._item_popup._layout.count(), 2)
            self.key(search, "Down")
        self.key(search, "Return")
        self.assertEqual(len(form._rows), count + 1)
        row = form._rows[-1]
        self.assertEqual(row["item_id"], self.ids[kind])
        row["qty_spin"].setValue(qty)
        return row

    def snapshot(self):
        tables = ("sales", "sale_lines", "sale_payments", "journal_entries", "journal_lines",
                  "stock_issues", "stock_lots", "stock_movements", "cost_layers",
                  "cost_allocations", "audit_log")
        return {t: self.con.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in tables}

    def assert_balances(self, expected):
        for code, amount in expected.items():
            self.assertEqual(ledger.account_balance(self.con, code), amount, code)
        self.assertEqual(inventory.reconcile(self.con), [])
        self.assertFalse(self.con.in_transaction)

    def shortcut(self, form, key):
        from PySide6.QtGui import QShortcut
        found = [s for s in form.findChildren(QShortcut) if s.key().toString() == key]
        self.assertEqual(len(found), 1, key)
        return found[0]

    def test_f10_posts_and_prints_and_f9_only_posts(self):
        from unittest import mock
        form = self.page()
        with mock.patch.object(form, "post") as post:
            self.shortcut(form, "F10").activated.emit()
            post.assert_called_once_with(and_print=True)
            post.reset_mock()
            self.shortcut(form, "F9").activated.emit()
            post.assert_called_once_with()

    def test_f6_focuses_the_quantity_of_the_last_row_and_is_inert_without_rows(self):
        form = self.page()
        self.shortcut(form, "F6").activated.emit()
        self.add_item(form, "service", "SV-FLOW", 1)
        last = self.add_item(form, "service", "SV-FLOW", 2)
        self.shortcut(form, "F6").activated.emit()
        self.assertTrue(last["qty_spin"].hasFocus())

    def test_focus_returns_to_the_search_box_after_a_successful_sale(self):
        form = self.page()
        self.add_item(form, "service", "SV-FLOW", 1)
        form.pay1_received.setText("250.00")
        form.pay1_received.setFocus()
        form.post_btn.click()
        self.assertIsNotNone(form.posted, form.notice.text())
        self.assertTrue(form.item_search.hasFocus())

    def test_keyboard_row_navigation_delete_and_cancel_preserve_draft(self):
        from unittest.mock import patch
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        form = self.page()
        first = self.add_item(form, "service", "SV-FLOW", 1)
        second = self.add_item(form, "battery", "BT-FLOW", 1)
        third = self.add_item(form, "tire", "TR-FLOW", 1)
        before = self.snapshot()
        request = form._request_key
        second["price_edit"].setFocus()
        QTest.keyClick(second["price_edit"], Qt.Key.Key_Up, Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(first["qty_spin"].hasFocus())
        QTest.keyClick(first["qty_spin"], Qt.Key.Key_Down, Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(second["qty_spin"].hasFocus())
        with patch("morv.ui.pos_page.ask", return_value=False) as ask:
            QTest.keyClick(second["qty_spin"], Qt.Key.Key_Delete, Qt.KeyboardModifier.ControlModifier)
            ask.assert_called_once()
        self.assertEqual(len(form._rows), 3)
        self.assertIs(form._rows[1], second)
        with patch("morv.ui.pos_page.ask", return_value=True) as ask:
            QTest.keyClick(second["qty_spin"], Qt.Key.Key_Delete, Qt.KeyboardModifier.ControlModifier)
            ask.assert_called_once()
        self.assertEqual(len(form._rows), 2)
        self.assertIs(form._rows[0], first)
        self.assertIs(form._rows[1], third)
        self.assertTrue(third["qty_spin"].hasFocus())
        self.assertEqual(form._request_key, request)
        self.assertEqual(self.snapshot(), before)

    def test_keyboard_delete_ignores_non_row_and_busy_or_changed_row(self):
        from unittest.mock import patch
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        form = self.page()
        row = self.add_item(form, "service", "SV-FLOW", 1)
        before = self.snapshot()
        form.item_search.setFocus()
        with patch("morv.ui.pos_page.ask") as ask:
            QTest.keyClick(form.item_search, Qt.Key.Key_Delete, Qt.KeyboardModifier.ControlModifier)
            row["qty_spin"].setFocus()
            form._busy = True
            QTest.keyClick(row["qty_spin"], Qt.Key.Key_Delete, Qt.KeyboardModifier.ControlModifier)
            form._busy = False
            ask.assert_not_called()

        def changed(*args, **kwargs):
            row["qty_spin"].setValue(2)
            return True

        with patch("morv.ui.pos_page.ask", side_effect=changed):
            QTest.keyClick(row["qty_spin"], Qt.Key.Key_Delete, Qt.KeyboardModifier.ControlModifier)
        self.assertIs(form._rows[0], row)
        self.assertEqual(row["qty_spin"].value(), 2)
        self.assertEqual(self.snapshot(), before)

    def test_cash_enter_only_moves_focus_then_f9_posts_once(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        form = self.page()
        self.assertTrue(form.item_search.hasFocus())
        self.add_item(form, "service", "SV-FLOW", 1)
        before = self.snapshot()
        form.pay1_received.setFocus()
        QTest.keyClicks(form.pay1_received, "250.00")
        QTest.keyClick(form.pay1_received, Qt.Key.Key_Return)
        self.assertTrue(form.post_btn.hasFocus())
        self.assertEqual(self.snapshot(), before)
        self.assertIsNone(form.posted)
        QTest.keyClick(form.post_btn, Qt.Key.Key_F9)
        self.app.processEvents()
        self.assertIsNotNone(form.posted, form.notice.text())
        self.assertEqual(form.posted.total, 25000)
        self.assertTrue(form.item_search.hasFocus())
        QTest.keyClick(form.item_search, Qt.Key.Key_F9)
        self.assertEqual(self.con.execute("SELECT count(*) FROM sales").fetchone()[0], 1)
        self.assert_balances({"1110": 25000, "4130": -25000, "1410": 670000})

    def test_dot_picker_keyboard_selection_reason_and_approval(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from morv.ui import dot_pick_dialog
        from PySide6.QtWidgets import QApplication
        from tests.qt_app import own_widget, wait_until

        form = self.page()
        row = self.add_item(form, "tire", "TR-FLOW", 1)
        lots, free, auto = form._row_stock(row)
        dlg = own_widget(self, dot_pick_dialog.DotPickDialog(
            self.session, lots, free, None, auto, lambda _lot: 150000, parent=form))
        dlg.show()
        self.app.processEvents()
        self.assertEqual(dlg._chosen(), auto)
        dlg.view.setFocus()
        QTest.keyClick(dlg.view, Qt.Key.Key_Down)
        self.assertEqual(dlg._chosen(), self.lot_of("2424"))
        QTest.keyClick(dlg.view, Qt.Key.Key_Return)
        self.assertTrue(dlg.isVisible())
        self.assertIsNone(dlg.result_lot)
        QTest.keyClick(dlg.view, Qt.Key.Key_Tab)
        # hasFocus() and the Ctrl+S window shortcut need the active window, which Windows only grants explicitly.
        QApplication.setActiveWindow(dlg)
        self.assertTrue(wait_until(dlg.isActiveWindow))
        self.assertTrue(dlg.reason.hasFocus())
        QTest.keyClicks(dlg.reason, "DOT request")
        QTest.keyClick(dlg.reason, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual((dlg.result_lot, dlg.result_reason), (self.lot_of("2424"), "DOT request"))
        self.assertFalse(dlg.isVisible())

    def test_mixed_invoice_split_payment_discounts_dot_and_fifo(self):
        form = self.page()
        tire = self.add_item(form, "tire", "12345678", 3, barcode=True)
        self.add_item(form, "battery", "BT-FLOW", 1)
        self.add_item(form, "service", "SV-FLOW", 2)
        tire["disc_edit"].setText("100.00")
        form.invoice_disc.setText("69.00")
        self.assertEqual(form.total_minor(), 683100)
        form.split_btn.setChecked(True)
        form.pay2_method.setCurrentIndex(form.pay2_method.findData("card"))
        form.pay1_amount.setText("3000.00")
        form.pay2_amount.setText("3831.00")
        form.pay1_received.setText("3100.00")
        form.pay2_ref.setText("QA-CARD")
        form.post_btn.click()
        self.assertIsNotNone(form.posted, form.notice.text())
        sid = form.posted.id
        self.assertEqual(form.posted.total, 683100)
        self.assertEqual(self.con.execute(
            "SELECT subtotal,line_discount,invoice_discount,total FROM sales WHERE id=?", (sid,)
        ).fetchone(), (700000, 10000, 6900, 683100))
        self.assertEqual(self.con.execute(
            "SELECT item_id,qty,unit_price,line_discount,invoice_share,net_total "
            "FROM sale_lines WHERE sale_id=? ORDER BY line_no", (sid,)).fetchall(), [
                (self.ids["tire"], 3, 150000, 10000, 4400, 435600),
                (self.ids["battery"], 1, 200000, 0, 2000, 198000),
                (self.ids["service"], 2, 25000, 0, 500, 49500),
            ])
        self.assertEqual(self.con.execute(
            "SELECT method,amount,received,reference FROM sale_payments WHERE sale_id=? ORDER BY method", (sid,)
        ).fetchall(), [("card", 383100, None, "QA-CARD"), ("cash", 300000, 310000, None)])
        self.assertEqual(self.con.execute(
            "SELECT dot,qty_on_hand FROM stock_lots WHERE item_id=? ORDER BY id", (self.ids["tire"],)
        ).fetchall(), [("2424", 2), ("2324", 0)])
        self.assertEqual(self.con.execute(
            "SELECT qty_remaining,cost_remaining FROM cost_layers WHERE item_id=? ORDER BY id", (self.ids["tire"],)
        ).fetchall(), [(0, 0), (2, 180000)])
        self.assertEqual(self.con.execute(
            "SELECT item_id,qty,cost_total FROM stock_issues WHERE source_type='sale' AND source_id=? ORDER BY id",
            (sid,)).fetchall(), [(self.ids["tire"], 3, 250000), (self.ids["battery"], 1, 120000)])
        self.assertEqual(inventory.on_hand(self.con, self.ids["battery"]), 1)
        self.assertEqual(inventory.on_hand(self.con, self.ids["service"]), 0)
        self.assertEqual(inventory.book_value(self.con), 300000)
        self.assert_balances({"1110": 300000, "1220": 383100, "4110": -435600, "4120": -198000,
                              "4130": -49500, "5110": 250000, "5120": 120000, "1410": 300000})
        self.assertFalse(form._rows)
        self.assertEqual(form.pay1_method.currentData(), "cash")

    def test_price_changed_while_the_draft_is_open_is_shown_and_not_posted_silently(self):
        form = self.page()
        row = self.add_item(form, "tire", "TR-FLOW", 1)
        self.assertEqual(row["price_edit"].text(), "1500.00")
        form.pay1_received.setText("2000.00")
        self.con.execute("UPDATE items SET price_retail=165000 WHERE id=?", (self.ids["tire"],))
        form.refresh()
        before = self.snapshot()
        form.post_btn.click()
        self.app.processEvents()
        self.assertIsNone(form.posted)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(row["price_edit"].text(), "1650.00")
        self.assertIn("سعر", form.notice.text())
        form.post_btn.click()
        self.assertIsNotNone(form.posted, form.notice.text())
        self.assertEqual(form.posted.total, 165000)

    def _focused_qty(self, form, row):
        from PySide6.QtWidgets import QApplication
        from tests.qt_app import wait_until

        QApplication.setActiveWindow(form)
        self.assertTrue(wait_until(form.isActiveWindow))
        row["qty_spin"].setFocus()
        self.app.processEvents()
        self.assertTrue(row["qty_spin"].hasFocus())

    def _assert_mouse_price_review(self, kind, *, batch=False, vat=False, cancel=False):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from morv.infra import settings

        form = self.page(height=768)
        if vat:
            settings.put(self.con, "tax.enabled", "1")
            settings.put(self.con, "tax.rate", "1400")
            form.refresh()
            form.tax_inclusive.setChecked(False)
        code, new_price = {"tire": ("TR-FLOW", 165000), "battery": ("BT-FLOW", 225000),
                           "service": ("SV-FLOW", 30000)}[kind]
        row = self.add_item(form, kind, code, 1)
        form.pay1_received.setText("5000.00")
        self._focused_qty(form, row)
        shown = form.total_minor()
        if batch:
            lot_prices.set_prices(self.con, self.session.user, row["lot"], new_price, None, None)
        else:
            self.con.execute("UPDATE items SET price_retail=? WHERE id=?", (new_price, self.ids[kind]))
        form.refresh()
        before = self.snapshot()
        if cancel:
            QTest.mousePress(form.post_btn, Qt.MouseButton.LeftButton)
            QTest.mouseMove(form.post_btn, QPoint(-5, -5))
            QTest.mouseRelease(form.post_btn, Qt.MouseButton.LeftButton, pos=QPoint(-5, -5))
            self.app.processEvents()
            self.assertIsNone(form.posted)
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(form.total_minor(), shown)
        QTest.mouseClick(form.post_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertIsNone(form.posted, "The first mouse click must not post the new price")
        self.assertEqual(self.snapshot(), before)
        self.assertIn("سعر", form.notice.text())
        expected = new_price * 114 // 100 if vat else new_price
        self.assertEqual(form.total_minor(), expected)
        QTest.mouseClick(form.post_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertIsNotNone(form.posted, form.notice.text())
        self.assertEqual(form.posted.total, expected)
        self.assertEqual(self.con.execute("SELECT count(*) FROM sales").fetchone()[0], 1)
        self.assert_balances({"1110": expected})

    def test_mouse_approval_with_quantity_focus_rejects_changed_price(self):
        self._assert_mouse_price_review("tire")

    def test_canceled_mouse_approval_does_not_reprice(self):
        self._assert_mouse_price_review("tire", cancel=True)

    def test_mouse_approval_with_quantity_focus_rejects_changed_batch_price(self):
        self._assert_mouse_price_review("tire", batch=True)

    def test_mouse_approval_with_quantity_focus_rejects_changed_battery_price(self):
        self._assert_mouse_price_review("battery")

    def test_mouse_approval_with_quantity_focus_rejects_changed_service_price(self):
        self._assert_mouse_price_review("service")

    def test_mouse_approval_with_quantity_focus_rejects_changed_vat_total(self):
        self._assert_mouse_price_review("tire", vat=True)

    def test_mouse_approval_keeps_typed_price(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        form = self.page(height=768)
        row = self.add_item(form, "tire", "TR-FLOW", 1)
        row["price_edit"].setText("1550.00")
        form.pay1_received.setText("2000.00")
        self._focused_qty(form, row)
        self.con.execute("UPDATE items SET price_retail=165000 WHERE id=?", (self.ids["tire"],))
        QTest.mouseClick(form.post_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertIsNotNone(form.posted, form.notice.text())
        self.assertEqual(form.posted.total, 155000)
        self.assert_balances({"1110": 155000})

    def test_mouse_approval_refuses_incomplete_quantity_text(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        form = self.page(height=768)
        row = self.add_item(form, "service", "SV-FLOW", 1)
        form.pay1_received.setText("500.00")
        spin = row["qty_spin"]
        self._focused_qty(form, row)
        spin.selectAll()
        QTest.keyClick(spin.lineEdit(), Qt.Key.Key_Backspace)
        self.assertFalse(spin.hasAcceptableInput())
        before = self.snapshot()
        QTest.mouseClick(form.post_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertIsNone(form.posted)
        self.assertEqual(self.snapshot(), before)
        self.assertIn("الكمية", form.notice.text())
        QTest.keyClicks(spin.lineEdit(), "2")
        self.assertTrue(spin.hasAcceptableInput())
        QTest.mouseClick(form.post_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertIsNotNone(form.posted, form.notice.text())
        self.assertEqual(form.posted.total, 50000)
        self.assert_balances({"1110": 50000})

    def test_mouse_approval_interprets_pending_valid_quantity_before_review(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        form = self.page(height=768)
        row = self.add_item(form, "service", "SV-FLOW", 1)
        form.pay1_received.setText("500.00")
        spin = row["qty_spin"]
        # Recreate valid text which the spin box has not yet committed to its value.
        spin.setKeyboardTracking(False)
        self._focused_qty(form, row)
        spin.selectAll()
        QTest.keyClicks(spin.lineEdit(), "2")
        self.assertTrue(spin.hasAcceptableInput())
        self.assertEqual(spin.value(), 1)
        before = self.snapshot()
        QTest.mouseClick(form.post_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertIsNone(form.posted)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(spin.value(), 2)
        self.assertEqual(form.total_minor(), 50000)
        QTest.mouseClick(form.post_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertIsNotNone(form.posted, form.notice.text())
        self.assertEqual(form.posted.total, 50000)
        self.assert_balances({"1110": 50000})

    def _assert_approval_path_reviews_price(self, method):
        from unittest.mock import patch
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        form = self.page(height=768)
        row = self.add_item(form, "tire", "TR-FLOW", 1)
        form.pay1_received.setText("2000.00")
        self._focused_qty(form, row)
        self.con.execute("UPDATE items SET price_retail=165000 WHERE id=?", (self.ids["tire"],))
        before = self.snapshot()

        def approve():
            if method == "print_mouse":
                QTest.mouseClick(form.post_print_btn, Qt.MouseButton.LeftButton)
            else:
                QTest.keyClick(row["qty_spin"].lineEdit(), getattr(Qt.Key, "Key_" + method))
            self.app.processEvents()

        with patch.object(form, "_print_posted") as print_posted:
            approve()
            self.assertIsNone(form.posted)
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(form.total_minor(), 165000)
            print_posted.assert_not_called()
            approve()
            self.assertIsNotNone(form.posted, form.notice.text())
            self.assertEqual(form.posted.total, 165000)
            if method in ("print_mouse", "F10"):
                print_posted.assert_called_once_with(form.posted.id)
            else:
                print_posted.assert_not_called()
        self.assert_balances({"1110": 165000})

    def test_mouse_approval_print_path_reviews_price(self):
        self._assert_approval_path_reviews_price("print_mouse")

    def test_f9_approval_with_quantity_focus_reviews_price(self):
        self._assert_approval_path_reviews_price("F9")

    def test_f10_approval_with_quantity_focus_reviews_price(self):
        self._assert_approval_path_reviews_price("F10")

    def _assert_mouse_approval_reads_pending_discount(self, field_name):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        form = self.page(height=768)
        row = self.add_item(form, "service", "SV-FLOW", 1)
        form.pay1_received.setText("300.00")
        field = row["disc_edit"] if field_name == "line" else form.invoice_disc
        field.setFocus()
        field.selectAll()
        QTest.keyClicks(field, "25.00")
        self.assertTrue(field.hasFocus())
        self.assertEqual(form.total_minor(), 22500)
        QTest.mouseClick(form.post_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertIsNotNone(form.posted, form.notice.text())
        self.assertEqual(form.posted.total, 22500)
        self.assert_balances({"1110": 22500})

    def test_mouse_approval_reads_pending_line_discount(self):
        self._assert_mouse_approval_reads_pending_discount("line")

    def test_mouse_approval_reads_pending_invoice_discount(self):
        self._assert_mouse_approval_reads_pending_discount("invoice")

    def test_mouse_approval_reads_cash_after_price_review(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        form = self.page(height=768)
        self.add_item(form, "service", "SV-FLOW", 1)
        form.pay1_received.setFocus()
        QTest.keyClicks(form.pay1_received, "260.00")
        self.assertEqual(form.total_minor(), 25000)
        self.con.execute("UPDATE items SET price_retail=30000 WHERE id=?", (self.ids["service"],))
        before = self.snapshot()
        QTest.mouseClick(form.post_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertIsNone(form.posted)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(form.total_minor(), 30000)
        QTest.mouseClick(form.post_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertIsNone(form.posted, "Insufficient cash must still refuse the reviewed price")
        self.assertEqual(self.snapshot(), before)
        form.pay1_received.setFocus()
        form.pay1_received.selectAll()
        QTest.keyClicks(form.pay1_received, "350.00")
        QTest.mouseClick(form.post_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertIsNotNone(form.posted, form.notice.text())
        self.assertEqual(form.posted.total, 30000)
        self.assertEqual(self.con.execute("SELECT amount,received FROM sale_payments").fetchone(),
                         (30000, 35000))
        self.assert_balances({"1110": 30000})

    def test_short_stock_rolls_back_prior_line_then_retry_posts_once(self):
        form = self.page()
        self.add_item(form, "tire", "TR-FLOW", 1)
        battery = self.add_item(form, "battery", "BT-FLOW", 3)
        form.pay1_received.setText("7500.00")
        before = self.snapshot()
        key = form._request_key
        layout = (form.size(), form.post_btn.geometry(), form.item_search.geometry(), form._rows[0]["widget"].geometry())
        shown = self.guidance_shown
        form.post_btn.click()
        self.app.processEvents()
        self.assertEqual((form.size(), form.post_btn.geometry(), form.item_search.geometry(),
                          form._rows[0]["widget"].geometry()), layout, "the refusal must not move the page")
        self.assertIsNone(form.posted)
        shown.assert_called_once()
        refusal = shown.call_args.args[1]
        self.assertEqual((refusal.kind, refusal.window_title, refusal.headline, refusal.subject),
                         ("error", "تعذّر اعتماد الفاتورة", "الكمية المتاحة غير كافية", "بطارية تجريبية 70 أمبير"))
        self.assertEqual([(f.label, f.value, f.emphasis) for f in refusal.facts],
                         [("المتاح", "2", False), ("المطلوب", "3", False), ("العجز", "1", True)])
        self.assertIn("خفّض الكمية إلى 2", refusal.action)
        self.assertEqual(form.notice.text(), "", "the refusal belongs to the dialog, not to the page")
        self.assertTrue(battery["qty_spin"].hasFocus())
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(form._request_key, key)
        self.assertEqual(len(form._rows), 2)
        self.assertTrue(form.post_btn.isEnabled())
        self.assertFalse(self.con.in_transaction)
        battery["qty_spin"].setValue(2)
        form.pay1_received.setText("5500.00")
        form.post_btn.click()
        self.assertIsNotNone(form.posted, form.notice.text())
        self.assertEqual(form.posted.total, 550000)
        self.assertEqual(inventory.on_hand(self.con, self.ids["tire"]), 4)
        self.assertEqual(inventory.on_hand(self.con, self.ids["battery"]), 0)
        self.assertEqual(self.con.execute("SELECT count(*) FROM sales").fetchone()[0], 1)
        self.assertEqual(self.con.execute("SELECT request_key FROM sales").fetchone()[0], key)
        self.assertNotEqual(form._request_key, key)
        after = self.snapshot()
        form.post_btn.click()
        self.assertEqual(self.snapshot(), after)
        self.assert_balances({"1110": 550000, "5110": 80000, "5120": 240000, "1410": 350000})

    def test_partial_credit_sale_posts_debt_and_stock_cost(self):
        cid = self.con.execute(
            "INSERT INTO customers (name,name_norm,mobile,credit_limit) "
            "VALUES ('عميل تجريبي','عميل تجريبي','01000000021',200000) RETURNING id").fetchone()[0]
        form = self.page()
        form.customer.setText("01000000021")
        form.customer.accept_query()
        self.assertEqual(form._customer[0], cid)
        self.add_item(form, "tire", "TR-FLOW", 2)
        self.add_item(form, "service", "SV-FLOW", 1)
        self.assertEqual(form.total_minor(), 325000)
        form.split_btn.setChecked(True)
        form.pay2_method.setCurrentIndex(form.pay2_method.findData("credit"))
        form.pay1_amount.setText("1250.00")
        form.pay1_received.setText("1250.00")
        form.post_btn.click()
        self.assertIsNotNone(form.posted, form.notice.text())
        self.assertEqual(self.con.execute("SELECT customer_id,total FROM sales").fetchone(), (cid, 325000))
        self.assertEqual(self.con.execute(
            "SELECT method,amount,received FROM sale_payments ORDER BY method"
        ).fetchall(), [("cash", 125000, 125000), ("credit", 200000, None)])
        self.assertEqual(customer_receipts.customer_balance(self.con, cid), 200000)
        self.assertEqual(inventory.on_hand(self.con, self.ids["tire"]), 3)
        self.assert_balances({"1110": 125000, "1310": 200000, "4110": -300000,
                              "4130": -25000, "5110": 160000, "1410": 510000})


    def lots(self):
        return inventory.available_lots(self.con, self.ids["tire"])

    def lot_of(self, dot):
        return [lot for lot in self.lots() if lot[2] == dot][0][0]

    def rows_of(self, form, kind):
        return [r for r in form._rows if r["item_id"] == self.ids[kind]]

    def test_the_dot_cell_shows_the_suggested_batch_and_a_dash_where_none_applies(self):
        from PySide6.QtCore import Qt
        form = self.page()
        tyre = self.add_item(form, "tire", "إطار", 1)
        battery = self.add_item(form, "battery", "بطارية", 1)
        service = self.add_item(form, "service", "خدمة", 1)
        self.assertIn("2324", tyre["dot_btn"].text(), "the oldest manufacture is suggested, not a generic word")
        self.assertTrue(tyre["dot_btn"].isEnabled())
        self.assertEqual(tyre["dot_btn"].focusPolicy(), Qt.FocusPolicy.StrongFocus)
        self.assertEqual(battery["dot_btn"].text(), "—")
        self.assertEqual(service["dot_btn"].text(), "—")
        self.assertFalse(battery["dot_btn"].isEnabled() or service["dot_btn"].isEnabled())
        self.assertEqual(form._line_table.headers[2].text(), "DOT")

    def test_a_quantity_beyond_one_batch_becomes_one_visible_row_per_batch(self):
        form = self.page()
        row = self.add_item(form, "tire", "إطار", 4)
        row["qty_spin"].editingFinished.emit()
        rows = self.rows_of(form, "tire")
        self.assertEqual([(r["qty_spin"].value(), r["lot"]) for r in rows],
                         [(3, self.lot_of("2324")), (1, self.lot_of("2424"))])
        self.assertIn("2424", rows[1]["dot_btn"].text())
        toast = form.window().findChild(Toast, "centralToast")
        self.assertIsNotNone(toast, "the split must be announced, never hidden")
        self.assertIn("قُسّمت", toast.title.text())
        self.assertIn("إطار", toast.details.text())                        # tied to the item it concerns
        self.assertEqual(form.notice.text(), "")                           # information, not a standing banner
        self.assertTrue(all("دفعات" in r["widget"].toolTip() for r in rows))
        lines, error = form._validate_lines()
        self.assertIsNone(error)
        self.assertEqual([(ln.qty, ln.picks) for ln in lines],
                         [(3, {self.lot_of("2324"): 3}), (1, {self.lot_of("2424"): 1})])

    def test_a_split_sale_posts_one_line_per_batch_without_changing_fifo(self):
        form = self.page()
        row = self.add_item(form, "tire", "إطار", 4)
        row["qty_spin"].editingFinished.emit()
        older, newer = self.lot_of("2324"), self.lot_of("2424")    # Emptied lots leave the list after posting
        form.pay1_received.setText("6000.00")
        form.post_btn.click()
        self.assertIsNotNone(form.posted, form.notice.text())
        self.assertEqual(self.con.execute("SELECT qty FROM sale_lines ORDER BY line_no").fetchall(), [(3,), (1,)])
        self.assertEqual({lot: q for lot, q in self.con.execute(
            "SELECT lot_id, -qty FROM stock_movements WHERE kind='issue'")},
            {older: 3, newer: 1})
        self.assertEqual(self.con.execute("SELECT sum(picked_non_oldest) FROM stock_movements").fetchone()[0], 0,
                         "following the automatic order is never an override")
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_a_manual_batch_reaches_the_posted_line_and_leaves_fifo_alone(self):
        form = self.page()
        row = self.add_item(form, "tire", "إطار", 1)
        newer = self.lot_of("2424")
        row["lot_id"], row["reason"] = newer, "طلب العميل DOT 2424"
        form._settle(row["item_id"])
        self.assertIn("2424", row["dot_btn"].text())
        lines, error = form._validate_lines()
        self.assertIsNone(error)
        self.assertEqual((lines[0].picks, lines[0].pick_reason), ({newer: 1}, "طلب العميل DOT 2424"))

    def test_a_manual_batch_with_more_than_it_holds_spills_the_rest_to_the_next_batch(self):
        form = self.page()
        row = self.add_item(form, "tire", "إطار", 3)
        row["lot_id"], row["reason"] = self.lot_of("2424"), "طلب العميل"
        form._settle(row["item_id"])
        rows = self.rows_of(form, "tire")
        self.assertEqual([(r["qty_spin"].value(), r["lot"]) for r in rows],
                         [(2, self.lot_of("2424")), (1, self.lot_of("2324"))])
        self.assertIsNone(rows[1]["reason"], "the spilled part follows the automatic order")

    def test_repeated_item_rows_never_claim_the_same_stock_twice(self):
        form = self.page()
        self.add_item(form, "tire", "إطار", 3)
        self.add_item(form, "tire", "إطار", 3)
        for item_id in {r["item_id"] for r in form._rows}:
            form._settle(item_id)
        used = {}
        for r in self.rows_of(form, "tire"):
            if r["lot"] is not None:
                used[r["lot"]] = used.get(r["lot"], 0) + r["qty_spin"].value()
        on_hand = {lot[0]: lot[4] for lot in self.lots()}
        self.assertTrue(all(used[k] <= on_hand[k] for k in used), (used, on_hand))
        form.post_btn.click()
        self.assertIsNone(form.posted, "6 tyres against a stock of 5 must be refused")
        self.guidance_shown.assert_called_once()
        self.assertEqual(form.notice.text(), "", "the refusal belongs to the dialog, not to the page")
        self.assertEqual(self.con.execute("SELECT count(*) FROM sales").fetchone()[0], 0)
        self.assertEqual(inventory.on_hand(self.con, self.ids["tire"]), 5)

    def test_removing_a_row_moves_the_freed_stock_to_the_rows_below(self):
        form = self.page()
        first = self.add_item(form, "tire", "إطار", 3)
        second = self.add_item(form, "tire", "إطار", 2)
        form._settle(self.ids["tire"])
        self.assertEqual(second["lot"], self.lot_of("2424"))
        form._remove_row(first)
        self.assertEqual(second["lot"], self.lot_of("2324"))

    def test_reducing_a_row_merges_the_automatic_remainder_back(self):
        form = self.page()
        row = self.add_item(form, "tire", "إطار", 4)
        row["qty_spin"].editingFinished.emit()
        self.assertEqual(len(self.rows_of(form, "tire")), 2)
        row["qty_spin"].setValue(2)
        row["qty_spin"].editingFinished.emit()
        self.assertEqual([(r["qty_spin"].value(), r["lot"]) for r in self.rows_of(form, "tire")],
                         [(3, self.lot_of("2324"))])

    def test_the_menu_opens_for_a_quantity_above_stock_and_keeps_the_reason(self):
        from morv.infra import users
        from morv.ui import dot_pick_dialog
        users.set_permission(self.con, self.session.user, self.session.user.id, "stock.pick_lot", True)
        form = self.page()
        row = self.add_item(form, "tire", "إطار", 9)
        row["lot_id"], row["reason"] = self.lot_of("2424"), "طلب العميل"
        form._settle(row["item_id"])
        lots, free, auto = form._row_stock(self.rows_of(form, "tire")[0])
        dlg = dot_pick_dialog.DotPickDialog(self.session, lots, free, self.lot_of("2424"), auto,
                                            lambda _lot: 150000, "طلب العميل", form)
        self.assertEqual(dlg.reason.text(), "طلب العميل", "reopening must not forget why")
        self.assertTrue(dlg.reason_row.isVisibleTo(dlg))
        dlg.save()
        self.assertEqual((dlg.result_lot, dlg.result_reason), (self.lot_of("2424"), "طلب العميل"))

    def test_an_unexpected_failure_is_logged_and_shown_without_technical_names(self):
        from unittest import mock

        form = self.page()
        self.add_item(form, "service", "SV-FLOW", 1)
        form.pay1_received.setText("250.00")
        before = self.snapshot()
        with mock.patch("morv.ui.pos_page.sales.post_sale", side_effect=RuntimeError("secret-detail")), \
                self.assertLogs("morv", level="ERROR"):
            form.post_btn.click()
        self.assertIsNone(form.posted)
        self.guidance_shown.assert_called_once()
        shown = self.guidance_shown.call_args.args[1]
        self.assertEqual(form.notice.text(), "", "the failure belongs to the dialog, not to the page")
        self.assertIn("حدث خطأ غير متوقع", shown.headline)
        self.assertTrue(shown.action)
        self.assertNotIn("RuntimeError", shown.text())
        self.assertNotIn("secret-detail", shown.text())
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(form.post_btn.isEnabled())

    def test_a_quantity_above_all_stock_stays_one_row_and_is_refused_by_the_engine(self):
        form = self.page()
        row = self.add_item(form, "tire", "إطار", 9)
        row["qty_spin"].editingFinished.emit()
        self.assertEqual(len(self.rows_of(form, "tire")), 1, "a shortage is not a reason to invent rows")
        self.assertIsNone(row["lot"])
        form.pay1_received.setText("13500.00")
        form.post_btn.click()
        self.assertIsNone(form.posted)
        self.guidance_shown.assert_called_once()
        self.assertEqual(self.guidance_shown.call_args.args[1].facts[1].value, "9")
        self.assertEqual(self.con.execute("SELECT count(*) FROM sales").fetchone()[0], 0)

    def test_posting_asks_for_review_when_the_batches_had_to_be_redistributed(self):
        form = self.page()
        self.add_item(form, "tire", "إطار", 4)             # Typed, never committed with Enter
        form.pay1_received.setText("6000.00")
        form.post_btn.click()
        self.assertIsNone(form.posted)
        self.assertEqual(len(self.rows_of(form, "tire")), 2)
        self.assertIn("راجع", form.notice.text())
        self.assertEqual(self.con.execute("SELECT count(*) FROM sales").fetchone()[0], 0)
        form.post_btn.click()
        self.assertIsNotNone(form.posted, form.notice.text())

    def test_without_the_permission_ctrl_s_cannot_change_the_batch(self):
        from morv.ui import dot_pick_dialog

        class Limited:
            con = self.con

            @staticmethod
            def can(_permission):
                return False

        form = self.page()
        row = self.add_item(form, "tire", "إطار", 1)
        lots, free, auto = form._row_stock(row)
        dlg = dot_pick_dialog.DotPickDialog(Limited, lots, free, None, auto, lambda _lot: 150000, None, form)
        self.assertFalse(dlg.save_btn.isEnabled())
        dlg.save()
        self.assertIsNone(dlg.result_lot)
        self.assertEqual(dlg.result(), 0)

    def price_lots(self):
        user = self.session.user
        lot_prices.set_prices(self.con, user, self.lot_of("2324"), 140000, 130000, 120000)
        lot_prices.set_prices(self.con, user, self.lot_of("2424"), 160000, 155000, 145000)

    def test_each_batch_row_carries_its_own_price_without_averaging(self):
        self.price_lots()
        form = self.page()
        row = self.add_item(form, "tire", "إطار", 4)
        row["qty_spin"].editingFinished.emit()
        rows = self.rows_of(form, "tire")
        self.assertEqual([r["price_edit"].text() for r in rows], ["1400.00", "1600.00"])
        self.assertEqual(form.subtotal_minor(), 3 * 140000 + 160000)

    def test_a_tier_change_reprices_untouched_rows_and_keeps_a_typed_price(self):
        self.price_lots()
        form = self.page()
        row = self.add_item(form, "tire", "إطار", 4)
        row["qty_spin"].editingFinished.emit()
        first, second = self.rows_of(form, "tire")
        second["price_edit"].setText("1650.00")
        form._set_tier("wholesale")
        self.assertEqual(first["price_edit"].text(), "1300.00")
        self.assertEqual(second["price_edit"].text(), "1650.00", "a typed price is the seller's decision")

    def test_choosing_another_batch_moves_the_price_with_it(self):
        self.price_lots()
        form = self.page()
        row = self.add_item(form, "tire", "إطار", 1)
        self.assertEqual(row["price_edit"].text(), "1400.00")
        row["lot_id"], row["reason"] = self.lot_of("2424"), "طلب العميل"
        form._settle(row["item_id"])
        self.assertEqual(row["price_edit"].text(), "1600.00")

    def test_a_sale_from_two_priced_batches_posts_two_lines_at_their_prices(self):
        self.price_lots()
        form = self.page()
        row = self.add_item(form, "tire", "إطار", 4)
        row["qty_spin"].editingFinished.emit()
        form.pay1_received.setText("5800.00")
        form.post_btn.click()
        self.assertIsNotNone(form.posted, form.notice.text())
        self.assertEqual(self.con.execute("SELECT qty, unit_price FROM sale_lines ORDER BY line_no").fetchall(),
                         [(3, 140000), (1, 160000)])
        self.assertEqual(form.posted.total, 580000)

    def test_the_lot_price_dialog_saves_clears_and_refuses_bad_values(self):
        from morv.ui.lot_price_dialog import LotPriceDialog
        lot = self.lot_of("2324")
        dlg = LotPriceDialog(self.session, lot)
        dlg.edits[0].setText("1400.00")
        dlg.save()
        self.assertEqual(lot_prices.get(self.con, lot), (140000, None, None))
        bad = LotPriceDialog(self.session, lot)
        bad.edits[1].setText("abc")
        bad.save()
        self.assertEqual(lot_prices.get(self.con, lot), (140000, None, None))
        self.assertTrue(bad.notice.text())
        clear = LotPriceDialog(self.session, lot)
        clear.edits[0].setText("")
        clear.save()
        self.assertEqual(lot_prices.get(self.con, lot), (None, None, None))

    def stocked(self, kind, *receipts):
        """A fresh item of a kind without DOT, received once per (qty, cost); returns its batch ids, oldest first."""
        name = f"{kind} متعدد الدفعات"
        item = self.con.execute(
            "INSERT INTO items (kind,code,name,name_norm,barcode,price_retail,price_wholesale,price_super) "
            "VALUES (?,?,?,?,?,200000,200000,200000)",
            (kind, f"{kind[:2].upper()}-BATCH", name, norm_ar(name), f"7{ord(kind[0]):07d}")).lastrowid
        self.ids[kind] = item
        supplier = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        for n, (qty, cost) in enumerate(receipts, start=1):
            purchasing.post_invoice(self.con, self.session.user, request_key=f"{kind}-batch-{n}",
                                    supplier_id=supplier, supplier_invoice_no=f"{kind}-batch-{n}",
                                    invoice_date=f"2026-11-0{n + 1}", lines=[purchasing.PurchaseLine(item, qty, cost)])
        return [lot[0] for lot in inventory.available_lots(self.con, item)]

    def test_a_batch_price_of_a_battery_or_accessory_is_used_and_a_cashier_may_sell_at_it(self):
        from morv.infra import users
        from morv.ui.session import Session
        manager = self.session
        cashier = Session(self.con, users.create_user(self.con, manager.user, "cash1", "كاشير", "Cashier12345",
                                                      "cashier"))
        for kind in ("battery", "accessory"):
            with self.subTest(kind=kind):
                lot, = self.stocked(kind, (3, 120000))
                lot_prices.set_prices(self.con, manager.user, lot, 230000, None, None)
                self.session = cashier
                form = self.page()
                self.session = manager
                row = self.add_item(form, kind, f"{kind[:2].upper()}-BATCH", 2)
                self.assertEqual(row["price_edit"].text(), "2300.00", "the batch price, not the item card's 2000.00")
                self.assertEqual(row["lot"], lot)
                self.assertEqual((row["dot_btn"].text(), row["dot_btn"].isEnabled()), ("—", False),
                                 "a batch without DOT offers no DOT picker")
                form.pay1_received.setText("4600.00")
                form.post_btn.click()
                self.assertIsNotNone(form.posted, form.notice.text())
                self.assertEqual(self.con.execute("SELECT qty, unit_price FROM sale_lines ORDER BY id DESC").fetchone(),
                                 (2, 230000))
                self.assertEqual(inventory.reconcile(self.con), [])

    def test_stock_without_dot_is_one_row_until_a_batch_has_a_price_of_its_own(self):
        first, second = self.stocked("battery", (2, 120000), (3, 125000))
        form = self.page()
        row = self.add_item(form, "battery", "BA-BATCH", 4)
        row["qty_spin"].editingFinished.emit()
        self.assertEqual([(r["qty_spin"].value(), r["lot"], r["price_edit"].text()) for r in form._rows],
                         [(4, None, "2000.00")])
        lot_prices.set_prices(self.con, self.session.user, first, 230000, None, None)
        form._settle(self.ids["battery"])
        self.assertEqual([(r["qty_spin"].value(), r["lot"], r["price_edit"].text()) for r in form._rows],
                         [(2, first, "2300.00"), (2, second, "2000.00")], "each batch keeps its own price")
        form.pay1_received.setText("8600.00")
        form.post_btn.click()
        self.assertIsNotNone(form.posted, form.notice.text())
        self.assertEqual(self.con.execute("SELECT qty, unit_price FROM sale_lines ORDER BY line_no").fetchall(),
                         [(2, 230000), (2, 200000)])
        self.assertEqual(self.con.execute("SELECT qty_on_hand FROM stock_lots WHERE id IN (?,?) ORDER BY id",
                                          (first, second)).fetchall(), [(0,), (1,)])
        self.assertEqual(ledger.account_balance(self.con, "5120"), 2 * 120000 + 2 * 125000, "cost stays FIFO")
        self.assertEqual(inventory.reconcile(self.con), [])
