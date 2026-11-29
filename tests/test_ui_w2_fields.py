"""W2 field title regression checks using the existing central field API."""
import unittest

from tests.qt_app import assert_no_widget_leaks, own_widget, require_qt


@require_qt()
class CentralFieldTitleTest(unittest.TestCase):
    def setUp(self):
        assert_no_widget_leaks(self)

    def test_long_title_can_wrap_in_regular_and_permission_fields(self):
        from PySide6.QtWidgets import QLabel, QLineEdit

        from morv.ui.widgets import field

        title = "تحديد القيمة الإجمالية للرصيد الافتتاحي قبل تسجيل الحركة المالية الجديدة"
        for locked in (False, True):
            with self.subTest(locked=locked):
                editor = QLineEdit()
                editor.setText("123.45")
                wrapper = own_widget(self, field(title, editor, locked=locked))
                titles = [label for label in wrapper.findChildren(QLabel)
                          if label.text() == title]
                self.assertEqual(len(titles), 1)
                label = titles[0]
                self.assertTrue(label.wordWrap())
                self.assertGreater(label.heightForWidth(180), label.fontMetrics().height())
                self.assertTrue(wrapper.isAncestorOf(editor))
                self.assertEqual(editor.text(), "123.45")
                permission_labels = [label for label in wrapper.findChildren(QLabel)
                                     if label.text() == "بصلاحية"]
                self.assertEqual(len(permission_labels), int(locked))
