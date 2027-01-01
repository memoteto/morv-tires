"""Item and party suggestion lists survive a held click after focus left the box, and never stick."""
from tests import test_ui_phase1
from tests.qt_app import own_widget, require_qt


@require_qt()
class PopupPressTest(test_ui_phase1._Base):
    def setUp(self):
        super().setUp()
        self.make_admin()
        from morv.core.text import norm_ar
        for index, name in enumerate(("إطار ألف", "إطار باء", "إطار جيم")):
            self.con.execute("INSERT INTO items (kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
                             "VALUES ('tire',?,?,?,10000,10000,10000)", (f"T{index}", name, norm_ar(name)))
        self.picked = []

    def build_item(self, dialog):
        from morv.ui.item_search import ItemSearch
        search = ItemSearch(dialog, lambda: ("tire",), on_pick=lambda *args: self.picked.append(args[2]),
                            allow_new=False)
        return search, lambda: search.popup._layout.itemAt(1).widget(), "إطار باء"

    def build_party(self, dialog):
        from morv.ui.party_search import PartySearch
        rows = [(1, "عميل ألف", "01000000001"), (2, "عميل باء", "01000000002")]
        search = PartySearch(dialog, label="العميل", lookup=lambda query, limit: rows,
                             pick=lambda row: self.picked.append(row[1]), new=lambda query: None,
                             can_new=lambda: False)
        return search, lambda: search.popup.buttons[1], "عميل باء"

    def shown(self, build):
        from PySide6.QtWidgets import QLineEdit
        from morv.ui.modal import Modal
        dialog = Modal("اختبار")
        dialog.session = self.session()
        search, row, expected = build(dialog)
        other = QLineEdit()
        dialog.body.addWidget(search)
        dialog.body.addWidget(other)
        own_widget(self, dialog)
        dialog.show()
        dialog.activateWindow()
        self.app.processEvents()
        search.setFocus()
        search.setText("ع" if build == self.build_party else "إطار")
        search.search()
        self.app.processEvents()
        self.assertTrue(search.popup.isVisible())
        return search, other, row(), expected

    def wait(self, ms):
        from PySide6.QtTest import QTest
        QTest.qWait(ms)
        self.app.processEvents()

    def each(self):
        return (("item", self.build_item), ("party", self.build_party))

    def test_a_short_click_still_selects(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        for name, build in self.each():
            with self.subTest(name):
                self.picked.clear()
                search, _other, row, expected = self.shown(build)
                QTest.mouseClick(row, Qt.MouseButton.LeftButton)
                self.assertEqual(self.picked, [expected])
                self.assertFalse(search.popup.isVisible())

    def test_a_long_press_after_focus_loss_selects_on_release_inside_the_row(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        for name, build in self.each():
            with self.subTest(name):
                self.picked.clear()
                search, other, row, expected = self.shown(build)
                QTest.mousePress(row, Qt.MouseButton.LeftButton)
                other.setFocus()        # Windows moves focus to the clicked list window here
                self.wait(400)          # longer than the delay that closes the list after focus is lost
                self.assertTrue(search.popup.isVisible(), "the list vanished under the pressed button")
                QTest.mouseRelease(row, Qt.MouseButton.LeftButton)
                self.assertEqual(self.picked, [expected])
                self.assertFalse(search.popup.isVisible())

    def test_release_outside_the_list_closes_it_without_choosing_and_nothing_sticks(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        for name, build in self.each():
            with self.subTest(name):
                self.picked.clear()
                search, other, row, _expected = self.shown(build)
                QTest.mousePress(row, Qt.MouseButton.LeftButton)
                other.setFocus()
                self.wait(300)
                QTest.mouseRelease(row, Qt.MouseButton.LeftButton, pos=QPoint(-50, -50))
                self.wait(400)
                self.assertFalse(search.popup.isVisible())
                self.assertEqual(self.picked, [])
                self.assertFalse(search.popup.pressing, "a press state is left behind")
                search.setFocus()       # a later list closes on focus loss as usual
                search.search()
                self.assertTrue(search.popup.isVisible())
                other.setFocus()
                self.wait(400)
                self.assertFalse(search.popup.isVisible())
