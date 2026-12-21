"""Invoice totals and posting controls stay visible while invoice content scrolls."""
from tests.qt_app import require_qt
from tests.test_ui_pos_customer_lookup import PosFixture


@require_qt()
class FixedInvoiceSummaryTest(PosFixture):
    def settle(self):
        from PySide6.QtTest import QTest
        self.app.processEvents()
        QTest.qWait(150)
        self.app.processEvents()

    def invoice(self, purchase=False):
        from PySide6.QtCore import Qt
        from morv.infra import settings, suppliers
        from morv.ui.shell import MainWindow
        from morv.ui.widgets import dispose

        old_direction = self.app.layoutDirection()
        self.addCleanup(self.app.setLayoutDirection, old_direction)
        self.app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        settings.put(self.con, "ui.sidebar_collapsed", "0")
        supplier = None
        if purchase:
            supplier = suppliers.create(
                self.con, self.session.user,
                suppliers.Supplier(None, "مورد تجريبي", "01012345678"))
        kind = "battery" if purchase else "service"
        ids = []
        for i in range(8):
            item_id = self.con.execute(
                "INSERT INTO items (kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
                "VALUES (?,?,?,?,1000,1000,1000)",
                (kind, f"FIX-{kind}-{i}", f"Test {i}", f"test {i}")).lastrowid
            ids.append(item_id)

        win = MainWindow(self.session, self.app)
        win.health_timer.stop()
        self.addCleanup(dispose, win, self.app)
        win.resize(1024, 640)
        win.show()
        win.go_key("purchases" if purchase else "pos")
        if purchase:
            stack = win.pages["purchases"]
            stack.open_form()
            page = stack.form_page
            page._pick_supplier(supplier.id, supplier.name, supplier.mobile)
        else:
            page = win.pages["sales"].form_page
        page.extra_toggle.setChecked(True)
        for i, item_id in enumerate(ids):
            page._add_row(item_id, kind, f"Test {i}")
            if purchase:
                page._rows[-1]["cost_edit"].setText("10.00")
        self.settle()
        return win, page

    def visible_inside_page(self, page, control):
        from PySide6.QtCore import QPoint, QRect
        if not control.isVisibleTo(page) or control.size().isEmpty():
            return False
        ancestor = control.parentWidget()
        while ancestor is not None:
            rect = QRect(ancestor.mapFromGlobal(control.mapToGlobal(QPoint())), control.size())
            if not ancestor.rect().contains(rect):
                return False
            if ancestor is page or ancestor is page.window():
                return True
            ancestor = ancestor.parentWidget()
        return False

    def assert_pinned(self, page, controls, marker):
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QScrollArea

        areas = [area for area in page.findChildren(QScrollArea)
                 if area.isVisibleTo(page) and area.verticalScrollBar().maximum() > 0]
        self.assertTrue(areas, "BASELINE_SETUP: invoice must overflow with eight rows")
        observations = []
        for bottom in (False, True, False):
            for area in areas:
                bar = area.verticalScrollBar()
                bar.setValue(bar.maximum() if bottom else 0)
            self.settle()
            observations.append(tuple(
                (page.mapFromGlobal(control.mapToGlobal(QPoint())).toTuple(), self.visible_inside_page(page, control))
                for control in controls))
        self.assertTrue(all(visible for state in observations for _, visible in state),
                        f"{marker}: clipped control: {observations}")
        self.assertEqual(observations[0], observations[1], f"{marker}: moved with scroll")
        self.assertEqual(observations[0], observations[2], f"{marker}: moved on return")
        self.assertIsNone(page.posted)

    def test_sale_approval_controls_remain_visible(self):
        _, page = self.invoice()
        self.assert_pinned(page, (page.post_btn, page.post_print_btn), "POS4_SALE_ACTIONS")

    def test_sale_total_remains_visible(self):
        _, page = self.invoice()
        self.assert_pinned(page, (page.total_box,), "POS4_SALE_TOTAL")

    def test_purchase_approval_remains_visible(self):
        _, page = self.invoice(purchase=True)
        self.assert_pinned(page, (page.post_btn,), "POS4_PURCHASE_ACTION")

    def test_purchase_total_remains_visible(self):
        _, page = self.invoice(purchase=True)
        self.assert_pinned(page, (page._total_lbl,), "POS4_PURCHASE_TOTAL")

    def test_open_catalogue_preserves_first_line_and_pinned_controls(self):
        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                window, page = self.invoice(purchase)
                page.extra_toggle.setChecked(False)
                page.item_search.catalogue_toggle.setChecked(True)
                for width, height in ((1024, 640), (1366, 768)):
                    window.resize(width, height)
                    self.settle()
                    area = page.invoice_layout
                    area.primary_area.verticalScrollBar().setValue(0)
                    self.settle()
                    self.assertTrue(page.item_search.catalogue.isVisibleTo(page))
                    self.assertTrue(self.visible_inside_page(page, page._rows[0]["qty_spin"]),
                                    (purchase, width, "first invoice line"))
                    for control in (page.total_box, page.post_btn):
                        self.assertTrue(self.visible_inside_page(page, control),
                                        (purchase, width, "fixed total and approval"))
                    self.assertEqual(area.primary_area.horizontalScrollBar().maximum(), 0)

    def test_split_payment_and_first_row_fit_on_small_sale(self):
        window, page = self.invoice()
        window.resize(1024, 640)
        page.extra_toggle.setChecked(False)
        page.item_search.catalogue_toggle.setChecked(True)
        page.split_btn.click()
        page.pay2_method.setCurrentIndex(page.pay2_method.findData("card"))
        page.pay1_amount.setText("40.00")
        self.settle()
        page.invoice_layout.primary_area.verticalScrollBar().setValue(0)
        self.settle()
        self.assertTrue(self.visible_inside_page(page, page._rows[0]["qty_spin"]))
        for control in (page.pay1_method, page.pay1_received, page.pay1_amount,
                        page.pay2_method, page.pay2_amount, page.pay2_ref):
            self.assertTrue(page.summary_footer.isAncestorOf(control))
            self.assertTrue(self.visible_inside_page(page, control), control.accessibleName())
        self.assert_pinned(page, (page.pay1_received, page.pay2_amount), "SALE_SPLIT_PAYMENT_FIXED")
        self.assertEqual(page.pay1_amount.text(), "40.00")

        window.resize(1442, 844)
        self.settle()
        from PySide6.QtCore import QPoint
        from morv.ui.adaptive_layout import AdaptiveFields
        payment = page.summary_footer.findChild(AdaptiveFields)
        fields = payment._visible_fields()
        self.assertEqual(payment.columns, len(fields))
        self.assertTrue(all(self.visible_inside_page(page, widget) for widget in fields))
        tops = [widget.mapTo(page, QPoint()).y() for widget in fields]
        self.assertLess(max(tops), min(y + w.height() for y, w in zip(tops, fields, strict=True)))

    def test_both_payment_references_fit_without_hiding_first_item(self):
        window, page = self.invoice()
        window.resize(1024, 640)
        page.extra_toggle.setChecked(False)
        page.item_search.catalogue_toggle.setChecked(True)
        page.pay1_method.setCurrentIndex(page.pay1_method.findData("card"))
        page.split_btn.click()
        page.pay2_method.setCurrentIndex(page.pay2_method.findData("wallet"))
        page.pay1_amount.setText("25.00")
        page.pay1_ref.setText("EX-128493")
        page.pay2_ref.setText("EX-826473")
        area = page.invoice_layout
        self.settle()
        area.primary_area.verticalScrollBar().setValue(0)
        self.settle()
        self.assertTrue(self.visible_inside_page(page, page._rows[0]["qty_spin"]))
        for ref in (page.pay1_ref, page.pay2_ref):
            self.assertTrue(self.visible_inside_page(page, ref))
            self.assertTrue(ref.accessibleName())
        self.assert_pinned(page, (page.pay1_ref, page.pay2_ref), "TWO_PAYMENT_REFERENCES")
        self.assertEqual((page.pay1_ref.text(), page.pay2_ref.text()), ("EX-128493", "EX-826473"))

    def test_fixed_payment_link_reveals_existing_amount_without_posting(self):
        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                window, page = self.invoice(purchase)
                page.extra_toggle.setChecked(False)
                window.activateWindow()
                self.settle()
                link = page.invoice_layout.payment_link
                self.assertTrue(self.visible_inside_page(page, link))
                link.click()
                self.settle()
                amount = page.paid if purchase else page.pay1_received
                self.assertTrue(self.visible_inside_page(page, amount))
                self.assertIsNone(page.posted)
