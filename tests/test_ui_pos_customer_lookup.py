"""POS customer lookup: customers beyond the preloaded first 300 are found by name or mobile."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import capture_refusals, get_app, require_qt


class PosFixture(unittest.TestCase):
    def setUp(self):
        self.shown = capture_refusals(self)
        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.addCleanup(self.con.close)
        admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.session = Session(self.con, admin)
        self.app = get_app()

    def page(self, width=1366, height=600):
        from morv.ui.pos_page import PosPage
        from morv.ui.widgets import dispose
        p = PosPage(self.session)
        self.addCleanup(dispose, p, self.app)
        p.resize(width, height)
        p.show()
        self.app.processEvents()
        return p

    def inside_page(self, p, button):
        from PySide6.QtCore import QPoint
        top_left = button.mapTo(p, QPoint(0, 0))
        return (top_left.x() >= 0 and top_left.y() >= 0
                and top_left.x() + button.width() <= p.width() and top_left.y() + button.height() <= p.height())


@require_qt()
class PosCustomerLookupBeyond300Test(PosFixture):
    def setUp(self):
        super().setUp()
        for i in range(320):
            self.con.execute("INSERT INTO customers (name, name_norm, mobile, credit_limit) VALUES (?,?,?,0)",
                             (f"عميل {i:03d}", f"عميل {i:03d}", f"010{i:08d}"))
        self.con.execute("INSERT INTO customers (name, name_norm, mobile, credit_limit) "
                         "VALUES ('ياسر الأخير','ياسر الاخير','01099999999',0)")

    def test_live_lookup_does_not_preload_and_finds_customer_beyond_300(self):
        from unittest.mock import patch
        from morv.infra import customers
        with patch.object(customers, "search", wraps=customers.search) as lookup:
            p = self.page()
            lookup.assert_not_called()
        self.assertEqual(customers.count(self.con), 321)
        p.customer.setText("01099999999")
        p.customer.accept_query()
        self.assertEqual(p.customer.text(), "ياسر الأخير")
        self.assertEqual(p.notice.text(), "")

    def test_a_typed_name_beyond_the_preload_is_found(self):
        p = self.page()
        p.customer.setText("ياسر الأخير")
        p.customer.accept_query()
        self.assertEqual(p.customer.text(), "ياسر الأخير")
        self.assertEqual(p._customer[2], "01099999999")

    def test_typing_loads_visible_matches_beyond_300(self):
        p = self.page()
        p.customer.setText("ياسر")
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLabel
        QTest.qWait(400)
        self.assertTrue(p.customer.popup.isVisible())
        self.assertTrue(any("ياسر الأخير" == label.text()
                            for label in p.customer.popup.findChildren(QLabel)))

    def test_an_unknown_mobile_still_warns_and_does_not_duplicate_items(self):
        p = self.page()
        before = self.con.execute("SELECT count(*) FROM customers").fetchone()[0]
        p.customer.setText("01011112222")
        p.customer.accept_query()
        self.assertIn("لا يوجد عميل مسجّل", p.notice.text())
        self.assertEqual(self.con.execute("SELECT count(*) FROM customers").fetchone()[0], before)
        self.assertIsNone(p._customer[0])
        self.assertTrue(p.customer.pending)
        self.assertEqual(len(p.customer.popup.buttons), 2)

@require_qt()
class PosSelectedCustomerRefreshTest(PosFixture):
    def workspace(self):
        from morv.ui.sales_page import SalesWorkspace
        from morv.ui.widgets import dispose
        ws = SalesWorkspace(self.session)
        self.addCleanup(dispose, ws, self.app)
        ws.resize(1366, 768)
        ws.show()
        self.assertTrue(ws.open_form())
        self.app.processEvents()
        return ws

    def customer_with_draft(self):
        from morv.core.text import norm_ar
        ws = self.workspace()
        p = ws.form_page
        cid = self.con.execute(
            "INSERT INTO customers (name,name_norm,mobile,credit_limit) VALUES(?,?,?,?) RETURNING id",
            ("عميل قديم", norm_ar("عميل قديم"), "01012345678", 15000)).fetchone()[0]
        item = self.con.execute(
            "INSERT INTO items (kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES('service','QA94','Test','test',10000,9000,8000) RETURNING id").fetchone()[0]
        p.customer.setText("01012345678")
        p.customer.close_results()
        p.customer.accept_query()
        self.assertEqual(p._customer[0], cid)
        self.assertEqual(p.customer.text(), "عميل قديم")
        row = p._add_row(item, "service", "Test", qty=2)
        self.assertEqual(row["price_edit"].text(), "100.00")
        row["disc_edit"].setText("5.00")
        p.invoice_disc.setText("3.00")
        p.note.setText("QA94 draft")
        p.plate.setText("123")
        p.odometer.setText("100")
        index = p.pay1_method.findData("credit")
        self.assertGreaterEqual(index, 0)
        p.pay1_method.setCurrentIndex(index)
        self.assertEqual(p.pay1_method.currentData(), "credit")
        return ws, p, cid, row

    @staticmethod
    def draft(p, row):
        return (
            p._request_key, p._customer[0], p.tier, row["qty_spin"].value(),
            row["price_edit"].text(), row["auto_price"], row["disc_edit"].text(),
            p.invoice_disc.text(), p.note.text(), p.plate.text(), p.odometer.text(),
            p.pay1_method.currentData(), p.total_minor(), len(p._rows),
        )

    def test_resuming_draft_refreshes_customer_without_repricing_or_writing(self):
        from morv.infra import customers
        ws, p, cid, row = self.customer_with_draft()
        saved = self.draft(p, row)
        old_hint = p.credit_hint.text()
        ws.show_invoice_list()
        self.app.processEvents()
        c = customers.get(self.con, cid)
        c.name, c.mobile, c.credit_limit = "عميل جديد", "01087654321", 25000
        c.price_level = "wholesale"
        c.vehicles = [customers.Vehicle(make="Toyota", model="Corolla")]
        customers.update(self.con, self.session.user, c)
        before = tuple(self.con.iterdump())
        self.assertTrue(ws.open_form())
        self.app.processEvents()
        self.assertIs(ws.form_page, p)
        self.assertEqual(self.draft(p, row), saved)
        self.assertIs(p._rows[0], row)
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertEqual(p.customer.text(), "عميل جديد")
        self.assertEqual(p.customer.selected_text, "عميل جديد")
        self.assertIn("01087654321", p.cust_stats.text())
        self.assertNotEqual(p.credit_hint.text(), old_hint)
        self.assertIn("250.00", p.credit_hint.text())
        self.assertIn("Toyota Corolla", p.plate.placeholderText())
        self.assertEqual(p._customer, customers.search(self.con, "01087654321")[0])
        self.assertFalse(p.customer.pending)
        p.customer.setText("01087654321")
        p.customer.close_results()
        p.customer.accept_query()
        self.assertEqual(p._customer[0], cid)
        self.assertEqual(p.customer.text(), "عميل جديد")
        self.assertEqual(p._customer[2], "01087654321")
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_refresh_keeps_pending_query_and_updates_escape_target(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from morv.infra import customers
        ws, p, cid, row = self.customer_with_draft()
        p.customer.setText("بحث بديل")
        p.customer.close_results()
        self.assertTrue(p.customer.pending)
        saved = self.draft(p, row)
        ws.show_invoice_list()
        c = customers.get(self.con, cid)
        c.name = "عميل جديد"
        customers.update(self.con, self.session.user, c)
        before = tuple(self.con.iterdump())
        self.assertTrue(ws.open_form())
        self.assertEqual(p.customer.text(), "بحث بديل")
        self.assertTrue(p.customer.pending)
        self.assertEqual(p.customer.selected_text, "عميل جديد")
        QTest.keyClick(p.customer, Qt.Key.Key_Escape)
        self.assertEqual(p.customer.text(), "عميل جديد")
        self.assertFalse(p.customer.pending)
        self.assertEqual(self.draft(p, row), saved)
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_inactive_and_deleted_customer_remain_selected_and_are_refused(self):
        from morv.infra import customers
        ws, p, cid, row = self.customer_with_draft()
        saved = self.draft(p, row)
        for change, message in (
            (lambda: customers.set_active(self.con, self.session.user, cid, False), "العميل موقوف"),
            (lambda: customers.delete(self.con, self.session.user, cid), "العميل غير موجود"),
        ):
            with self.subTest(message=message):
                ws.show_invoice_list()
                change()
                before = tuple(self.con.iterdump())
                self.assertTrue(ws.open_form())
                self.assertEqual(self.draft(p, row), saved)
                self.assertEqual(p.cust_kind.text(), message)
                self.assertIn(message, p.credit_hint.text())
                self.assertFalse(p.customer.pending)
                p.post()
                self.assertIsNone(p.posted)
                self.assertEqual(tuple(self.con.iterdump()), before)



@require_qt()
class PosCustomerNoteTest(PosFixture):
    def test_the_note_on_the_customer_card_is_shown_when_the_customer_is_picked(self):
        from morv.infra import customers
        from morv.infra.customers import Customer
        by = self.session.user
        warned = customers.create(self.con, by, Customer(None, "بكر الوهمي", "01000000012", notes="لا يُباع له آجل"))
        plain = customers.create(self.con, by, Customer(None, "أحمد الوهمي", "01000000011"))
        form = self.page()
        form._pick_customer(customers.get_search_row(self.con, warned.id))
        self.assertIn("لا يُباع له آجل", form.notice.text())
        self.assertFalse(form.notice.isHidden())
        form._pick_customer(customers.get_search_row(self.con, plain.id))
        self.assertEqual(form.notice.text(), "")
        self.assertTrue(form.notice.isHidden())
