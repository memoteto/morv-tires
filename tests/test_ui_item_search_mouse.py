"""A suggestion row is chosen by a click even when focus leaves the box between press and release."""
from tests import test_ui_phase1
from tests.qt_app import own_widget, require_qt


@require_qt()
class ItemSearchMouseTest(test_ui_phase1._Base):
    def setUp(self):
        super().setUp()
        self.make_admin()
        from morv.core.text import norm_ar
        for index, name in enumerate(("إطار ألف", "إطار باء", "إطار جيم")):
            self.con.execute("INSERT INTO items (kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
                             "VALUES ('tire',?,?,?,10000,10000,10000)", (f"T{index}", name, norm_ar(name)))

    def shown(self):
        from PySide6.QtWidgets import QLineEdit
        from morv.ui.item_search import ItemSearch
        from morv.ui.modal import Modal
        dialog = Modal("اختبار")
        dialog.session = self.session()
        self.picked = []
        search = ItemSearch(dialog, lambda: ("tire",), on_pick=lambda *args: self.picked.append(args),
                            allow_new=False)
        other = QLineEdit()
        dialog.body.addWidget(search)
        dialog.body.addWidget(other)
        own_widget(self, dialog)
        dialog.show()
        dialog.activateWindow()
        self.app.processEvents()
        search.setFocus()
        search.setText("إطار")
        search.search()
        self.app.processEvents()
        self.assertTrue(search.popup.isVisible())
        return search, other, search.popup._layout.itemAt(1).widget()

    def wait(self, ms):
        from PySide6.QtTest import QTest
        QTest.qWait(ms)
        self.app.processEvents()

    def test_a_plain_click_picks_the_row(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        search, _other, row = self.shown()
        QTest.mouseClick(row, Qt.MouseButton.LeftButton)
        self.assertEqual([args[2] for args in self.picked], ["إطار باء"])
        self.assertFalse(search.popup.isVisible())

    def test_the_list_stays_while_the_button_is_held_after_focus_left_the_box(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        search, other, row = self.shown()
        QTest.mousePress(row, Qt.MouseButton.LeftButton)
        other.setFocus()            # Windows moves focus to the clicked list window at this point
        self.wait(400)              # longer than the delay that closes the list after focus is lost
        self.assertTrue(search.popup.isVisible(), "the list vanished under the pressed button")
        QTest.mouseRelease(row, Qt.MouseButton.LeftButton)
        self.assertEqual([args[2] for args in self.picked], ["إطار باء"])
        self.assertFalse(search.popup.isVisible())

    def test_the_list_still_closes_after_focus_left_and_nothing_is_pressed(self):
        search, other, _row = self.shown()
        other.setFocus()
        self.wait(400)
        self.assertFalse(search.popup.isVisible())
        self.assertEqual(self.picked, [])

    def test_releasing_away_from_the_row_closes_the_list_without_choosing(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        search, other, row = self.shown()
        QTest.mousePress(row, Qt.MouseButton.LeftButton)
        other.setFocus()
        self.wait(300)
        QTest.mouseRelease(row, Qt.MouseButton.LeftButton, pos=QPoint(-50, -50))
        self.wait(400)
        self.assertFalse(search.popup.isVisible())
        self.assertEqual(self.picked, [])
