"""W3 regression checks for shared summary components inside a neutral modal."""
import unittest

from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt


@require_qt()
class CentralSummaryTest(unittest.TestCase):
    def setUp(self):
        self.app = get_app()
        assert_no_widget_leaks(self)

    def test_long_summary_caption_wraps_when_stacked_inside_a_new_modal(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        from morv.ui import theme
        from morv.ui.listpage import SummaryDetailRow
        from morv.ui.modal import Modal

        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app)
        title = ("إجمالي القيمة المستحقة بعد خصم جميع المبالغ المسددة "
                 "والتسويات المعتمدة حتى نهاية الفترة المحاسبية")
        amount = "123,456,789.01"
        dlg = own_widget(self, Modal("ملخص تجريبي", size="small"))
        detail = SummaryDetailRow(title, amount)
        dlg.body.addWidget(detail)
        dlg.add_footer("إغلاق", dlg.accept)
        dlg.show()
        QTest.qWait(100)

        self.assertEqual(dlg.layoutDirection(), Qt.LayoutDirection.RightToLeft)
        self.assertTrue(detail._stacked)
        self.assertEqual(detail.key_label.text(), title)
        self.assertTrue(detail.value_label.text().endswith(amount))
        self.assertGreater(detail.key_label.fontMetrics().horizontalAdvance(title),
                           detail.key_label.width(), "fixture must exceed the available caption width")
        self.assertTrue(detail.key_label.wordWrap(), "stacked summary captions must wrap")
        self.assertGreater(detail.key_label.heightForWidth(detail.key_label.width()),
                           detail.key_label.fontMetrics().height())
        self.assertGreaterEqual(detail.key_label.height(),
                                detail.key_label.heightForWidth(detail.key_label.width()))
        self.assertLess(detail.key_label.geometry().bottom(), detail.value_label.geometry().top())
        self.assertTrue(detail.rect().contains(detail.key_label.geometry()))
        self.assertTrue(detail.rect().contains(detail.value_label.geometry()))
        self.assertLessEqual(dlg.scroll.widget().width(), dlg.scroll.viewport().width())
        self.assertTrue(dlg.footer.isVisible())
        self.assertEqual(detail.styleSheet(), "")

        detail.set_value("0.00")
        QTest.qWait(100)
        self.assertTrue(detail.value_label.text().endswith("0.00"))
        self.assertEqual(detail.key_label.text(), title)
        self.assertTrue(detail.key_label.wordWrap())
