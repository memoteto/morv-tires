"""Exercise both invoice entry points with a docked and a folded catalogue."""
from morv.core.text import norm_ar
from tests.qt_app import require_qt
from tests.test_ui_pos_customer_lookup import PosFixture


@require_qt()
class InvoiceCatalogueTest(PosFixture):
    def setUp(self):
        super().setUp()
        self.ids = {}
        for kind, name, barcode in (("tire", "إطار ألف", "12345678"),
                                    ("battery", "بطارية باء", "87654321")):
            self.ids[kind] = self.con.execute(
                "INSERT INTO items (kind,code,name,name_norm,barcode,price_retail,price_wholesale,price_super) VALUES (?,?,?,?,?,?,?,?)",
                (kind, kind, name, norm_ar(name), barcode, 10000, 10000, 10000)).lastrowid

    def invoice(self, purchase):
        if not purchase:
            return self.page()
        from morv.ui.purchases_page import PurchasesPage
        from morv.ui.widgets import dispose
        stack = PurchasesPage(self.session)
        self.addCleanup(dispose, stack, self.app)
        stack.resize(1366, 768)
        stack.open_form()
        stack.show()
        self.app.processEvents()
        return stack.form_page

    def key(self, widget, name):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        QTest.keyClick(widget, getattr(Qt.Key, "Key_" + name))
        self.app.processEvents()

    def test_open_catalogue_preserves_query_and_single_result_surface(self):
        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                form = self.invoice(purchase)
                search = form.item_search
                self.assertTrue(search.catalogue_toggle.isChecked())
                self.assertTrue(search.catalogue.isVisible())
                search.setText("بطارية")
                search.search()
                self.assertFalse(search.popup.isVisible())
                self.assertEqual(search.catalogue._result_count, 1)
                self.key(search, "Return")
                self.assertFalse(form._rows)
                self.key(search, "Down")
                self.key(search, "Return")
                self.assertEqual(form._rows[0]["item_id"], self.ids["battery"])
                self.assertEqual(search.text(), "بطارية")
                self.assertTrue(search.catalogue.isVisible())
                self.key(search, "Escape")
                self.assertTrue(search.catalogue.isVisible())
                search.catalogue_toggle.setChecked(False)
                search.search()
                self.assertFalse(search.catalogue.isVisible())
                self.assertTrue(search.popup.isVisible())

    def test_query_change_clears_keyboard_selection_and_barcode_is_exact(self):
        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                form = self.invoice(purchase)
                search = form.item_search
                search.setText("بطارية")
                search.search()
                self.key(search, "Down")
                search.setText("إطار")
                self.key(search, "Return")
                self.assertFalse(form._rows)
                search.setText("12345678")
                self.key(search, "Return")
                self.assertEqual([row["item_id"] for row in form._rows], [self.ids["tire"]])
                self.key(search, "Return")
                self.assertEqual(sum(row["qty_spin"].value() for row in form._rows), 1)
                self.assertTrue(search.catalogue.isVisible())

    def card_text(self, search, index=0):
        from PySide6.QtWidgets import QLabel
        card = search.catalogue._layout.itemAt(index).widget()
        return " ".join(label.accessibleName() or label.text() for label in card.findChildren(QLabel))

    def test_sales_cards_use_live_tier_physical_stock_and_read_only_sorted_dots(self):
        from morv.infra import inventory, purchasing, suppliers

        supplier = suppliers.create(self.con, self.session.user,
                                    suppliers.Supplier(None, "مورد تجريبي", "01012345678"))
        purchasing.post_invoice(
            self.con, self.session.user, request_key="catalogue-stock-fixture",
            supplier_id=supplier.id, supplier_invoice_no="CAT-1", invoice_date="2026-11-01",
            lines=[purchasing.PurchaseLine(self.ids["tire"], qty, 8000, dot)
                   for qty, dot in ((5, "2424"), (2, "2324"), (1, "2324"))])
        self.con.execute(
            "UPDATE items SET model=?, price_retail=130000, price_wholesale=110050 WHERE id=?",
            ("GT-42", self.ids["tire"]))
        self.con.execute("INSERT INTO item_attrs (item_id, field_key, value) VALUES (?, 'size', ?)",
                         (self.ids["tire"], "205/60R16"))
        sale = self.invoice(False)
        search = sale.item_search
        search.setText("إطار")
        statements = []
        self.con.set_trace_callback(statements.append)
        try:
            search.search()
            self.assertIn("1,300.00", self.card_text(search))
            sale._set_tier("wholesale")
            card = self.card_text(search)
        finally:
            self.con.set_trace_callback(None)
        self.assertIn("1,100.50", card)
        self.assertIn("GT-42", card)
        self.assertIn("205/60R16", card)
        self.assertIn("8", card)
        self.assertLess(card.index("2324"), card.index("2424"))
        self.assertEqual(card.count("2324"), 1)
        self.assertTrue(statements)
        self.assertTrue(all(stmt.lstrip().upper().startswith(("SELECT ", "WITH UNIQUE_LOTS AS (SELECT "))
                            for stmt in statements))
        self.assertEqual(inventory.on_hand(self.con, self.ids["tire"]), 8)
        self.assertFalse(sale._rows)

    def test_purchase_cards_allow_zero_stock_and_do_not_fill_old_dot_or_show_sale_price(self):
        from morv.infra import purchasing, suppliers

        supplier = suppliers.create(self.con, self.session.user,
                                    suppliers.Supplier(None, "مورد تجريبي", "01012345678"))
        purchasing.post_invoice(
            self.con, self.session.user, request_key="catalogue-old-dot",
            supplier_id=supplier.id, supplier_invoice_no="CAT-2", invoice_date="2026-11-01",
            lines=[purchasing.PurchaseLine(self.ids["tire"], 1, 8000, "2324")])
        form = self.invoice(True)
        search = form.item_search
        search.setText("بطارية")
        search.search()
        card = self.card_text(search)
        self.assertIn("0", card)
        self.assertNotIn("100.00", card)
        self.key(search, "Down")
        self.key(search, "Return")
        self.assertEqual(form._rows[-1]["item_id"], self.ids["battery"])
        search.setText("إطار")
        search.search()
        self.assertNotIn("2324", self.card_text(search))
        self.key(search, "Down")
        self.key(search, "Return")
        self.assertEqual(form._rows[-1]["item_id"], self.ids["tire"])
        self.assertEqual(form._rows[-1]["dot_edit"].text(), "")
