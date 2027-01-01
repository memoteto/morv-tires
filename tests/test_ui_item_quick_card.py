"""Quick item card on the sales and purchase screens: keyboard flow, cost hiding, geometry, no writes."""
import unittest
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QLabel

from morv.core.text import norm_ar
from tests.qt_app import own_widget, require_qt
from tests.test_ui_pos_customer_lookup import PosFixture

SIZES = ((1024, 640), (1366, 768), (1920, 1080))
WRITE_TABLES = ("sales", "sale_lines", "sale_payments", "journal_entries", "journal_lines", "stock_issues",
                "stock_lots", "stock_movements", "cost_layers", "cost_allocations", "purchase_invoices",
                "purchase_lines", "stock_lot_prices", "items", "item_attrs", "audit_log")
COST_WORDS = ("تكلفة", "آخر شراء", "مورد ألف")


@require_qt()
class ItemQuickCardTest(PosFixture):
    def setUp(self):
        super().setUp()
        from morv.infra import purchasing, suppliers, users
        from morv.ui.session import Session

        self.tire = self.item("tire", "TR-QC", "إطار كارت", 150000, size="205/55R16", brand="برند",
                              brand_country="اليابان", origin="تايلاند")
        self.battery = self.item("battery", "BT-QC", "بطارية كارت", 200000, ah="70")
        supplier = suppliers.create(self.con, self.session.user, suppliers.Supplier(None, "مورد ألف", "01012345678"))
        for n, (item, qty, cost, dot) in enumerate(((self.tire, 3, 80000, "2424"), (self.tire, 2, 91111, "2324"),
                                                    (self.battery, 4, 120000, None))):
            purchasing.post_invoice(self.con, self.session.user, request_key=f"qc-buy-{n}-xx", supplier_id=supplier.id,
                                    supplier_invoice_no=f"QC-{n}", invoice_date="2026-11-01",
                                    lines=[purchasing.PurchaseLine(item, qty, cost, dot)])
        cashier = users.create_user(self.con, self.session.user, "cash1", "كاشير", "Cash12345", "cashier")
        self.cashier_session = Session(self.con, cashier)

    def item(self, kind, code, name, price, brand="", **attrs):
        item_id = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, brand, price_retail, price_wholesale, price_super) "
            "VALUES (?,?,?,?,?,?,?,?)", (kind, code, name, norm_ar(name), brand, price, price, price)).lastrowid
        for key, value in attrs.items():
            self.con.execute("INSERT INTO item_attrs (item_id, field_key, value) VALUES (?,?,?)", (item_id, key, value))
        return item_id

    def pos(self, session=None):
        from morv.ui.pos_page import PosPage
        from morv.ui.widgets import dispose

        page = PosPage(session or self.session)
        self.addCleanup(dispose, page, self.app)
        page.resize(1366, 700)
        page.show()
        self.app.processEvents()
        return page

    def key(self, widget, name, modifier=None):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        QTest.keyClick(widget, getattr(Qt.Key, "Key_" + name), modifier or Qt.KeyboardModifier.NoModifier)
        self.app.processEvents()

    def search(self, page, query):
        search = page.item_search
        search.setFocus()
        search.setText(query)
        page._do_item_search()
        self.app.processEvents()
        return search

    def card_text(self, card):
        from PySide6.QtWidgets import QLabel

        return " | ".join(label.text() for label in card.findChildren(QLabel))

    def snapshot(self):
        return {t: self.con.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in WRITE_TABLES}

    def test_f1_on_the_highlighted_result_opens_the_card_and_keeps_search_behaviour(self):
        page = self.pos()
        search = self.search(page, "إطار كارت")
        self.key(search, "Down")
        before = self.snapshot()
        self.key(search, "F1")
        card = page.quick_card
        self.assertTrue(card.isVisible())
        self.assertTrue(search.hasFocus())
        self.assertTrue(page._item_popup.isVisible())
        text = self.card_text(card)
        for expected in ("إطار كارت", "برند", "اليابان", "تايلاند", "205/55R16", "2424", "2324",
                         "الماركة", "بلد العلامة", "بلد التصنيع"):      # every value keeps its own label
            self.assertIn(expected, text)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(page._rows, [])
        self.assertEqual(search.text(), "إطار كارت")
        # Enter still adds the highlighted result and the stale card goes away.
        self.key(search, "Return")
        self.assertFalse(card.isVisible())
        self.assertEqual([row["item_id"] for row in page._rows], [self.tire])
        self.assertEqual(self.snapshot(), before)

    def test_toggle_ctrl_i_escape_and_typing(self):
        from PySide6.QtCore import Qt

        page = self.pos()
        card = page.quick_card
        search = self.search(page, "إطار كارت")
        self.key(search, "Down")
        self.key(search, "I", Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(card.isVisible())
        self.key(search, "F1")
        self.assertFalse(card.isVisible())
        self.key(search, "F1")
        self.assertTrue(card.isVisible())
        self.key(search, "Escape")
        self.assertFalse(card.isVisible())
        self.assertTrue(page._item_popup.isVisible())         # the first Esc closes only the card
        self.key(search, "F1")
        self.key(search, "A")
        self.assertFalse(card.isVisible())
        self.assertTrue(search.text().endswith("A") or search.text().endswith("a"))

    def test_nothing_opens_without_a_result_or_a_focused_line(self):
        page = self.pos()
        page.item_search.setFocus()
        self.key(page.item_search, "F1")
        self.assertFalse(page.quick_card.isVisible())

    def test_current_line_opens_its_card_without_changing_the_line(self):
        page = self.pos()
        search = self.search(page, "بطارية كارت")
        self.key(search, "Down")
        self.key(search, "Return")
        row = page._rows[0]
        row["qty_spin"].setValue(2)
        row["qty_spin"].setFocus()
        self.app.processEvents()
        before, snapshot = page._row_snapshot(row), self.snapshot()
        self.key(row["qty_spin"], "F1")
        card = page.quick_card
        self.assertTrue(card.isVisible())
        self.assertIn("70 أمبير", self.card_text(card))
        self.assertTrue(row["qty_spin"].hasFocus() or row["qty_spin"].lineEdit().hasFocus())
        self.assertEqual((page._row_snapshot(row), len(page._rows), self.snapshot()), (before, 1, snapshot))
        self.key(row["qty_spin"], "Escape")
        self.assertFalse(card.isVisible())
        self.assertEqual(page._row_snapshot(row), before)

    def test_right_click_on_a_line_opens_the_same_card_without_changing_it(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QContextMenuEvent
        from PySide6.QtWidgets import QApplication

        page = self.pos()
        search = self.search(page, "بطارية كارت")
        self.key(search, "Down")
        self.key(search, "Return")
        row = page._rows[0]
        before, snapshot = page._row_snapshot(row), self.snapshot()
        shown = []
        with patch("morv.ui.item_quick_card._run_menu",
                   lambda menu, _pos: shown.append([a.text() for a in menu.actions()]) or menu.actions()[0].trigger()):
            event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(5, 5), QPoint(5, 5))
            QApplication.sendEvent(row["widget"], event)
        self.assertEqual(shown, [["بطاقة الصنف السريعة (F1)"]])
        self.assertTrue(page.quick_card.isVisible())
        self.assertIn("70 أمبير", self.card_text(page.quick_card))
        self.assertEqual((page._row_snapshot(row), len(page._rows), self.snapshot()), (before, 1, snapshot))

    def test_right_click_on_the_clicked_search_result_opens_its_card_not_the_highlighted_one(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QContextMenuEvent
        from PySide6.QtWidgets import QApplication, QPushButton

        page = self.pos()
        search = self.search(page, "كارت")
        popup = search.popup
        self.assertTrue(popup.isVisible())
        buttons = [b for b in popup.findChildren(QPushButton) if b.property("item_id") is not None]
        by_id = {b.property("item_id"): b for b in buttons}
        self.assertGreaterEqual(len(by_id), 2)
        target = self.battery if self.battery in by_id else next(iter(by_id))
        self.key(search, "Down")                                      # the highlight stays on another result
        shown = []
        with patch("morv.ui.item_quick_card._run_menu",
                   lambda menu, _pos: shown.append([a.text() for a in menu.actions()]) or menu.actions()[0].trigger()):
            QApplication.sendEvent(by_id[target].findChild(QLabel) or by_id[target],
                                   QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(3, 3), QPoint(3, 3)))
        self.assertEqual(shown, [["بطاقة الصنف السريعة (F1)"]])
        self.assertTrue(page.quick_card.isVisible())
        wanted = "بطارية كارت" if target == self.battery else "إطار كارت"
        self.assertIn(wanted, self.card_text(page.quick_card))

    def test_cost_and_supplier_only_for_a_session_that_may_see_cost(self):
        for session, sees_cost in ((self.session, True), (self.cashier_session, False)):
            with self.subTest(cost=sees_cost):
                self.assertEqual(session.can_see_cost(), sees_cost)
                page = self.pos(session)
                search = self.search(page, "إطار كارت")
                self.key(search, "Down")
                self.key(search, "F1")
                text = self.card_text(page.quick_card)
                self.assertIn("إطار كارت", text)
                self.assertIn("2324", text)
                for word in (*COST_WORDS, "800.00", "911.11"):
                    self.assertEqual(word in text, sees_cost, word)

    def test_price_tiers_shown_follow_the_role(self):
        def text_for(session, tier=None):
            page = self.pos(session)
            if tier:
                page._set_tier(tier)
            search = self.search(page, "إطار كارت")
            self.key(search, "Down")
            self.key(search, "F1")
            return self.card_text(page.quick_card)
        manager = text_for(self.session)
        self.assertTrue(all(label in manager for label in ("قطاعي", "جملة", "جملة الجملة")))
        cashier = text_for(self.cashier_session, "wholesale")
        self.assertIn("جملة", cashier)
        self.assertNotIn("قطاعي", cashier)
        self.assertNotIn("جملة الجملة", cashier)

    def test_card_fits_every_screen_size_in_both_themes(self):
        from PySide6.QtCore import QRect

        from morv.infra import purchasing
        from morv.ui import theme

        for n in range(8):      # more lots than the card lists, to prove the bound
            purchasing.post_invoice(self.con, self.session.user, request_key=f"qc-many-{n}-xx", supplier_id=1,
                                    supplier_invoice_no=f"MANY-{n}", invoice_date="2026-11-02",
                                    lines=[purchasing.PurchaseLine(self.tire, 1, 70000 + n, f"{10 + n}25")])
        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            for width, height in SIZES:
                with self.subTest(dark=dark, size=(width, height)):
                    page = self.pos()
                    screen = Mock()
                    screen.availableGeometry.return_value = QRect(0, 0, width, height)
                    with patch.object(type(page.item_search), "screen", return_value=screen):
                        search = self.search(page, "إطار كارت")
                        self.key(search, "Down")
                        self.key(search, "F1")
                        card = page.quick_card
                        self.assertTrue(card.isVisible())
                        area = card._scroll
                        info = dict(card=card.geometry().getRect(), content=area.widget().size().toTuple(),
                                    view=area.viewport().size().toTuple())
                        self.assertTrue(QRect(0, 0, width, height).contains(card.geometry()), info)
                        self.assertLessEqual(area.widget().width(), area.viewport().width(), info)
                        self.assertEqual(area.horizontalScrollBar().maximum(), 0, info)
                        self.assertEqual(area.verticalScrollBar().maximum(), 0, info)
                        card.hide()

    def open_card(self, query, session=None):
        page = self.pos(session)
        search = self.search(page, query)
        self.key(search, "Down")
        self.key(search, "F1")
        return page.quick_card

    def labels(self, card):
        return [label.text().strip("\u2066\u2069") for label in card.findChildren(QLabel)]

    def test_every_fact_sits_beside_its_value_and_the_three_origins_stay_apart(self):
        card = self.open_card("إطار كارت")
        by_text = {label.text().strip("\u2066\u2069"): label for label in card.findChildren(QLabel)}
        for name, value in (("الماركة", "برند"), ("بلد العلامة", "اليابان"), ("بلد التصنيع", "تايلاند"),
                            ("الرصيد الفعلي", "5")):
            with self.subTest(name):
                label, shown = by_text[name], by_text[value]
                top = lambda w: w.mapTo(card, w.rect().topLeft()).y()    # noqa: E731
                self.assertLess(abs(top(label) - top(shown)), 12, "label and value share a line")
        self.assertEqual(len({"الماركة", "بلد العلامة", "بلد التصنيع"} & set(by_text)), 3)

    def test_dot_column_is_dropped_only_when_no_lot_has_a_code(self):
        tire = self.labels(self.open_card("إطار كارت"))
        self.assertIn("DOT", tire)
        self.assertTrue({"2424", "2324"} <= set(tire), "real codes are never hidden")
        battery = self.labels(self.open_card("بطارية كارت"))
        self.assertNotIn("DOT", battery)
        self.assertIn("الدفعة", battery)

    def test_spec_already_in_the_name_is_not_repeated_but_a_new_one_is_kept(self):
        from morv.ui.item_quick_card import _repeated

        self.assertTrue(_repeated("205/55R16", "إطار ميشلان 205/55 R16 91V"))
        self.assertFalse(_repeated("205/55R16", "إطار كارت"))
        self.assertFalse(_repeated("", "إطار كارت"))
        self.assertTrue(any("205/55R16" in text for text in self.labels(self.open_card("إطار كارت"))))

    def test_last_sale_and_purchase_show_labelled_fields_not_a_combined_phrase(self):
        from morv.infra import sales
        from morv.core.sales_rules import Payment
        from morv.infra.sales import SaleLineIn

        sales.post_sale(self.con, self.session.user, request_key="qc-sale-0001", customer_id=None,
                        sale_date="2026-11-12", lines=[SaleLineIn(self.tire, 2, 150000)],
                        payments=[Payment("cash", 300000, received=300000)])
        texts = self.labels(self.open_card("إطار كارت"))
        for label in ("آخر بيع", "آخر شراء", "التاريخ", "الكمية", "سعر الوحدة", "المورد"):
            self.assertIn(label, texts)
        self.assertIn("2026-11-12", texts)
        self.assertFalse([t for t in texts if " · " in t and "x" in t.lower()], "no merged qty/price phrase")
        cashier = self.labels(self.open_card("إطار كارت", self.cashier_session))
        self.assertNotIn("آخر شراء", cashier)
        self.assertNotIn("المورد", cashier)

    def test_special_batch_prices_get_their_own_table_and_big_amounts_are_not_clipped(self):
        from morv.infra import lot_prices

        lot = self.con.execute("SELECT id FROM stock_lots WHERE item_id=? ORDER BY id LIMIT 1", (self.tire,)).fetchone()[0]
        lot_prices.set_prices(self.con, self.session.user, lot, 123456789, None, None)
        self.con.execute("UPDATE items SET price_retail = 987654321 WHERE id = ?", (self.tire,))
        card = self.open_card("إطار كارت")
        self.assertIn("أسعار خاصة بالدفعات", self.labels(card))
        self.assertIn("1,234,567.89", self.labels(card))
        for label in card.findChildren(QLabel):
            if label.isVisible() and label.text() and not label.wordWrap():
                self.assertGreaterEqual(label.width(), label.fontMetrics().horizontalAdvance(label.text()), label.text())
        self.assertEqual(card._scroll.horizontalScrollBar().maximum(), 0)

    def test_purchase_screen_shows_cost_and_last_purchase_from_the_highlighted_result(self):
        from PySide6.QtCore import Qt

        from morv.ui.purchases_page import PurchasesPage

        stack = own_widget(self, PurchasesPage(self.session))
        stack.resize(1366, 768)
        stack.show()
        stack.open_form()
        form = stack.form_page
        self.app.processEvents()
        search = form.item_search
        search.setFocus()
        search.setText("إطار كارت")
        form._do_item_search()
        self.key(search, "Down")
        before = self.snapshot()
        self.key(search, "I", Qt.KeyboardModifier.ControlModifier)
        card = form.quick_card
        self.assertTrue(card.isVisible())
        text = self.card_text(card)
        for expected in ("آخر شراء", "مورد ألف", "911.11", "2324"):
            self.assertIn(expected, text)
        self.assertTrue(search.hasFocus())
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(form._rows, [])


if __name__ == "__main__":
    unittest.main()
