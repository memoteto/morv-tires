"""Esc closes an open suggestion list first; the dialog and its draft stay until the next Esc."""
from tests import test_ui_phase1
from tests.qt_app import own_widget, require_qt


@require_qt()
class SearchEscapeTest(test_ui_phase1._Base):
    def setUp(self):
        super().setUp()
        self.make_admin()

    def party(self, dialog):
        from morv.ui.party_search import PartySearch
        rows = [(1, "عميل تجريبي", "01000000001")]
        return PartySearch(dialog, label="العميل", lookup=lambda query, limit: rows, pick=lambda row: None,
                           new=lambda query: None, can_new=lambda: False)

    def item(self, dialog):
        from morv.ui.item_search import ItemSearch
        return ItemSearch(dialog, lambda: ("tire",), on_pick=lambda *args: None)

    def shown_with(self, build):
        from morv.ui.modal import Modal
        dialog = Modal("اختبار")
        dialog.session = self.session()
        field = build(dialog)
        dialog.body.addWidget(field)
        own_widget(self, dialog)
        dialog.show()
        dialog.activateWindow()
        self.app.processEvents()
        field.setFocus()
        self.app.processEvents()
        return dialog, field

    def press_escape(self, field):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        QTest.keyClick(field, Qt.Key.Key_Escape)
        self.app.processEvents()

    def test_esc_closes_the_open_list_and_keeps_the_dialog(self):
        for build in (self.party, self.item):
            with self.subTest(build.__name__):
                dialog, field = self.shown_with(build)
                field.setText("تجريبي")
                field.search()
                self.assertTrue(field.popup.isVisible())
                self.press_escape(field)
                self.assertFalse(field.popup.isVisible(), "the first Esc closes the list")
                self.assertTrue(dialog.isVisible(), "the draft behind the list is not thrown away")
                self.press_escape(field)
                self.assertFalse(dialog.isVisible(), "with no list open Esc still closes the dialog")

    def test_esc_with_no_list_open_closes_the_dialog(self):
        for build in (self.party, self.item):
            with self.subTest(build.__name__):
                dialog, field = self.shown_with(build)
                self.assertFalse(field.popup.isVisible())
                self.press_escape(field)
                self.assertFalse(dialog.isVisible())
