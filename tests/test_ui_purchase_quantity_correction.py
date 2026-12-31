"""Purchase quantity correction UI: a direct dialog, manager-only, with its own reversal dialog."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QDialog

from tests.qt_app import get_app, own_widget, require_qt


@require_qt()
class PurchaseQuantityCorrectionUiTest(unittest.TestCase):
    def test_review_quantity_edit_preserves_posting_date(self):
        from morv.ui.purchase_quantity_correction_dialog import PurchaseQuantityCorrectionDialog
        dlg = own_widget(self, PurchaseQuantityCorrectionDialog(self.session, self.invoice()))
        dlg.posting.setText("2026-11-14")
        dlg.qty.setValue(12)
        self.assertEqual(dlg.posting.text(), "2026-11-14")
        self.assertEqual(dlg._preview.posting_date, "2026-11-14")

    def setUp(self):
        from morv.infra import purchase_view, purchasing, quantity_corrections, users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.clerk = users.create_user(self.con, self.admin, "clerk1", "موظف", "Clerk12345", "cashier")
        self.session = Session(self.con, self.admin)
        self.app = get_app()
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        self.sup = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        self.item = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('tire','TR-PUI','TR-PUI','tr-pui',200000,190000,180000) RETURNING id").fetchone()[0]
        self.inv = purchasing.post_invoice(
            self.con, self.admin, request_key="puc-buy-0001", supplier_id=self.sup, supplier_invoice_no="S-1",
            invoice_date="2026-11-01", lines=[purchasing.PurchaseLine(self.item, 10, 10000000, "2024")])
        self.purchase_view, self.purchasing, self.quantity_corrections, self.users = (
            purchase_view, purchasing, quantity_corrections, users)

    def invoice(self):
        return self.purchase_view.get_invoice(self.con, self.inv.id)

    def actions(self, session=None):
        from tools.record_action_checks import record_actions
        from morv.ui.purchases_page import PurchasesListPage
        page = own_widget(self, PurchasesListPage(session or self.session))
        page.show()
        page.build_preview(self.inv.id)
        return set(record_actions(page))

    def test_action_appears_for_a_manager_only(self):
        from morv.ui.session import Session
        self.assertIn("تصحيح كمية شراء", self.actions())
        self.users.set_permission(self.con, self.session.user, self.clerk.id, "purchases.correct_quantity", True)
        self.assertNotIn("تصحيح كمية شراء", self.actions(Session(self.con, self.clerk)))

    def test_dialog_shows_impact_and_posts_a_quantity_increase(self):
        from morv.ui.purchase_quantity_correction_dialog import PurchaseQuantityCorrectionDialog
        dlg = own_widget(self, PurchaseQuantityCorrectionDialog(self.session, self.invoice()))
        dlg.show()
        self.assertEqual(dlg.qty.value(), 10)
        self.assertFalse(dlg.save_btn.isEnabled())
        dlg.qty.setValue(12)
        self.assertTrue(dlg.save_btn.isEnabled())
        self.assertEqual(dlg.direction.findChild(type(dlg.reason)).text(), "زيادة")
        dlg.save()
        self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 0)
        dlg.reason.setText("الكمية الفعلية المستلمة اثنا عشر")
        dlg.confirm.setChecked(True)
        if not dlg.period_confirm.isHidden():
            dlg.period_confirm.setChecked(True)
        with mock.patch("morv.ui.purchase_quantity_correction_dialog.ask", return_value=True):
            dlg.save()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)
        row = self.con.execute("SELECT direction, qty FROM quantity_corrections").fetchone()
        self.assertEqual(row, ("increase", 2))
        view = self.invoice().lines[0]
        self.assertEqual(view.qty, 10)                            # the posted line itself never changes
        self.assertEqual((view.corrected_qty, view.corrected_unit_cost), (12, 8333333))
        dlg2 = own_widget(self, PurchaseQuantityCorrectionDialog(self.session, self.invoice()))
        self.assertEqual(dlg2.qty.value(), 12)
        self.assertEqual(dlg2.current.findChild(type(dlg.reason)).text().strip("⁦⁩"), "12")
        self.assertFalse(dlg2.save_btn.isEnabled())

    def test_cost_total_stays_fixed_through_a_decrease(self):
        from morv.ui.purchase_quantity_correction_dialog import PurchaseQuantityCorrectionDialog
        dlg = own_widget(self, PurchaseQuantityCorrectionDialog(self.session, self.invoice()))
        dlg.show()
        dlg.qty.setValue(8)
        self.assertEqual(dlg.direction.findChild(type(dlg.reason)).text(), "نقص")
        dlg.reason.setText("نقص عند الفحص")
        dlg.confirm.setChecked(True)
        if not dlg.period_confirm.isHidden():
            dlg.period_confirm.setChecked(True)
        with mock.patch("morv.ui.purchase_quantity_correction_dialog.ask", return_value=True):
            dlg.save()
        cost_total = self.con.execute(
            "SELECT cost_total FROM cost_layers WHERE purchase_line_id=?",
            (self.con.execute("SELECT id FROM purchase_lines").fetchone()[0],)).fetchone()[0]
        self.assertEqual(cost_total, 100000000)                     # 10 * 10,000,000, unchanged by the correction

    def test_reversal_needs_its_own_confirmation_and_restores_the_quantity(self):
        from morv.ui.purchase_quantity_correction_dialog import (PurchaseQuantityCorrectionDialog,
                                                                  PurchaseQuantityReversalDialog)
        dlg = own_widget(self, PurchaseQuantityCorrectionDialog(self.session, self.invoice()))
        dlg.show()
        dlg.qty.setValue(12)
        dlg.reason.setText("سبب")
        dlg.confirm.setChecked(True)
        if not dlg.period_confirm.isHidden():
            dlg.period_confirm.setChecked(True)
        with mock.patch("morv.ui.purchase_quantity_correction_dialog.ask", return_value=True):
            dlg.save()
        rev = own_widget(self, PurchaseQuantityReversalDialog(self.session, self.invoice()))
        rev.show()
        self.assertIn("زيادة", rev.remaining.text())
        unit_cost_text = rev.unit_cost.findChild(type(rev.reason)).text()
        self.assertIn("83,333.33", unit_cost_text)                  # current: 100,000,000 / 12 piasters
        self.assertIn("100,000.00", unit_cost_text)                 # restored: 100,000,000 / 10 piasters
        rev.save()
        self.assertEqual(self.con.execute(
            "SELECT count(*) FROM quantity_corrections WHERE kind='reversal'").fetchone()[0], 0)
        rev.reason.setText("سبب العكس")
        rev.confirm.setChecked(True)
        if not rev.period_confirm.isHidden():
            rev.period_confirm.setChecked(True)
        with mock.patch("morv.ui.purchase_quantity_correction_dialog.ask", return_value=True):
            rev.save()
        self.assertEqual(rev.result(), QDialog.DialogCode.Accepted)
        lot_qty = self.con.execute("SELECT qty_on_hand FROM stock_lots").fetchone()[0]
        self.assertEqual(lot_qty, 10)                               # back to the purchase's own recorded quantity

    def test_preview_table_shows_an_active_correction_with_its_posting_date(self):
        from morv.ui.purchase_quantity_correction_dialog import PurchaseQuantityCorrectionDialog
        from morv.ui.purchases_page import PurchasesListPage
        dlg = own_widget(self, PurchaseQuantityCorrectionDialog(self.session, self.invoice()))
        dlg.show()
        dlg.qty.setValue(12)
        dlg.reason.setText("سبب")
        dlg.confirm.setChecked(True)
        if not dlg.period_confirm.isHidden():
            dlg.period_confirm.setChecked(True)
        with mock.patch("morv.ui.purchase_quantity_correction_dialog.ask", return_value=True):
            dlg.save()
        page = own_widget(self, PurchasesListPage(self.session))
        page.show()
        captured = {}
        original = page.summary_table

        def spy(headers, rows, **kw):
            if headers and headers[0] == "المستند":
                captured["rows"] = rows
            return original(headers, rows, **kw)

        with mock.patch.object(page, "summary_table", side_effect=spy):
            page.build_preview(self.inv.id)
        self.assertEqual(len(captured.get("rows", [])), 1)
        _doc, _line_no, _qty, date_shown, status = captured["rows"][0]
        self.assertTrue(date_shown)
        self.assertEqual(status, "فعّال")
