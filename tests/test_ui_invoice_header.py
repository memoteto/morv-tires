"""Invoice header simplification and customer lookup regression tests."""
from morv.core.text import norm_ar
from tests.qt_app import require_qt
from tests import test_ui_notice_docking          # the module, not the class: a class here is discovered twice
from tests.test_ui_pos_customer_lookup import PosFixture


@require_qt()
class InvoiceHeaderTest(PosFixture):

    def test_customer_field_accepts_mobile(self):
        cid = self.con.execute(
            "INSERT INTO customers (name, name_norm, mobile) VALUES (?,?,?)",
            ("عميل تجريبي", norm_ar("عميل تجريبي"), "01099999999"),
        ).lastrowid

        for number in ("01099999999", "٠١٠٩٩٩٩٩٩٩٩"):
            with self.subTest(number=number):
                p = self.page()
                edit = p.customer
                edit.setText(number)
                edit.accept_query()
                self.assertEqual(p._customer[0], cid)
                self.assertEqual(p.customer.text(), "عميل تجريبي")
                self.assertEqual(p._customer[2], "01099999999")
                self.assertIn("01099999999", p.cust_stats.text())

    def test_customer_price_tier_not_duplicated(self):
        from PySide6.QtWidgets import QLabel

        p = self.page()
        labels = [
            w.text() for w in p.findChildren(QLabel)
            if w.isVisibleTo(p) and w.text().startswith("فئة السعر:")
        ]
        self.assertLessEqual(len(labels), 1, labels)
        self.assertTrue(p.tier_combo.isVisibleTo(p))

    def test_customer_change_has_no_redundant_button(self):
        from PySide6.QtGui import QShortcut
        from PySide6.QtWidgets import QPushButton

        p = self.page()
        shortcuts = {
            s.key().toString() for s in p.findChildren(QShortcut)
        }
        self.assertIn("F4", shortcuts)
        self.assertTrue(p.customer.isVisibleTo(p))

        shown = [
            b.text() for b in p.findChildren(QPushButton)
            if b.isVisibleTo(p)
        ]
        self.assertNotIn("تغيير العميل", shown)

    def test_purchase_readonly_facts_use_header_chips(self):
        from datetime import date
        from morv.infra import purchasing
        from morv.ui.purchases_page import PurchasesPage
        from morv.ui.widgets import dispose

        self.con.execute(
            "INSERT INTO suppliers (name,name_norm,mobile) VALUES (?,?,?)",
            ("مورد تجريبي", norm_ar("مورد تجريبي"), "01000000001"),
        )

        stack = PurchasesPage(self.session)
        self.addCleanup(dispose, stack, self.app)
        stack.resize(1366, 768)
        stack.open_form()
        stack.show()
        self.app.processEvents()

        p = stack.form_page
        self.assertIsNotNone(p)

        for widget, value in (
            (p.entry_no, purchasing.next_number_preview(self.con)),
            (p.recv_date, date.today().isoformat()),
        ):
            with self.subTest(value=value):
                self.assertIn(value, widget.text())
                self.assertEqual(widget.objectName(), "chip")
                self.assertEqual(
                    widget.parentWidget().objectName(), "cardHead"
                )
                self.assertTrue(widget.isVisibleTo(p))

        for widget in (p.inv_no, p.inv_date, p.notes):
            self.assertFalse(widget.isVisibleTo(p))
        p.extra_toggle.setChecked(True)
        for widget in (p.inv_no, p.inv_date, p.notes):
            self.assertTrue(widget.isVisibleTo(p))


@require_qt()
class PartyRowLayoutTest(PosFixture):
    """The customer and supplier label sit beside their search box, and the data card is spread evenly."""

    open_page = test_ui_notice_docking.NoticeDockingTest.open_page                  # the real window, so the themed sizes are the real ones
    settle = test_ui_notice_docking.NoticeDockingTest.settle

    def measure(self, page, field, search):
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QLabel, QWidget

        def where(w):
            return w.mapTo(page, QPoint(0, 0))
        label = next(w for w in field.findChildren(QLabel) if w.text().rstrip(" *") in ("العميل", "المورد"))
        card = page.party_tabs.parentWidget()
        while card.objectName() != "card":
            card = card.parentWidget()
        head = next(w for w in card.findChildren(QWidget) if w.objectName() == "cardHead")
        head_bottom = where(head).y() + head.height()
        row_top, row_bottom = where(search).y(), where(search).y() + search.height()
        return {
            "same_row": abs((where(label).y() + label.height() // 2) - (row_top + search.height() // 2)) <= 2,
            "label_starts_row": (where(label).x() > where(search).x()) == page.isRightToLeft(),
            "above": row_top - head_bottom, "below": where(page.party_info).y() - row_bottom,
            "inside": where(field).x() >= 0 and where(field).x() + field.width() <= page.width(),
        }

    def check(self, key, size):
        from morv.ui.widgets import dispose
        window, page = self.open_page(key, size)
        try:
            field = page._customer_field if key == "sales" else page.sup_search.parentWidget().parentWidget()
            search = page.customer if key == "sales" else page.sup_search
            found = self.measure(page, field, search)
            self.assertTrue(found["same_row"], (key, size, found))
            self.assertTrue(found["label_starts_row"], (key, size, found))
            self.assertTrue(found["inside"], (key, size, found))
            self.assertLessEqual(abs(found["above"] - found["below"]), 4, (key, size, found))
            self.assertLessEqual(search.height(), 44, (key, size, found))
        finally:
            dispose(window, self.app)

    def test_the_party_label_is_beside_its_search_box_and_the_card_is_even_at_every_size(self):
        for key in ("sales", "purchases"):
            for size in ((1093, 614), (1366, 768), (1920, 1080)):
                with self.subTest(page=key, size=size):
                    self.check(key, size)
