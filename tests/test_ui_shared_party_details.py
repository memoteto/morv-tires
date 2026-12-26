"""Shared invoice presentation, folded data persistence and supplier selection safety."""
from morv.core.text import ltr
from tests.qt_app import require_qt
from tests.test_ui_pos_customer_lookup import PosFixture


@require_qt()
class SharedPartyDetailsTest(PosFixture):
    def purchase(self):
        from morv.ui.purchases_page import PurchasesPage
        from morv.ui.widgets import dispose
        sid = self.con.execute("INSERT INTO suppliers (name,name_norm,mobile) VALUES (?,?,?)",
                               ("مورد تجريبي", "مورد تجريبي", "01012345678")).lastrowid
        stack = PurchasesPage(self.session)
        self.addCleanup(dispose, stack, self.app)
        stack.resize(1366, 768)
        stack.open_form()
        stack.show()
        self.app.processEvents()
        return stack.form_page, sid

    def add_battery(self, form):
        item = self.con.execute(
            "INSERT INTO items (kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES ('battery','QA-B','QA-B','qa-b',100,100,100)").lastrowid
        form._add_row(item, "battery", "QA-B")
        form._rows[-1]["cost_edit"].setText("10.00")

    def test_purchase_details_tab_switches_and_posts_without_losing_values(self):
        p, sid = self.purchase()
        self.assertTrue(all(not w.isVisibleTo(p) for w in (p.inv_no, p.inv_date, p.notes)))
        p.extra_toggle.click()
        self.app.processEvents()
        self.assertTrue(all(w.isVisibleTo(p) for w in (p.inv_no, p.inv_date, p.notes)))
        p.inv_no.setText("QA-42")
        p.inv_date.setText("2026-11-05")
        p.notes.setText("اختبار التفاصيل")
        p.party_tabs.first.click()                                  # back to the primary tab: nothing is cleared
        self.assertFalse(p.extra_box.isVisibleTo(p))
        self.assertTrue(p.has_draft())
        self.assertIn("●", p.extra_toggle.text())                   # a filled details tab is marked
        for text in ("QA-42", "2026-11-05", "ملاحظة"):
            self.assertIn(text, p.extra_toggle.toolTip())
        p.extra_toggle.click()
        self.assertEqual((p.inv_no.text(), p.inv_date.text(), p.notes.text()),
                         ("QA-42", "2026-11-05", "اختبار التفاصيل"))
        p.party_tabs.first.click()
        p._pick_supplier(sid, "مورد تجريبي", "01012345678")
        self.add_battery(p)
        p.post()
        self.assertIsNotNone(p.posted, p.notice.text())
        self.assertEqual(self.con.execute(
            "SELECT supplier_id,supplier_invoice_no,invoice_date,notes FROM purchase_invoices"
        ).fetchone(), (sid, "QA-42", "2026-11-05", "اختبار التفاصيل"))

    def test_same_selected_field_and_strip_classes(self):
        from morv.infra import customers
        c = customers.create(self.con, self.session.user,
                             customers.Customer(None, "عميل تجريبي", "01012345678"))
        sale = self.page()
        sale.customer.setText(c.mobile)
        sale.customer.accept_query()
        p, sid = self.purchase()
        p._pick_supplier(sid, "مورد تجريبي", c.mobile)
        self.assertTrue(p.sup_search.isVisibleTo(p))
        self.assertEqual(p.sup_search.text(), "مورد تجريبي")
        self.assertFalse(p.sup_search.pending)
        self.assertIs(type(sale.party_info), type(p.party_info))
        self.assertIs(type(sale.extra_box), type(p.extra_box))
        self.assertEqual(p.party_info.kind.objectName(), sale.party_info.kind.objectName())
        self.assertIn(c.mobile, p.party_info.stats.text())
        self.assertIn(c.mobile, sale.party_info.stats.text())

    def test_pending_supplier_blocks_post_and_escape_restores(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        p, sid = self.purchase()
        p._pick_supplier(sid, "مورد تجريبي", "01012345678")
        self.add_battery(p)
        p.sup_search.setText("01099999999")
        p.post()
        self.assertIsNone(p.posted)
        self.assertEqual(self.con.execute("SELECT count(*) FROM purchase_invoices").fetchone()[0], 0)
        self.assertTrue(p.sup_search.pending)
        QTest.keyClick(p.sup_search, Qt.Key.Key_Escape)
        self.assertFalse(p.sup_search.pending)
        self.assertEqual(p.sup_search.text(), "مورد تجريبي")
        p.post()
        self.assertIsNotNone(p.posted, p.notice.text())
        self.assertEqual(self.con.execute("SELECT supplier_id FROM purchase_invoices").fetchone()[0], sid)

    def test_shared_quick_dialog_keeps_supplier_optional_fields(self):
        from morv.ui.party_search import QuickCustomerDialog
        from morv.ui.party_search import _NewSupplierDialog
        from morv.ui.widgets import dispose
        c = QuickCustomerDialog(self.session, "01099998888")
        self.addCleanup(dispose, c, self.app)
        s = _NewSupplierDialog("مورد جديد", "01099997777", self.session)
        self.addCleanup(dispose, s, self.app)
        self.assertEqual(type(c).__base__.__name__, "QuickPartyDialog")
        self.assertIs(type(c).__base__, type(s).__base__)
        self.assertEqual(c.width(), s.width())
        self.assertEqual(c.mobile_edit.text(), "01099998888")
        self.assertEqual(s.name_edit.text(), "مورد جديد")
        s.addr_edit.setText("عنوان تجريبي")
        s.notes_edit.setText("ملاحظة تجريبية")
        s.save()
        self.assertIsNotNone(s.created, s.notice.text())
        self.assertEqual(self.con.execute("SELECT address,notes FROM suppliers").fetchone(),
                         ("عنوان تجريبي", "ملاحظة تجريبية"))

    def service(self):
        return self.con.execute("INSERT INTO items (kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
                                "VALUES ('service','SV-T','خدمة','خدمه',100,100,100)").lastrowid

    def test_sale_and_purchase_share_tabs_and_identical_counters(self):
        from morv.ui.party_search import InvoiceCounters, PartyTabs
        sale = self.page()
        p, _sid = self.purchase()
        self.assertIsInstance(sale.party_tabs, PartyTabs)
        self.assertIsInstance(p.party_tabs, PartyTabs)
        self.assertIs(type(sale.counters), InvoiceCounters)
        self.assertIs(type(p.counters), InvoiceCounters)
        sale._add_row(self.service(), "service", "خدمة")
        self.add_battery(p)
        self.app.processEvents()
        for page in (sale, p):
            self.assertEqual((page.counters.items.text(), page.counters.pieces.text()), (f"{ltr('1')} صنف", f"{ltr('1')} قطعة"))
            self.assertNotIn("سطر", page.counters.items.text())
        self.assertFalse(hasattr(sale, "tier_chip"))
        self.assertFalse(hasattr(sale, "count_chip"))
        self.assertTrue(hasattr(sale, "tier_field"))                       # the tier field itself is untouched

    def test_sale_vehicle_tab_keeps_values_when_switching(self):
        sale = self.page()
        sale.extra_toggle.click()
        self.app.processEvents()
        self.assertTrue(sale.extra_box.isVisibleTo(sale))
        self.assertFalse(sale.party_tabs.widget(0).isVisibleTo(sale))
        sale.plate.setText("123")
        sale.note.setText("ملاحظة")
        sale.party_tabs.first.click()
        self.assertTrue(sale.party_tabs.widget(0).isVisibleTo(sale))
        self.assertIn("●", sale.extra_toggle.text())                        # filled details are marked on their tab
        sale.extra_toggle.click()
        self.assertEqual((sale.plate.text(), sale.note.text()), ("123", "ملاحظة"))

    def test_pre_discount_total_shows_only_with_a_discount(self):
        sale = self.page()
        sale._add_row(self.service(), "service", "خدمة")
        self.app.processEvents()
        self.assertFalse(sale.subtotal_row.isVisibleTo(sale))
        sale.invoice_disc.setText("10.00")
        self.assertTrue(sale.subtotal_row.isVisibleTo(sale))
        sale.invoice_disc.setText("0.00")
        self.assertFalse(sale.subtotal_row.isVisibleTo(sale))
        sale._rows[0]["disc_edit"].setText("5.00")
        self.assertTrue(sale.subtotal_row.isVisibleTo(sale))

    def test_only_success_and_info_go_to_the_toast(self):
        from unittest import mock
        from morv.ui.notifications import route_message
        sale = self.page()
        with mock.patch("morv.ui.notifications.notify") as toast:
            route_message(sale.notice, "تم", "success")
            route_message(sale.notice, "تنبيه", "warn")
            route_message(sale.notice, "خطأ", "error")
        self.assertEqual(toast.call_count, 1)
        self.assertIn("خطأ", sale.notice.text())

    def test_quantity_stepper_is_shared_and_steps_whole_numbers(self):
        from morv.ui.qty_stepper import QtyStepper
        p, _sid = self.purchase()
        self.add_battery(p)
        sale = self.page()
        sale._add_row(self.service(), "service", "خدمة")
        for row in (p._rows[0], sale._rows[0]):
            spin = row["qty_spin"]
            before = spin.value()
            stepper, = row["widget"].findChildren(QtyStepper)
            stepper.plus.click()
            self.assertEqual(spin.value(), before + 1)
            stepper.minus.click()
            self.assertEqual(spin.value(), before)

    def test_items_cards_have_no_title_and_search_sits_in_their_header(self):
        from PySide6.QtWidgets import QLabel
        sale = self.page()
        p, _sid = self.purchase()
        for page, old_title in ((sale, "الأصناف والخدمات"), (p, "الأصناف المستلمة")):
            texts = {label.text() for label in page.findChildren(QLabel)}
            self.assertNotIn(old_title, texts)
            card = page.item_search.parentWidget()
            while card is not None and card.objectName() != "cardHead":
                card = card.parentWidget()
            self.assertIsNotNone(card, "the search belongs to the card header")

    def test_purchase_items_total_shows_only_when_it_differs_from_the_invoice_total(self):
        p, _sid = self.purchase()
        self.assertFalse(p.sub_row.isVisibleTo(p))                          # empty invoice
        self.add_battery(p)
        p._refresh_summary()
        self.assertEqual(p._sub_lbl.text().replace("\u200e", ""), p._total_lbl.text().replace(" ج.م", "").replace("\u200e", ""))
        self.assertFalse(p.sub_row.isVisibleTo(p))                          # nothing separates the two figures
        p.ship.setText("5.00")
        p._refresh_summary()
        self.assertTrue(p.sub_row.isVisibleTo(p))                           # freight makes them differ
        p.ship.setText("0.00")
        p._refresh_summary()
        self.assertFalse(p.sub_row.isVisibleTo(p))
        p._rows[0]["disc_edit"].setText("1.00")
        p._refresh_summary()
        self.assertTrue(p.sub_row.isVisibleTo(p))                           # a line discount makes them differ

    def test_tab_labels_are_never_cut_in_either_weight(self):
        from PySide6.QtGui import QFont, QFontMetrics
        sale = self.page()
        p, _sid = self.purchase()
        for page in (sale, p):
            page.resize(1000, 700)
            page.show()
            self.app.processEvents()
            for button in (page.party_tabs.first, page.extra_toggle):
                font = QFont(button.font())
                font.setWeight(QFont.Weight.DemiBold)
                need = QFontMetrics(font).horizontalAdvance(button.text())
                self.assertGreaterEqual(button.width(), need + 28, button.text())
