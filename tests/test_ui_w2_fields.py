"""W2 field title regression checks using the existing central field API."""
import unittest

from tests.qt_app import assert_no_widget_leaks, own_widget, require_qt


@require_qt()
class CentralFieldTitleTest(unittest.TestCase):
    def setUp(self):
        assert_no_widget_leaks(self)

    def test_long_title_can_wrap_in_regular_and_permission_fields(self):
        from PySide6.QtWidgets import QLabel, QLineEdit

        from morv.ui import theme
        from morv.ui.widgets import field
        from tests.qt_app import get_app

        app = get_app()
        self.addCleanup(theme.apply, app)
        theme.apply(app)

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
                label.ensurePolished()
                self.assertTrue(label.wordWrap())
                self.assertGreater(label.fontMetrics().horizontalAdvance(title), 180)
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

    def test_individual_column_fit_preserves_account_layout_at_measured_breakpoint(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QWidget

        from morv.ui.adaptive_layout import AdaptiveFields
        from tests.qt_app import get_app
        from tools.ui_audit import _settle

        app = get_app()
        # Actual #453 Linux measurements before/after the wrapper hint decreased by 26 px.
        widths = (135, 153, 184, 129)

        def build(individual):
            fields = [QWidget() for _ in widths]
            for widget, width in zip(fields, widths, strict=True):
                widget.setMinimumSize(width, 40)
            grid = own_widget(self, AdaptiveFields(fields, minimum_width=95, max_columns=4,
                              column_weights=(2, 2, 4, 2), fit_individual_columns=individual))
            grid.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
            grid.resize(726, 300)
            grid.show()
            _settle(app)
            return grid, fields

        def check_geometry(grid, fields):
            visible = [w for w in fields if w.isVisibleTo(grid)]
            for index, widget in enumerate(visible):
                self.assertGreaterEqual(widget.width(), widget.minimumWidth())
                self.assertTrue(grid.rect().contains(widget.geometry()))
                for other in visible[index + 1:]:
                    self.assertFalse(widget.geometry().intersects(other.geometry()))

        old, old_fields = build(False)
        self.assertEqual(old.columns, 3)
        old_fields[2].setMinimumWidth(158)
        _settle(app)
        self.assertEqual(old.columns, 4)
        old.close()

        grid, fields = build(True)
        self.assertEqual(grid.columns, 4)
        check_geometry(grid, fields)
        before = tuple(w.geometry().top() for w in fields)
        fields[2].setMinimumWidth(158)
        _settle(app)
        self.assertEqual(grid.columns, 4)
        self.assertEqual(tuple(w.geometry().top() for w in fields), before)
        check_geometry(grid, fields)
        fields[2].setMinimumWidth(184)
        _settle(app)
        self.assertEqual(grid.columns, 4)
        check_geometry(grid, fields)

        grid.resize(420, 300)
        _settle(app)
        self.assertEqual(grid.columns, 2)
        check_geometry(grid, fields)
        grid.resize(726, 300)
        _settle(app)
        self.assertEqual(grid.columns, 4)
        fields[1].hide()
        _settle(app)
        self.assertEqual(grid.columns, 3)
        check_geometry(grid, fields)
        fields[1].show()
        _settle(app)
        self.assertEqual(grid.columns, 4)
        check_geometry(grid, fields)
        grid.close()

    def test_central_field_metrics_follow_tokens_without_local_styles(self):
        from unittest.mock import patch

        from PySide6.QtWidgets import QComboBox, QLineEdit, QSpinBox

        from morv.ui import theme
        from morv.ui.tokens import LAYOUT
        from morv.ui.widgets import field, form

        metrics = {"form_input_min_height": 46, "form_label_gap": 9,
                   "form_permission_gap": 7, "form_row_gap": 13}
        with patch.dict(LAYOUT, metrics):
            editor = QLineEdit()
            wrapper = own_widget(self, field("المبلغ", editor, locked=True))
            self.assertEqual(wrapper.layout().spacing(), metrics["form_label_gap"])
            self.assertEqual(wrapper.layout().itemAt(0).layout().spacing(),
                             metrics["form_permission_gap"])
            self.assertEqual(form().spacing(), metrics["form_row_gap"])
            self.assertEqual(wrapper.styleSheet(), "")
            self.assertEqual(editor.styleSheet(), "")
            for dark in (False, True):
                with self.subTest(dark=dark):
                    qss = theme.qss(dict(theme.colors(dark), fs=theme.DEFAULT_SIZE))
                    for selector in ("QLineEdit", "QComboBox", "QSpinBox", "QComboBox#payMethod",
                                     "QDateEdit#statementDate, QDateEdit#dateEdit"):
                        rule = qss.split(selector + " {", 1)[1].split("}", 1)[0]
                        self.assertIn("min-height:46px;", rule)
                    for widget_type in (QLineEdit, QComboBox, QSpinBox):
                        control = own_widget(self, widget_type())
                        control.setStyleSheet(qss)
                        control.ensurePolished()
                        self.assertGreaterEqual(control.minimumSizeHint().height(), 46)

    def test_new_modal_inherits_central_field_layout(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLabel, QLineEdit

        from morv.ui import theme
        from morv.ui.adaptive_layout import AdaptiveFields
        from morv.ui.modal import Modal
        from morv.ui.tokens import LAYOUT
        from morv.ui.widgets import field, ltr_edit
        from tests.qt_app import get_app

        app = get_app()
        self.addCleanup(theme.apply, app)
        theme.apply(app)
        dlg = own_widget(self, Modal("نموذج اختبار"))
        name = QLineEdit("قيمة اختبار")
        reference = ltr_edit()
        reference.setText("12345")
        amount = QLineEdit("100.00")
        fields = [field("الاسم", name), field("المرجع", reference),
                  field("المبلغ", amount)]
        grid = AdaptiveFields(fields)
        dlg.body.addWidget(grid)
        saved = []
        save = dlg.add_footer("حفظ", lambda: saved.append(name.text()))
        dlg.show()
        QTest.qWait(100)

        self.assertEqual(dlg.layoutDirection(), Qt.LayoutDirection.RightToLeft)
        self.assertEqual(dlg.width(), LAYOUT["modal_medium_width"])
        self.assertEqual(grid.columns, 2)
        self.assertGreater(fields[0].x(), fields[1].x())
        alignment = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute
        self.assertEqual(reference.alignment() & Qt.AlignmentFlag.AlignHorizontal_Mask, alignment)
        for wrapper, editor in zip(fields, (name, reference, amount), strict=True):
            label = wrapper.findChild(QLabel, "fieldLabel")
            self.assertTrue(label.wordWrap())
            self.assertLess(label.geometry().bottom(), editor.geometry().top())
            self.assertEqual(wrapper.layout().spacing(), LAYOUT["form_label_gap"])
            self.assertEqual(wrapper.styleSheet(), "")
            self.assertEqual(editor.styleSheet(), "")
            self.assertGreaterEqual(editor.height(), LAYOUT["form_input_min_height"])

        fields[1].hide()
        QTest.qWait(100)
        self.assertEqual(grid.grid.getItemPosition(grid.grid.indexOf(fields[2]))[:2], (0, 1))
        fields[1].show()
        QTest.qWait(100)
        self.assertEqual(reference.text(), "12345")
        self.assertEqual(amount.text(), "100.00")
        self.assertTrue(dlg.footer.isVisible())
        self.assertLessEqual(dlg.scroll.widget().width(), dlg.scroll.viewport().width())
        save.click()
        self.assertEqual(saved, ["قيمة اختبار"])
