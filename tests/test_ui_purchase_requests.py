"""Exercise shortage selection, manual supplier text and quantity-only print documents."""
from datetime import date

from tests.nrv_helpers import NrvBase
from tests.qt_app import get_app, own_widget, require_qt
from morv.infra import purchase_requests as requests


@require_qt()
class PurchaseRequestUiTest(NrvBase):
    def setUp(self):
        super().setUp()
        from morv.ui.session import Session
        self.app = get_app()
        self.session = Session(self.con, self.admin)
        self.extra = self.item("EXTRA")
        self.con.execute("UPDATE items SET min_qty=10 WHERE id=?", (self.tire,))

    def test_create_dialog_edits_and_adds_items(self):
        from PySide6.QtCore import Qt
        from morv.ui.purchase_request_dialog import PurchaseRequestDialog, NeedsModel
        dialog = own_widget(self, PurchaseRequestDialog(self.session))
        self.assertEqual(len(dialog.model.rows), 1)
        self.assertEqual(dialog.model.rows[0][5], 4)
        self.assertFalse(dialog.save_btn.isEnabled())
        dialog.model.setData(dialog.model.index(0, 0), Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)
        self.assertTrue(dialog.save_btn.isEnabled())
        dialog.model.setData(dialog.model.index(0, NeedsModel.QTY), 7)
        dialog.add_item(self.extra, "tire", "EXTRA")
        dialog.add_item(self.extra, "tire", "EXTRA")
        self.assertEqual(len(dialog.model.rows), 2)
        dialog.party.setText("مورد غير مسجل")
        dialog.save()
        self.assertIsNotNone(dialog.saved)
        doc = requests.get(self.con, self.admin, dialog.saved)
        self.assertEqual(doc.supplier_name, "مورد غير مسجل")
        self.assertEqual([(line.item_id, line.qty) for line in doc.lines], [(self.tire, 7), (self.extra, 1)])

    def test_print_and_excel_contain_quantities_not_prices(self):
        from morv.infra.shop import Shop
        from morv.ui import print_doc, printing
        from morv.ui.purchase_request_documents import request_document, request_table
        rid = requests.save(self.con, self.admin, request_key="print-request", day=date.today().isoformat(),
                            lines=((self.tire, 7),))
        saved = requests.get(self.con, self.admin, rid)
        doc = request_document(saved)
        self.assertTrue(doc.quantity_only)
        self.assertEqual(doc.info, [])
        html = print_doc.document_html(Shop(), doc, print_doc.SHAPES["a4"])
        self.assertIn("الكمية", html)
        self.assertNotIn(">السعر<", html)
        self.assertNotIn(">الإجمالي<", html)
        self.assertIsNotNone(printing.compact_document_image(Shop(), doc))
        self.assertEqual(request_table(saved).rows, (("line", ("TR-1", "TR-1", 7)),))

    def test_saved_request_preview_uses_registered_actions(self):
        from morv.ui.purchases_page import PurchasesPage
        from tools.record_action_checks import record_actions, record_buttons

        rid = requests.save(self.con, self.admin, request_key="preview-request", day=date.today().isoformat(),
                            lines=((self.tire, 4),))
        page = own_widget(self, PurchasesPage(self.session))
        page.tabs.setCurrentIndex(1)
        self.assertEqual(page.tabs.tabText(1), "طلبات الشراء")
        page.requests_page.reload(keep_id=rid)
        page.requests_page.show_preview_id(rid)
        buttons = record_buttons(page.requests_page)
        self.assertEqual([b.text() for b in buttons], ["تعديل", "معاينة الطلب"])
        self.assertEqual(buttons[0].objectName(), "primary")
        actions = record_actions(page.requests_page)
        self.assertEqual(set(actions), {"تعديل", "معاينة الطلب"})
        for action in actions.values():
            self.assertFalse(action.icon().isNull(), action.text())

        from unittest.mock import patch
        from PySide6.QtWidgets import QPushButton
        from morv.ui.purchase_request_documents import RequestPrintPreview
        saved = requests.get(self.con, self.admin, rid)
        with patch("morv.ui.purchase_request_documents.RequestPrintPreview.exec") as execute:
            actions["معاينة الطلب"].click()
            execute.assert_called_once()
        preview = own_widget(self, RequestPrintPreview(self.session, saved))
        groups = {b.text(): b.menu() for b in preview.footer.findChildren(QPushButton) if b.menu()}
        self.assertEqual(set(groups), {"تحميل", "إرسال"})
        self.assertEqual([a.text() for a in groups["تحميل"].actions()], ["PDF", "Excel", "صورة PNG"])
        self.assertEqual([a.text() for a in groups["إرسال"].actions()], ["واتساب", "البريد"])
        self.assertTrue(all(not a.icon().isNull() for menu in groups.values() for a in menu.actions()))
        with patch("morv.ui.purchase_request_documents.download") as download:
            groups["تحميل"].actions()[1].trigger()
            download.assert_called_once_with(preview, self.session, saved, "xlsx")
        self.assertTrue(preview.print_btn.isEnabled())

    def test_header_selection_manual_removal_and_folded_notes(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from morv.ui import theme
        from morv.ui.purchase_request_dialog import PurchaseRequestDialog, NeedsModel
        from morv.ui.widgets import DateEdit
        from tools.ui_audit import _settle

        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app, dark=True)
        dialog = own_widget(self, PurchaseRequestDialog(self.session))
        dialog.show()
        _settle(self.app)
        self.assertFalse(dialog.findChildren(DateEdit))
        self.assertTrue(dialog.notes.isHidden())
        self.assertTrue(dialog.view.isColumnHidden(NeedsModel.REMOVE))
        self.assertGreater(dialog.search.mapTo(dialog, dialog.search.rect().topLeft()).x(),
                           dialog.party.mapTo(dialog, dialog.party.rect().topLeft()).x())
        header = dialog.view.horizontalHeader()
        check = header.checkbox
        self.assertTrue(check.isVisibleTo(dialog))
        self.assertEqual(header.logicalIndexAt(check.geometry().center().x()), 0)
        self.assertEqual(check.checkState(), Qt.CheckState.Unchecked)
        QTest.mouseClick(check, Qt.MouseButton.LeftButton)
        self.assertEqual(check.checkState(), Qt.CheckState.Checked)
        self.assertEqual(dialog.model.checked_ids, {self.tire})
        dialog.add_item(self.extra, "tire", "EXTRA")
        _settle(self.app)
        self.assertFalse(dialog.view.isColumnHidden(NeedsModel.REMOVE))
        self.assertEqual(check.checkState(), Qt.CheckState.Checked)
        dialog.model.setData(dialog.model.index(0, 0), Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole)
        self.assertEqual(check.checkState(), Qt.CheckState.PartiallyChecked)
        QTest.mouseClick(check, Qt.MouseButton.LeftButton)
        self.assertEqual(dialog.model.checked_ids, {self.tire, self.extra})
        QTest.mouseClick(check, Qt.MouseButton.LeftButton)
        self.assertFalse(dialog.save_btn.isEnabled())
        self.assertEqual(check.checkState(), Qt.CheckState.Unchecked)
        self.assertIsNone(dialog.model.index(0, NeedsModel.REMOVE).data(Qt.ItemDataRole.DecorationRole))
        self.assertFalse(dialog.model.index(1, NeedsModel.REMOVE).data(Qt.ItemDataRole.DecorationRole).isNull())
        dialog.remove_clicked(dialog.model.index(0, NeedsModel.REMOVE))
        self.assertEqual(dialog.model.rowCount(), 2)
        QTest.mouseClick(dialog.view.viewport(), Qt.MouseButton.LeftButton,
                         pos=dialog.view.visualRect(dialog.model.index(1, NeedsModel.REMOVE)).center())
        self.assertEqual(dialog.model.rowCount(), 1)
        self.assertNotIn(self.extra, dialog.model.checked_ids)
        self.assertTrue(dialog.view.isColumnHidden(NeedsModel.REMOVE))
        dialog.notes_toggle.click()
        self.assertTrue(dialog.notes.isVisibleTo(dialog))
        dialog.notes.setText("ملاحظات تجريبية")
        dialog.notes_toggle.click()
        self.assertTrue(dialog.notes.isHidden())
        self.assertEqual(dialog.notes.text(), "ملاحظات تجريبية")

    def test_enter_in_the_dialog_never_presses_the_add_notes_button(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from morv.ui.purchase_request_dialog import PurchaseRequestDialog
        from tools.ui_audit import _settle

        dialog = own_widget(self, PurchaseRequestDialog(self.session))
        dialog.show()
        _settle(self.app)
        self.assertFalse(dialog.notes_toggle.autoDefault())
        dialog.search.setFocus()
        QTest.keyClick(dialog.search, Qt.Key.Key_Return)
        _settle(self.app)
        self.assertFalse(dialog.notes_toggle.isChecked())
        self.assertTrue(dialog.notes.isHidden())
        dialog.notes_toggle.setFocus()
        QTest.keyClick(dialog.notes_toggle, Qt.Key.Key_Return)      # an explicit choice of the button still works
        self.assertTrue(dialog.notes_toggle.isChecked())

    def test_edit_keeps_original_date_and_existing_notes(self):
        from datetime import timedelta
        from morv.ui.purchase_request_dialog import PurchaseRequestDialog
        from morv.ui.purchase_request_documents import request_document

        earlier = (date.today() - timedelta(days=3)).isoformat()
        rid = requests.save(self.con, self.admin, request_key="old-date-request", day=earlier,
                            lines=((self.tire, 4),), notes="Existing notes")
        dialog = own_widget(self, PurchaseRequestDialog(
            self.session, requests.get(self.con, self.admin, rid)))
        self.assertTrue(dialog.notes_toggle.isChecked())
        self.assertFalse(dialog.notes.isHidden())
        dialog.save()
        saved = requests.get(self.con, self.admin, rid)
        self.assertEqual(saved.day, earlier)
        self.assertEqual(request_document(saved).date, earlier)
        self.assertEqual(saved.notes, "Existing notes")

    def test_search_keyboard_includes_only_result_without_quick_creation(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from morv.ui.purchase_request_dialog import PurchaseRequestDialog

        dialog = own_widget(self, PurchaseRequestDialog(self.session))
        dialog.show()
        dialog.search.setText("EXTRA")
        dialog.search.search()
        self.assertTrue(dialog.search.popup.isVisible())
        QTest.keyClick(dialog.search, Qt.Key.Key_Down)
        QTest.keyClick(dialog.search, Qt.Key.Key_Return)
        self.assertIn(self.extra, dialog.model.checked_ids)
        self.assertEqual(dialog.model.rowCount(), 2)

    def test_measured_checkbox_centres_column_widths_and_editable_style(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QStyleOptionViewItem
        from morv.ui import theme
        from morv.ui.purchase_request_dialog import PurchaseRequestDialog, NeedsModel
        from tools.ui_audit import _settle

        self.addCleanup(theme.apply, self.app)
        self.con.execute("UPDATE items SET min_qty=5 WHERE id=?", (self.extra,))
        dialog = own_widget(self, PurchaseRequestDialog(self.session))
        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            dialog.show()
            _settle(self.app)
            view, model = dialog.view, dialog.model
            header = view.horizontalHeader()
            header_x = header.checkbox.mapToGlobal(header.indicator_rect().center()).x()
            self.assertLessEqual(view.columnWidth(0), 2 * view.rowHeight(0))
            self.assertLess(view.columnWidth(1), view.viewport().width() * 3 // 5)
            for row in range(model.rowCount()):
                index = model.index(row, 0)
                rect = dialog.editor.check_indicator_rect(index)
                self.assertTrue(rect.isValid())
                row_x = view.viewport().mapToGlobal(rect.center()).x()
                self.assertLessEqual(abs(header_x - row_x), 1)
                self.assertLessEqual(abs(rect.center().x() - view.visualRect(index).center().x()), 2)
                for column in (2, 3, 4):
                    self.assertEqual(model.index(row, column).data(Qt.ItemDataRole.TextAlignmentRole),
                                     Qt.AlignmentFlag.AlignCenter)
                expected = "danger" if model.rows[row][3] == 0 else "warn"
                self.assertEqual(model.index(row, 2).data(Qt.ItemDataRole.ForegroundRole).color(),
                                 QColor(theme.current_colors()[expected]))
                option = QStyleOptionViewItem()
                dialog.editor.initStyleOption(option, model.index(row, NeedsModel.QTY))
                self.assertTrue(option.font.bold())
                self.assertEqual(option.backgroundBrush.color(), QColor(theme.current_colors()["primary_soft"]))
            self.assertEqual(view.horizontalScrollBar().maximum(), 0)
            self.assertLess(dialog.notes_toggle.mapToGlobal(dialog.notes_toggle.rect().center()).x(),
                            dialog.save_btn.mapToGlobal(dialog.save_btn.rect().center()).x())
            index = model.index(0, 0)
            prior = index.data(Qt.ItemDataRole.CheckStateRole)
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton,
                             pos=dialog.editor.check_indicator_rect(index).center())
            self.assertNotEqual(index.data(Qt.ItemDataRole.CheckStateRole), prior)

    def test_empty_shortage_table_keeps_manual_addition_available(self):
        from morv.ui.purchase_request_dialog import PurchaseRequestDialog, NeedsModel
        from tools.ui_audit import _settle

        self.con.execute("UPDATE items SET min_qty=0")
        dialog = own_widget(self, PurchaseRequestDialog(self.session))
        dialog.show()
        _settle(self.app)
        self.assertEqual(dialog.model.rowCount(), 0)
        self.assertEqual(dialog.view.empty_text, "لا توجد أصناف ناقصة. يمكنك إضافة صنف من البحث.")
        self.assertFalse(dialog.view.horizontalHeader().checkbox.isEnabled())
        self.assertTrue(dialog.view.isColumnHidden(NeedsModel.REMOVE))
        self.assertFalse(dialog.save_btn.isEnabled())
        dialog.add_item(self.extra, "tire", "EXTRA")
        _settle(self.app)
        self.assertEqual(dialog.model.rowCount(), 1)
        self.assertTrue(dialog.view.horizontalHeader().checkbox.isEnabled())
        self.assertTrue(dialog.save_btn.isEnabled())
        self.assertFalse(dialog.view.isColumnHidden(NeedsModel.REMOVE))
