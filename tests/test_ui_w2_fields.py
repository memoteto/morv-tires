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


@require_qt()
class CustomerCentralLayoutTest(unittest.TestCase):
    def setUp(self):
        import os
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui import theme
        from morv.ui.session import Session
        from tests.qt_app import get_app

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"MORV_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.con = open_main_db(Path(tmp.name) / "w2-customer.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "Test Admin", "Admin12345", "manager")
        self.session = Session(self.con, self.admin)
        self.app = get_app()
        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app)
        assert_no_widget_leaks(self)

    def test_customer_form_pairs_fields_and_keeps_values_on_expand_and_save(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLabel

        from morv.infra import customers
        from morv.ui.adaptive_layout import AdaptiveFields
        from morv.ui.customers_page import CustomerDialog

        dlg = own_widget(self, CustomerDialog(self.session, None))
        dlg.show()
        QTest.qWait(100)
        grids = dlg.findChildren(AdaptiveFields)
        self.assertEqual(len(grids), 2)
        basic, advanced = grids
        self.assertEqual(basic.columns, 2)
        self.assertTrue(dlg.more_box.isHidden())
        for editor, text in ((dlg.name, "اسم العميل *"), (dlg.mobile, "رقم الموبايل *"),
                             (dlg.level, "فئة السعر"), (dlg.ctype, "نوع العميل")):
            wrapper = editor.parentWidget()
            label = wrapper.findChild(QLabel, "fieldLabel")
            self.assertEqual(label.text(), text)
            self.assertTrue(label.wordWrap())
            self.assertLess(label.geometry().bottom(), editor.geometry().top())
            self.assertTrue(basic.isAncestorOf(editor))
        self.assertGreater(dlg.name.parentWidget().x(), dlg.mobile.parentWidget().x())
        self.assertEqual(dlg.mobile.alignment() & Qt.AlignmentFlag.AlignHorizontal_Mask,
                         Qt.AlignmentFlag.AlignLeft)
        dlg.name.setText("عميل اختبار جديد")
        dlg.mobile.setText("01000000020")
        dlg.address.setText("عنوان الاختبار")
        dlg.notes.setPlainText("ملاحظة")
        dlg.more.setChecked(True)
        QTest.qWait(100)
        self.assertTrue(dlg.more_box.isVisible())
        self.assertEqual(advanced.columns, 2)
        dlg.limit.setText("500")
        dlg.days.setValue(30)
        dlg.more.setChecked(False)
        QTest.qWait(100)
        dlg.more.setChecked(True)
        QTest.qWait(100)
        self.assertEqual(dlg.limit.text(), "500")
        self.assertEqual(dlg.days.value(), 30)
        self.assertTrue(dlg.footer.isVisible())
        self.assertLessEqual(dlg.scroll.widget().width(), dlg.scroll.viewport().width())
        dlg.save()
        self.assertIsNotNone(dlg.saved)
        saved = customers.get(self.con, dlg.saved.id)
        self.assertEqual((saved.name, saved.mobile, saved.address, saved.notes,
                          saved.credit_limit, saved.credit_days),
                         ("عميل اختبار جديد", "01000000020", "عنوان الاختبار", "ملاحظة", 50000, 30))
