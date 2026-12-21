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

    def test_shared_counts_below_lines_without_redundant_heading(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QLabel
        from morv.core.text import ltr
        from morv.infra import purchasing, suppliers
        from morv.ui.adaptive_layout import InvoiceWorkspace

        def verify(form, distinct, pieces):
            counters = [label for label in form.findChildren(QLabel)
                        if label.text().startswith("عدد الأصناف:")]
            self.assertEqual(len(counters), 1)
            counter = counters[0]
            self.assertEqual(counter.objectName(), "muted")
            self.assertFalse(counter.wordWrap())
            self.assertGreaterEqual(counter.contentsRect().width(), counter.fontMetrics().horizontalAdvance(counter.text()))
            self.assertFalse(form._line_table.isAncestorOf(counter))
            frame = counter.parentWidget().layout().itemAt(0).widget()
            self.assertTrue(frame.isAncestorOf(form._line_table))
            self.assertIs(counter.parentWidget().layout().itemAt(1).widget(), counter)
            bottom = frame.mapTo(form, QPoint(0, frame.height())).y()
            top = counter.mapTo(form, QPoint()).y()
            self.assertLessEqual(bottom, top)
            self.assertLess(top, form.invoice_layout.summary.mapTo(form, QPoint()).y())
            for row in form._rows:
                self.assertLess(row["widget"].mapTo(form, QPoint()).y(),
                                counter.mapTo(form, QPoint()).y())
            self.assertEqual(counter.text(),
                             f"عدد الأصناف: {ltr(str(distinct))}   ·   عدد القطع: {ltr(str(pieces))}")

        supplier = suppliers.create(self.con, self.session.user,
                                    suppliers.Supplier(None, "مورد تجريبي", "01012345678"))
        purchasing.post_invoice(
            self.con, self.session.user, request_key="counts-two-lots",
            supplier_id=supplier.id, supplier_invoice_no="COUNTS-1", invoice_date="2026-11-01",
            lines=[purchasing.PurchaseLine(self.ids["tire"], qty, 8000, dot)
                   for qty, dot in ((3, "1925"), (1, "2425"))])
        service = self.con.execute(
            "INSERT INTO items (kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES ('service','CAT-S','خدمة','خدمة',1000,1000,1000)").lastrowid
        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                form = self.invoice(purchase)
                self.assertIsInstance(form.invoice_layout, InvoiceWorkspace)
                labels = [label.text() for label in form.findChildren(QLabel)]
                self.assertFalse({"الأصناف والخدمات", "الأصناف المستلمة"}.intersection(labels))
                self.assertFalse(any(label.startswith("فئة السعر:") for label in labels))
                categories = form.item_search.catalogue_categories
                self.assertTrue(categories.isVisible())
                self.assertEqual([categories.itemText(i) for i in range(categories.count())],
                                 ["الكل", "إطارات", "بطاريات"] + ([] if purchase else ["خدمات"]))
                verify(form, 0, 0)
                if purchase:
                    for dot in ("1925", "2425"):
                        form._add_row(self.ids["tire"], "tire", "إطار")
                        form._rows[-1]["dot_edit"].setText(dot)
                    form._rows[0]["qty_spin"].setValue(3)
                else:
                    form._add_row(self.ids["tire"], "tire", "إطار", qty=4)
                    self.assertEqual(len({row["lot"] for row in form._rows}), 2)
                self.app.processEvents()
                verify(form, 1, 4)
                if not purchase:
                    form._add_row(service, "service", "خدمة")
                    form._rows[-1]["qty_spin"].setValue(2)
                    self.app.processEvents()
                    verify(form, 2, 4)
                    form._remove_row(form._rows[-1])
                form._remove_row(form._rows[0])
                form.item_search.catalogue_toggle.click()
                self.app.processEvents()
                verify(form, 1, 1)
                form._remove_row(form._rows[0])
                self.app.processEvents()
                verify(form, 0, 0)
                self.assertEqual(form.invoice_layout.primary_area.horizontalScrollBar().maximum(), 0)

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


    def test_catalogue_is_embedded_before_show_and_has_single_shared_create_action(self):
        from unittest.mock import Mock, patch
        from PySide6.QtWidgets import QApplication, QDialog, QPushButton

        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                form = self.invoice(purchase)
                search = form.item_search
                self.assertIs(search.catalogue.parentWidget(), search.catalogue_area)
                self.assertNotIn(search.catalogue, QApplication.topLevelWidgets())
                self.assertEqual(search.catalogue.objectName(), "card")
                self.assertTrue(search.catalogue_new_item.isVisible())
                card = search.catalogue._layout.itemAt(0).widget()
                self.assertIn("أضف إلى الفاتورة", card.accessibleName())
                with patch("morv.ui.item_search.ItemDialog", return_value=Mock(
                        exec=Mock(return_value=QDialog.DialogCode.Rejected))) as dialog:
                    search.catalogue_new_item.click()
                    dialog.assert_called_once()
                search.catalogue_toggle.setChecked(False)
                self.assertTrue(search.catalogue_new_item.isVisible())
                search.setText("بطارية")
                search.search()
                self.assertTrue(search.popup.isVisible())
                self.assertFalse(search.catalogue_new_item.isVisible())
                create = [button for button in search.popup.findChildren(QPushButton)
                          if button.isVisible() and "صنف جديد" in button.text()]
                self.assertEqual(len(create), 1)
                search.close_results()
                self.assertTrue(search.catalogue_new_item.isVisible())

    def test_shared_category_changes_the_active_result_surface_only(self):
        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                search = self.invoice(purchase).item_search
                self.assertEqual(search.catalogue_categories.accessibleName(), "تصنيف الأصناف")
                search.set_catalogue_kind("battery")
                self.assertEqual(search.catalogue._result_count, 1)
                self.assertIn("بطارية باء", self.card_text(search))
                self.assertFalse(search.popup.isVisible())
                search.catalogue_toggle.setChecked(False)
                search.setText("12345678")
                self.key(search, "Return")
                self.assertFalse(search.form._rows)

    def test_select_receive_refresh_and_sell_through_shared_catalogue(self):
        from morv.infra import inventory, suppliers

        supplier = suppliers.create(self.con, self.session.user,
                                    suppliers.Supplier(None, "مورد تجريبي", "01000000010"))
        sale = self.invoice(False)
        sale.item_search.setText("إطار")
        sale.item_search.search()
        self.assertIn("رصيد فعلي", self.card_text(sale.item_search))
        self.assertIn("0", self.card_text(sale.item_search))
        sale.hide()

        purchase = self.invoice(True)
        purchase._pick_supplier(supplier.id, supplier.name, supplier.mobile)
        purchase.inv_no.setText("CAT-ROUNDTRIP")
        purchase.inv_date.setText("2026-11-01")
        purchase.item_search.setText("إطار")
        purchase.item_search.search()
        purchase.item_search.catalogue._layout.itemAt(0).widget().click()
        self.assertEqual(len(purchase._rows), 1)
        line = purchase._rows[0]
        line["qty_spin"].setValue(2)
        line["cost_edit"].setText("80.00")
        line["dot_edit"].setText("2424")
        tire = self.ids["tire"]
        self.assertEqual(inventory.on_hand(self.con, tire), 0)
        self.assertEqual(self.con.execute("SELECT count(*) FROM purchase_invoices").fetchone()[0], 0)
        purchase.post_btn.click()
        self.assertEqual(self.con.execute("SELECT count(*) FROM purchase_invoices").fetchone()[0], 1)
        self.assertEqual(inventory.on_hand(self.con, tire), 2)

        sale.show()
        self.app.processEvents()
        self.assertEqual(sale.item_search.text(), "إطار")
        self.assertIn("2424", self.card_text(sale.item_search))
        sale.item_search.catalogue._layout.itemAt(0).widget().click()
        self.assertEqual(len(sale._rows), 1)
        self.assertEqual(inventory.on_hand(self.con, tire), 2)
        self.assertEqual(self.con.execute("SELECT count(*) FROM sales").fetchone()[0], 0)
        sale.pay1_received.setText("100.00")
        sale.post_btn.click()
        sale.post_btn.click()
        self.assertEqual(self.con.execute("SELECT count(*), sum(total) FROM sales").fetchone()[:],
                         (1, 10000))
        self.assertEqual(inventory.on_hand(self.con, tire), 1)
        self.assertEqual(self.con.execute("SELECT count(*) FROM stock_issues").fetchone()[0], 1)
        self.assertEqual(inventory.reconcile(self.con), [])
