"""Visual acceptance guards for the compact, readable invoice summary."""
from tests import test_ui_fixed_invoice_summary as fixtures
from tests.qt_app import require_qt


def contrast(foreground, background):
    """WCAG relative luminance contrast, compositing translucent foreground."""
    def linear(value):
        return value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4

    bg = (background.redF(), background.greenF(), background.blueF())
    fg = (foreground.redF(), foreground.greenF(), foreground.blueF())
    alpha = foreground.alphaF()
    fg = tuple(a * alpha + b * (1 - alpha) for a, b in zip(fg, bg, strict=True))

    def luminance(rgb):
        return sum(linear(c) * w for c, w in zip(rgb, (.2126, .7152, .0722), strict=True))

    light, dark = sorted((luminance(fg), luminance(bg)), reverse=True)
    return (light + .05) / (dark + .05)


@require_qt()
class InvoiceSummaryPolishTest(fixtures.PosFixture):
    settle = fixtures.FixedInvoiceSummaryTest.settle
    invoice = fixtures.FixedInvoiceSummaryTest.invoice
    visible_inside_page = fixtures.FixedInvoiceSummaryTest.visible_inside_page

    def assert_full_width_payment(self, purchase):
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QFrame
        win, page = self.invoice(purchase=purchase)
        win.resize(1920, 1080)
        page.item_search.catalogue_toggle.click()
        self.settle()
        area = page.invoice_layout
        self.assertEqual(area.columns, 1)
        self.assertFalse(area.summary_area.isVisible())
        card = area.summary.findChild(QFrame, "card")
        self.assertIsNotNone(card)
        self.assertTrue(area.primary_area.widget().isAncestorOf(card))
        from PySide6.QtWidgets import QPushButton
        toggle, = [button for button in card.findChildren(QPushButton)
                   if button.accessibleName() == "تفاصيل الفاتورة"]
        counter = page._line_table.counts_widget()
        toggle.click()
        self.settle()
        self.assertTrue(counter.isVisibleTo(page))
        self.assertFalse(page._line_table.isAncestorOf(counter))
        toggle.click()
        self.settle()
        self.assertTrue(page.party_info.isAncestorOf(counter))
        self.assertTrue(self.visible_inside_page(page, counter))
        self.assertFalse(toggle.text())
        self.assertTrue(area.footer.isAncestorOf(page.total_box))
        self.assertIs(page.exact_payment_btn, page.total_box)
        table = page._line_table
        self.assertGreaterEqual(card.mapTo(area, QPoint()).y(),
                                table.mapTo(area, QPoint(0, table.height())).y())
        self.assertIs(area.footer.parentWidget(), area)
        self.assertFalse(area._summary_panel.isAncestorOf(area.footer))
        self.assertEqual(area.footer.width(), area.primary_area.width())
        primary_bottom = area.primary_area.mapTo(area, QPoint()).y() + area.primary_area.height()
        gap = area.footer.y() - primary_bottom
        self.assertTrue(0 <= gap <= 12, f"FIXED_PAYMENT_GAP: {gap}px")
        self.assertTrue(self.visible_inside_page(page, page.total_box))
        self.assertTrue(self.visible_inside_page(page, page.post_btn))

    def test_wide_sale_payment_spans_the_bottom(self):
        self.assert_full_width_payment(False)

    def test_wide_purchase_payment_spans_the_bottom(self):
        self.assert_full_width_payment(True)

    def assert_compact_row(self, purchase):
        from PySide6.QtCore import QPoint, QRect
        _, page = self.invoice(purchase=purchase)
        self.assertEqual(page.invoice_layout.columns, 1, "SETUP: narrow invoice")
        exit_button = page.back_btn if purchase else page.cancel_btn
        controls = [page.post_btn, exit_button]
        for control in controls:
            self.assertTrue(page.header_placement.header.isAncestorOf(control))
        self.assertFalse(page.summary_footer.isAncestorOf(page.post_btn))
        self.assertTrue(page.summary_footer.isAncestorOf(page.total_box))
        self.assertTrue(self.visible_inside_page(page, page.total_box))
        rects = [QRect(page.mapFromGlobal(w.mapToGlobal(QPoint())), w.size()) for w in controls]
        for i, rect in enumerate(rects):
            self.assertTrue(self.visible_inside_page(page, controls[i]))
            for other in rects[i + 1:]:
                self.assertFalse(rect.intersects(other))
        self.assertLessEqual(max(r.top() for r in rects), min(r.bottom() for r in rects),
                             f"POS4_COMPACT_ROW: {rects}")
        self.assertGreaterEqual(rects[1].top(), 0)
        self.assertLess(rects[1].bottom(), page.invoice_layout.mapTo(page, QPoint()).y())
        self.assertGreater(abs(rects[0].center().x() - rects[1].center().x()),
                           (rects[0].width() + rects[1].width()) / 2)
        self.assertIsNone(page.posted)

    def test_narrow_sale_approval_and_total_remain_visible(self):
        self.assert_compact_row(False)

    def test_narrow_purchase_approval_and_total_remain_visible(self):
        self.assert_compact_row(True)

    def test_invoice_details_toggle_keeps_amounts_and_leaves_payment_accessible(self):
        from PySide6.QtWidgets import QPushButton
        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                _, page = self.invoice(purchase)
                toggle, = [button for button in page.invoice_layout.summary.findChildren(QPushButton)
                           if button.accessibleName() == "تفاصيل الفاتورة"]
                discount = page.disc_edit if purchase else page.invoice_disc
                payment = page.paid if purchase else page.pay1_received
                payment.setText("20.00")
                discount.setText("1.00")
                result = page.total_box.value.text()
                before = page.session.con.total_changes
                self.assertTrue(discount.isVisible())
                toggle.click()
                self.settle()
                self.assertFalse(discount.isVisible())
                page.invoice_layout.payment_link.click()
                self.settle()
                self.assertTrue(self.visible_inside_page(page, payment))
                self.assertTrue(self.visible_inside_page(page, page.exact_payment_btn))
                toggle.click()
                self.settle()
                self.assertTrue(discount.isVisible())
                self.assertEqual(discount.text(), "1.00")
                self.assertEqual(payment.text(), "20.00")
                self.assertEqual(page.total_box.value.text(), result)
                self.assertEqual(page.session.con.total_changes, before)

    def test_approval_buttons_are_compact(self):
        win, page = self.invoice()
        win.resize(1366, 768)
        self.settle()
        for button in (page.post_btn, page.post_print_btn):
            self.assertLessEqual(button.height(), 36,
                                 f"POS4_BUTTON_HEIGHT: {button.text()} {button.height()}px")
            self.assertGreaterEqual(button.height(), button.fontMetrics().height())
            self.assertTrue(self.visible_inside_page(page, button))

    def test_dark_total_text_contrast(self):
        from PySide6.QtWidgets import QLabel
        win, page = self.invoice(purchase=True)
        win.resize(1366, 768)
        if not win.dark:
            win.toggle_theme()
        self.settle()
        box = page.total_box
        img = box.grab().toImage()
        bg = img.pixelColor(img.width() // 2, 5)
        for label in box.findChildren(QLabel):
            fg = label.palette().color(label.foregroundRole())
            ratio = contrast(fg, bg)
            self.assertGreaterEqual(ratio, 4.5,
                                    f"POS4_TOTAL_CONTRAST: {label.text()} {ratio:.2f}")

    def test_dark_locked_purchase_payment_placeholder_contrast(self):
        from PySide6.QtGui import QPalette
        win, page = self.invoice(purchase=True)
        win.resize(1366, 768)
        if not win.dark:
            win.toggle_theme()
        self.settle()
        self.assertTrue(page.tax_row.isHidden())
        self.assertTrue(page.vat_details_btn.isHidden())
        field = page.paid     # VAT no longer has an input placeholder.
        self.assertTrue(field.isEnabled(), "paid-now is open for a user with treasury.manage")
        field.setEnabled(False)     # The locked look shown to users without that permission.
        page.invoice_layout.payment_link.click()
        self.settle()
        self.assertEqual(field.placeholderText(), "0.00")
        self.assertEqual(field.text(), "")
        self.assertTrue(self.visible_inside_page(page, field))
        img = field.grab().toImage()
        bg = img.pixelColor(img.width() // 2, img.height() // 2)
        fg = field.palette().color(QPalette.ColorGroup.Disabled,
                                   QPalette.ColorRole.PlaceholderText)
        ratio = contrast(fg, bg)
        self.assertGreaterEqual(ratio, 4.5, f"POS4_DISABLED_CONTRAST: {ratio:.2f}")

    def test_dark_calculated_purchase_tax_contrast(self):
        from PySide6.QtWidgets import QLabel
        from morv.infra import settings, suppliers
        settings.put(self.con, "tax.enabled", "1")
        win, page = self.invoice(purchase=True)
        supplier = suppliers.create(self.con, self.session.user, suppliers.Supplier(
            None, "مورد غير مسجل", "01012345679", vat_status="unregistered"))
        page._pick_supplier(supplier.id, supplier.name, supplier.mobile)
        win.resize(1920, 1080)
        if not win.dark:
            win.toggle_theme()
        self.settle()
        label = page.tax
        self.assertIsInstance(label, QLabel)
        self.assertEqual(label.text().strip("\u200e\u200f\u2066\u2069"), "0.00")
        self.assertTrue(label.isEnabled())
        page.invoice_layout.primary_area.ensureWidgetVisible(page.tax_row)
        self.settle()
        self.assertTrue(self.visible_inside_page(page, label))
        img = page.tax_row.grab().toImage()
        bg = img.pixelColor(0, 0)
        self.assertGreaterEqual(contrast(label.palette().color(label.foregroundRole()), bg), 4.5)
