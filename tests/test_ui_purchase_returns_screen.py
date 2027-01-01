"""A purchase return is reachable from the purchases screen, not only from under its supplier."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import get_app, require_qt


@require_qt()
class PurchaseReturnsOnPurchasesScreenTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import suppliers, users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.session = Session(self.con, self.admin)
        from morv.infra.suppliers import Supplier
        self.supplier = suppliers.create(self.con, self.admin, Supplier(None, "مورد الشرقاوي", "01500000002"))
        self.app = get_app()

    def _page(self, session=None):
        from morv.ui.purchases_page import PurchasesListPage
        from morv.ui.widgets import dispose
        page = PurchasesListPage(session or self.session)
        self.addCleanup(dispose, page, self.app)
        return page

    def test_the_purchases_screen_offers_the_returns_list(self):
        page = self._page()
        self.assertIsNotNone(page.returns_btn, "a purchase return had no trace on the purchases screen")
        self.assertEqual("مرتجعات الشراء", page.returns_btn.text())

    def test_the_returns_list_without_a_supplier_covers_them_all(self):
        from morv.ui.purchase_return_dialogs import SupplierReturnsDialog
        from morv.ui.widgets import dispose
        dlg = SupplierReturnsDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        self.assertIn("مرتجعات الشراء", dlg.title_label.text())
        self.assertIn("لا توجد مرتجعات شراء بعد", dlg.note.text())

    def test_the_returns_list_of_one_supplier_still_names_him(self):
        from morv.ui.purchase_return_dialogs import SupplierReturnsDialog
        from morv.ui.widgets import dispose
        dlg = SupplierReturnsDialog(self.session, self.supplier.id, self.supplier.name)
        self.addCleanup(dispose, dlg, self.app)
        self.assertIn(self.supplier.name, dlg.title_label.text())
        self.assertIn("لهذا المورد", dlg.note.text())

    def test_supplier_account_is_local_and_combines_history_without_communication(self):
        from morv.ui.purchase_return_dialogs import SupplierReturnsDialog
        from tests.qt_app import own_widget

        dialog = own_widget(self, SupplierReturnsDialog(self.session, self.supplier.id, self.supplier.name,
                                                        with_statement=True))
        self.assertEqual(dialog.statement_panel.statement.closing, 0)
        self.assertEqual(dialog._statement_tabs.tabText(1), "سجل السندات")
        self.assertFalse(dialog.statement_panel.isHidden())
        self.assertTrue(dialog.history_panel.isHidden())
        dialog._statement_tabs.setCurrentIndex(1)
        self.assertFalse(dialog.history_panel.isHidden())
        self.assertTrue(dialog.statement_panel.isHidden())

    def test_a_cashier_is_offered_neither(self):
        from morv.infra import users
        from morv.ui.session import Session
        clerk = users.create_user(self.con, self.admin, "clerk", "موظف", "Clerk12345", "cashier")
        page = self._page(Session(self.con, clerk))
        self.assertIsNone(page.returns_btn)

    def test_the_invoice_view_carries_the_supplier_id_the_return_needs(self):
        from morv.infra import items, purchase_view, purchasing
        from morv.infra.items import Item
        from morv.infra.purchasing import PurchaseLine
        tire = items.create(self.con, self.admin, Item(
            id=None, kind="tire", code="TR-1", name="إطار اختبار", price_retail=645000,
            brand="Michelin", model="Primacy 4",
            attrs={"size": "205/55r16", "li": "91", "si": "V", "cat": "ملاكي", "cons": "Radial"}))
        posted = purchasing.post_invoice(
            self.con, self.admin, request_key="pr-key-0001", supplier_id=self.supplier.id,
            supplier_invoice_no="SUP-1", invoice_date="2026-01-05",
            lines=[PurchaseLine(tire.id, 2, 300000, dot="0124")])
        view = purchase_view.get_invoice(self.con, posted.id)
        self.assertEqual(self.supplier.id, view.supplier_id)

    def test_an_invoice_preview_offers_a_return_to_its_own_supplier(self):
        from tools.record_action_checks import record_actions
        posted = self._an_invoice()
        page = self._page()
        page.show_preview((posted.id,))
        self.app.processEvents()
        shown = record_actions(page)
        self.assertIn("إنشاء مرتجع شراء", shown)

    def test_invoice_scoped_history_opens_only_related_whole_documents(self):
        from unittest.mock import patch
        from morv.infra import purchase_returns
        from morv.ui.purchase_return_dialogs import SupplierReturnsDialog
        from tools.record_action_checks import invoke_record_action, record_actions
        from tests.qt_app import own_widget

        invoice = self._an_invoice()
        other = self._an_invoice()
        line = self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (invoice.id,)).fetchone()[0]
        second = self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (other.id,)).fetchone()[0]
        returned = purchase_returns.post_return(
            self.con, self.admin, request_key="ui-return-scope", supplier_id=self.supplier.id,
            lines=[purchase_returns.ReturnLine(line, 1), purchase_returns.ReturnLine(second, 1)],
            reason="مرتجع تجريبي")
        unrelated = self._an_invoice()
        before = tuple(self.con.iterdump())
        page = self._page()
        page.show_preview_id(invoice.id)
        actions = record_actions(page)
        self.assertIn("مرتجعات الفاتورة", actions)
        self.assertNotIn("إرسال بالبريد", actions)

        def inspect(dialog):
            self.assertEqual(dialog.invoice_id, invoice.id)
            self.assertEqual([(r.key, r.cells[4]) for r in dialog.model.rows],
                             [(returned.id, returned.total)])
            return 0

        with patch.object(SupplierReturnsDialog, "exec", autospec=True, side_effect=inspect) as opened:
            invoke_record_action(actions["مرتجعات الفاتورة"])
            opened.assert_called_once()
        dlg = own_widget(self, SupplierReturnsDialog(self.session, invoice_id=unrelated.id))
        self.assertEqual(dlg.model.rows, [])
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_a_cashier_gets_no_return_action_on_an_invoice(self):
        from tools.record_action_checks import record_actions
        from morv.infra import users
        from morv.ui.session import Session
        posted = self._an_invoice()
        clerk = users.create_user(self.con, self.admin, "clerk2", "موظف٢", "Clerk12345", "cashier")
        users.set_permission(self.con, self.admin, clerk.id, "items.cost_view", True)   # may read, may not post
        page = self._page(Session(self.con, clerk))
        page.show_preview((posted.id,))
        self.app.processEvents()
        shown = record_actions(page)
        self.assertNotIn("إنشاء مرتجع شراء", shown)
        self.assertIn("معاينة الفاتورة", shown)
        self.assertNotIn("إرسال بالبريد", shown)

        from unittest.mock import patch
        with patch("morv.ui.printing.ReportPreview") as preview:
            page.preview_invoice(posted.id)
            preview.assert_called_once()
            table = preview.call_args.args[1]
            self.assertEqual(table.rows[-1][1][-1], 600000)
            self.assertIn("ليس فاتورة ضريبية صادرة من المحل", table.subtitle)
            preview.return_value.exec.assert_called_once()

    def _an_invoice(self):
        import uuid

        from morv.infra import items, purchasing
        from morv.infra.items import Item
        from morv.infra.purchasing import PurchaseLine
        tire = items.create(self.con, self.admin, Item(
            id=None, kind="tire", code=f"TR-{uuid.uuid4().hex[:6]}", name="إطار اختبار", price_retail=645000,
            brand="Michelin", model="Primacy 4",
            attrs={"size": "205/55r16", "li": "91", "si": "V", "cat": "ملاكي", "cons": "Radial"}))
        return purchasing.post_invoice(
            self.con, self.admin, request_key=uuid.uuid4().hex, supplier_id=self.supplier.id,
            supplier_invoice_no=f"SUP-{uuid.uuid4().hex[:8]}", invoice_date="2026-01-05",
            lines=[PurchaseLine(tire.id, 2, 300000, dot="0124")])
