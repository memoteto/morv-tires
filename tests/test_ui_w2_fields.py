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

    def test_hidden_fields_do_not_leave_grid_holes(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QSignalSpy, QTest
        from PySide6.QtWidgets import QLineEdit

        from morv.ui.adaptive_layout import AdaptiveFields
        from morv.ui.widgets import field

        editors = [QLineEdit(str(i)) for i in range(3)]
        fields = [field(title, editor) for title, editor in
                  zip(("النوع", "المرجع", "المبلغ"), editors, strict=True)]
        grid = own_widget(self, AdaptiveFields(fields))
        grid.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        grid.resize(640, 360)
        grid.show()
        QTest.qWait(100)

        def position(widget):
            return grid.grid.getItemPosition(grid.grid.indexOf(widget))[:2]

        self.assertEqual(grid.columns, 2)
        self.assertEqual(position(fields[0]), (0, 0))
        self.assertEqual(position(fields[1]), (0, 1))
        self.assertEqual(position(fields[2]), (1, 0))
        self.assertGreater(fields[0].x(), fields[1].x())

        fields[1].hide()
        QTest.qWait(100)
        self.assertTrue(fields[1].isHidden())
        self.assertEqual(position(fields[2]), (0, 1))

        fields[2].hide()
        QTest.qWait(100)
        self.assertEqual(grid.columns, 1)
        self.assertEqual(position(fields[0]), (0, 0))

        fields[1].show()
        fields[2].show()
        QTest.qWait(100)
        self.assertEqual(grid.columns, 2)
        self.assertEqual(position(fields[1]), (0, 1))
        self.assertEqual(position(fields[2]), (1, 0))

        grid.resize(260, 420)
        QTest.qWait(100)
        self.assertEqual(grid.columns, 1)
        self.assertEqual([position(widget) for widget in fields], [(0, 0), (1, 0), (2, 0)])
        self.assertEqual([editor.text() for editor in editors], ["0", "1", "2"])
        self.assertTrue(all(widget.isAncestorOf(editor) for widget, editor in zip(fields, editors, strict=True)))
        self.assertTrue(all(grid.rect().contains(widget.geometry()) for widget in fields))
        idle = QSignalSpy(grid._timer.timeout)
        QTest.qWait(100)
        self.assertEqual(idle.count(), 0, "adaptive fields must not reflow continuously at idle")
