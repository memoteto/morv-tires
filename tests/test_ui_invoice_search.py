"""Shared invoice search and keyboard regression tests."""
from morv.core.text import norm_ar

from tests.qt_app import require_qt
from tests.test_ui_pos_customer_lookup import PosFixture


@require_qt()
class InvoiceSearchTest(PosFixture):
    def setUp(self):
        super().setUp()
        self.ids = {}
        for kind, code, name, barcode in (
            ("tire", "TR-QA", "إطار ألف", "12345678"),
            ("battery", "BT-QA", "بطارية باء", "87654321"),
            ("service", "SV-QA", "خدمة جيم", "11223344"),
        ):
            self.ids[kind] = self.con.execute(
                "INSERT INTO items "
                "(kind,code,name,name_norm,barcode,price_retail,price_wholesale,price_super) "
                "VALUES (?,?,?,?,?,10000,10000,10000)",
                (kind, code, name, norm_ar(name), barcode)
            ).lastrowid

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

    def query(self, form, text):
        form.item_search.setFocus()
        form.item_search.setText(text)

    def test_catalog_picks_without_typing_and_preserves_stock_rules(self):
        self.receive_stock()
        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                form = self.invoice(purchase)
                search = form.item_search
                if purchase:
                    self.assertTrue(search.inline_results.isHidden())
                    search.browse_toggle.setChecked(True)
                self.assertTrue(search.inline_results.isVisibleTo(form))
                self.assertFalse(search.popup.isVisible())
                search.select_category("battery")
                self.assertEqual(search.inline_results._result_count, int(purchase))
                search.select_category("tire")
                self.assertEqual(search.inline_results._result_count, 1)
                search.inline_results._layout.itemAt(0).widget().click()
                self.app.processEvents()
                self.assertEqual([row["item_id"] for row in form._rows], [self.ids["tire"]])
                self.assertEqual(form._rows[0]["qty_spin"].value(), 1)
                self.assertEqual(search.text(), "")
                self.assertTrue(search.inline_results.isVisibleTo(form))
                self.assertFalse(search.popup.isVisible())
                table = form._line_table
                self.assertEqual(form._rows[0]["widget"]._invoice_primary.indexOf(
                    form._rows[0]["dot_edit" if purchase else "dot_btn"]), 2)
                self.assertTrue(table.headers[table.dot_index].isVisibleTo(form))

    def test_catalog_tiles_show_dot_and_preserve_search_and_draft(self):
        from PySide6.QtWidgets import QLabel
        self.receive_stock()
        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                page = self.invoice(purchase)
                field = page.item_search
                field.browse_toggle.setChecked(True)
                self.query(page, "TR-QA")
                field.search()
                tile = field.inline_results._layout.itemAt(0).widget()
                labels = " ".join(label.text() for label in tile.findChildren(QLabel))
                self.assertEqual(tile.objectName(), "invoiceCatalogTile")
                if purchase:
                    self.assertIn("عند الاستلام", labels)
                    self.assertNotIn("100.00", labels)
                else:
                    for value in ("2324", "2424", "100.00"):
                        self.assertIn(value, labels)
                tile.click()
                self.app.processEvents()
                self.assertTrue(field.inline_results.isVisibleTo(page))
                self.assertEqual(field.text(), "TR-QA")
                field.browse_toggle.setChecked(False)
                self.assertTrue(field.inline_results.isHidden())
                field.browse_toggle.setChecked(True)
                self.assertEqual(field.text(), "TR-QA")
                self.assertEqual(len(page._rows), 1)
                self.assertEqual(field.inline_results._result_count, 1)
                self.assertFalse(field.popup.isVisible())

    def test_battery_only_does_not_reserve_the_dot_column(self):
        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                form = self.invoice(purchase)
                self.query(form, "87654321")
                self.key(form.item_search, "Return")
                table = form._line_table
                self.assertEqual(form._rows[0]["item_id"], self.ids["battery"])
                self.assertTrue(table.headers[table.dot_index].isHidden())

    def test_exact_barcode(self):
        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                f = self.invoice(purchase)
                self.query(f, "12345678")
                self.key(f.item_search, "Return")
                self.assertEqual(
                    [r["item_id"] for r in f._rows],
                    [self.ids["tire"]])
                self.assertEqual(f.item_search.text(), "")

    def test_arabic_digits(self):
        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                f = self.invoice(purchase)
                self.query(f, "١٢٣٤٥٦٧٨")
                self.key(f.item_search, "Return")
                self.assertEqual(
                    [r["item_id"] for r in f._rows],
                    [self.ids["tire"]])

    def test_partial_search_does_not_add(self):
        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                f = self.invoice(purchase)
                f.item_search.browse_toggle.setChecked(True)
                self.query(f, "بطارية")
                f._do_item_search()
                self.assertEqual(f._rows, [])
                self.assertEqual(f.item_search.inline_results._result_count, 1)
                self.assertFalse(f._item_popup.isVisible())

    def test_arrow_selection(self):
        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                f = self.invoice(purchase)
                self.query(f, "بطارية")
                f._do_item_search()
                self.key(f.item_search, "Down")
                self.key(f.item_search, "Return")
                self.assertEqual(
                    [r["item_id"] for r in f._rows],
                    [self.ids["battery"]])

    def test_escape_closes_results(self):
        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                f = self.invoice(purchase)
                self.query(f, "بطارية")
                f._do_item_search()
                self.key(f.item_search, "Escape")
                self.assertFalse(f._item_popup.isVisible())
                self.assertEqual(f._rows, [])

    def test_purchase_rejects_service_barcode(self):
        f = self.invoice(True)
        self.query(f, "11223344")
        self.key(f.item_search, "Return")
        self.assertEqual(f._rows, [])

    def test_inactive_barcode_is_not_added(self):
        self.con.execute(
            "UPDATE items SET active=0 WHERE id=?",
            (self.ids["tire"],))
        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                f = self.invoice(purchase)
                self.query(f, "12345678")
                self.key(f.item_search, "Return")
                self.assertEqual(f._rows, [])

    def test_purchase_shortcuts(self):
        from PySide6.QtGui import QShortcut
        f = self.invoice(True)
        shortcuts = {s.key().toString()
                     for s in f.findChildren(QShortcut)}
        self.assertTrue({"F2", "F9"} <= shortcuts, shortcuts)


    def test_ambiguous_barcode_is_not_added(self):
        self.con.execute(
            "UPDATE items SET code='12345678' WHERE id=?",
            (self.ids["battery"],))
        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                f = self.invoice(purchase)
                self.query(f, "12345678")
                self.key(f.item_search, "Return")
                self.assertEqual(f._rows, [])

    def test_escape_cancels_pending_search(self):
        from PySide6.QtTest import QTest
        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                f = self.invoice(purchase)
                self.query(f, "بطارية")
                self.key(f.item_search, "Escape")
                QTest.qWait(300)
                self.assertFalse(f._item_popup.isVisible())

    def test_purchase_shortcuts_actually_work(self):
        f = self.invoice(True)
        f.stack.activateWindow()
        f.notes.setFocus()
        self.app.processEvents()
        self.key(f.notes, "F2")
        self.assertTrue(f.item_search.hasFocus())
        self.key(f.item_search, "F9")
        self.assertIn("اختر المورد", f.notice.text())

    def result_labels(self, form, query):
        from PySide6.QtWidgets import QLabel

        form.item_search.browse_toggle.setChecked(False)
        self.query(form, query)
        form._do_item_search()
        self.app.processEvents()
        layout = form._item_popup._layout
        self.assertEqual(layout.count(), 2, "SETUP: one matching item and the new-item action")
        button = layout.itemAt(0).widget()
        return [(label.objectName(), label.text().replace("\u2066", "").replace("\u2069", ""))
                for label in button.findChildren(QLabel)]

    def set_tire_spec(self, name):
        self.con.execute("UPDATE items SET name=?, name_norm=? WHERE id=?",
                         (name, norm_ar(name), self.ids["tire"]))
        self.con.execute("INSERT INTO item_attrs (item_id, field_key, value) VALUES (?, 'size', ?)",
                         (self.ids["tire"], "205/60R16"))

    def receive_stock(self, quantities=(3, 5)):
        from morv.infra import purchasing, suppliers

        supplier = suppliers.create(self.con, self.session.user,
                                    suppliers.Supplier(None, "مورد تجريبي", "01012345678"))
        purchasing.post_invoice(
            self.con, self.session.user, request_key="search-stock-fixture",
            supplier_id=supplier.id, supplier_invoice_no="SEARCH-1", invoice_date="2026-11-01",
            lines=[purchasing.PurchaseLine(self.ids["tire"], qty, 80000, dot)
                   for qty, dot in zip(quantities, ("2324", "2424"), strict=True)])

    def test_search_does_not_repeat_tire_size_in_name(self):
        name = "إطار شيلد 205/60R16"
        self.set_tire_spec(name)
        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                labels = self.result_labels(self.invoice(purchase), "205/60R16")
                self.assertEqual(sum(text.count("205/60R16") for _, text in labels), 1,
                                 "SEARCH_DUPLICATE_SIZE")
                self.assertIn(name, [text for _, text in labels])

    def test_search_keeps_size_when_name_has_no_size(self):
        self.set_tire_spec("إطار شيلد")
        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                labels = self.result_labels(self.invoice(purchase), "205/60R16")
                self.assertEqual(sum(text.count("205/60R16") for _, text in labels), 1,
                                 "SEARCH_MISSING_SIZE")

    def test_sale_search_shows_active_tier_price_matching_invoice(self):
        from morv.core.money import fmt, parse_money

        self.con.execute("UPDATE items SET price_retail=130000, price_wholesale=110050, "
                         "price_super=100025 WHERE id=?", (self.ids["tire"],))
        form = self.invoice(False)
        for tier, expected in (("retail", 130000), ("wholesale", 110050), ("super", 100025)):
            with self.subTest(tier=tier):
                form._set_tier(tier)
                labels = self.result_labels(form, "TR-QA")
                self.assertTrue(any(fmt(expected) in text for _, text in labels),
                                "SEARCH_TIER_PRICE")
                self.key(form.item_search, "Down")
                self.key(form.item_search, "Return")
                row = form._rows[-1]
                self.assertEqual(parse_money(row["price_edit"].text()), expected)
                form._remove_row(row)

    def test_sale_search_stock_is_sum_of_lots_and_warns_below_minimum(self):
        from morv.infra import inventory

        self.receive_stock()
        self.assertEqual(inventory.on_hand(self.con, self.ids["tire"]), 8)
        form = self.invoice(False)
        for minimum, status in ((0, "pillOk"), (8, "pillOk"), (9, "pillWarn")):
            with self.subTest(minimum=minimum):
                self.con.execute("UPDATE items SET min_qty=? WHERE id=?", (minimum, self.ids["tire"]))
                labels = self.result_labels(form, "TR-QA")
                self.assertTrue(any(obj == status and "8" in text for obj, text in labels),
                                "SEARCH_STOCK_BALANCE_STATUS")
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_sale_search_zero_stock_is_explicit(self):
        labels = self.result_labels(self.invoice(False), "BT-QA")
        self.assertTrue(any(obj == "pillDanger" and "0" in text for obj, text in labels),
                        "SEARCH_ZERO_STOCK")

    def test_service_search_shows_price_without_stock(self):
        labels = self.result_labels(self.invoice(False), "SV-QA")
        self.assertTrue(any("100.00" in text for _, text in labels), "SEARCH_SERVICE_PRICE")
        self.assertFalse(any(obj in ("pillOk", "pillWarn", "pillDanger") for obj, _ in labels),
                         "SEARCH_SERVICE_HAS_STOCK_BADGE")

    def test_purchase_search_does_not_show_sale_price(self):
        labels = self.result_labels(self.invoice(True), "TR-QA")
        self.assertFalse(any("100.00" in text for _, text in labels), "SEARCH_PURCHASE_SALE_PRICE")

    def test_sale_search_stock_reads_are_batched(self):
        form = self.invoice(False)
        self.receive_stock()
        self.con.execute("UPDATE items SET name='إطار اختبار', name_norm=? WHERE id=?",
                         (norm_ar("إطار اختبار"), self.ids["tire"]))
        self.con.execute("UPDATE items SET name='بطارية اختبار', name_norm=? WHERE id=?",
                         (norm_ar("بطارية اختبار"), self.ids["battery"]))
        form.item_search.browse_toggle.setChecked(False)
        self.query(form, "اختبار")
        statements = []
        self.con.set_trace_callback(statements.append)
        try:
            form._do_item_search()
        finally:
            self.con.set_trace_callback(None)
        self.assertEqual(form._item_popup._layout.count(), 3)
        stock_reads = [sql for sql in statements if "stock_lots" in sql.lower()]
        self.assertEqual(len(stock_reads), 1, "SEARCH_BATCHED_STOCK")
        self.assertFalse(any("select * from items where id" in sql.lower()
                             for sql in statements), "SEARCH_PRICE_N_PLUS_ONE")

    def assert_popup_on_screen(self, search, marker):
        from PySide6.QtCore import QPoint

        popup = search.popup
        screen = search.screen().availableGeometry()
        frame = popup.frameGeometry()
        handle = popup.windowHandle()
        margins = handle.frameMargins() if handle else None
        diagnostic = (
            f"{marker}: platform={self.app.platformName()} screen={screen.getRect()} "
            f"field_origin={search.mapToGlobal(QPoint(0, 0))} field_size={search.size()} "
            f"popup_geometry={popup.geometry().getRect()} popup_frame={frame.getRect()} "
            f"frame_margins={margins} popup_minimum={popup.minimumSize()} "
            f"popup_minimum_hint={popup.minimumSizeHint()} "
            f"content_minimum={popup._content.minimumSize()} "
            f"scroll_viewport={popup._scroll.viewport().size()} "
            f"scroll_range={popup._scroll.verticalScrollBar().maximum()} "
            f"direction={search.layoutDirection()}"
        )
        self.assertTrue(screen.contains(frame), diagnostic)

    def test_search_popup_expands_and_preserves_long_names(self):
        from PySide6.QtWidgets import QLabel

        name = "إطار تجريبي Continental PremiumContact 6 205/60R16 95V"
        self.set_tire_spec(name)
        for purchase in (False, True):
            with self.subTest(purchase=purchase):
                form = self.invoice(purchase)
                search = form.item_search
                search.setFixedWidth(292)
                self.result_labels(form, "TR-QA")
                popup = form._item_popup
                self.assertEqual(search.width(), 292)
                self.assertGreater(popup.width(), search.width(), "SEARCH_POPUP_EXPANSION")
                self.assert_popup_on_screen(search, "SEARCH_POPUP_SCREEN_BOUNDS")
                button = popup._layout.itemAt(0).widget()
                label = next(x for x in button.findChildren(QLabel) if x.text() == name)
                self.assertGreater(label.width(), 0, "SEARCH_NAME_WIDTH")
                self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()),
                                        "SEARCH_NAME_HEIGHT")
                self.assertTrue(button.rect().contains(label.geometry()), "SEARCH_NAME_GEOMETRY")

    def test_search_popup_keeps_all_eight_results_keyboard_reachable(self):
        from PySide6.QtWidgets import QLabel

        for index in range(8):
            name = f"إطار اختبار {index} Continental PremiumContact 6 205/60R16"
            self.con.execute(
                "INSERT INTO items (kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
                "VALUES ('tire',?,?,?,130000,130000,130000)",
                (f"POPUP-{index}", name, norm_ar(name)))
        form = self.invoice(False)
        form.item_search.browse_toggle.setChecked(False)
        self.query(form, "POPUP-")
        form._do_item_search()
        self.app.processEvents()
        popup = form._item_popup
        self.assertEqual(popup._layout.count(), 9)
        self.assert_popup_on_screen(form.item_search, "SEARCH_EIGHT_SCREEN_BOUNDS")
        self.key(form.item_search, "Up")
        button = popup._layout.itemAt(7).widget()
        self.assertTrue(button.isChecked(), "SEARCH_LAST_SELECTED")
        self.assertTrue(any("7" in label.text() for label in button.findChildren(QLabel)
                            if label.objectName() == "cardTitle"))
        self.key(form.item_search, "Return")
        self.assertEqual(len(form._rows), 1)
        self.assertFalse(popup.isVisible())
