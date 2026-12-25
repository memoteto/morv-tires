"""A history dialog used read-only, with nothing to reverse, opens and shows its records."""
import unittest

from tests.qt_app import get_app, own_widget, require_qt


@require_qt()
class ReadOnlyHistoryTest(unittest.TestCase):
    def test_a_history_with_no_reversal_opens_selects_and_never_enables_the_button(self):
        from PySide6.QtCore import QItemSelectionModel
        from morv.ui.document_table import HistoryDialog, HistoryRecord
        app = get_app()
        dialog = own_widget(self, HistoryDialog("آخر 300 إصدار", headings=["الإصدار", "التاريخ"],
                                                reverse_text="غير قابل للعكس"))
        dialog.set_records([HistoryRecord(1, ["1", "2026-12-01"], False, "تفاصيل الإصدار الأول"),
                            HistoryRecord(2, ["2", "2026-12-02"], False, "تفاصيل الإصدار الثاني")])
        dialog.show()
        app.processEvents()
        dialog.view.selectionModel().select(
            dialog.proxy.index(0, 0), QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows)
        app.processEvents()
        self.assertEqual(dialog.selected_record().key, dialog.model.rows[dialog.proxy.mapToSource(dialog.proxy.index(0, 0)).row()].key)
        self.assertIn("تفاصيل", dialog.detail.toPlainText())
        self.assertEqual(dialog.reverse_btn.text(), "غير قابل للعكس")
        self.assertFalse(dialog.reverse_btn.isEnabled())

    def test_a_subclass_that_forgets_to_override_fails_loudly_not_silently(self):
        from morv.ui.document_table import HistoryDialog
        with self.assertRaises(NotImplementedError):
            HistoryDialog.reverse_selected(None)


if __name__ == "__main__":
    unittest.main()
