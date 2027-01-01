"""A suggestion list that hides matches beyond its cap says so instead of looking complete."""
from tests import test_ui_phase1
from tests.qt_app import own_widget, require_qt

HINT = "توجد نتائج أخرى؛ اكتب المزيد لتضييق البحث"


@require_qt()
class MoreResultsHintTest(test_ui_phase1._Base):
    def setUp(self):
        super().setUp()
        self.make_admin()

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
        return field

    def party(self, total):
        from morv.ui.party_search import PartySearch
        everyone = [(n, f"عميل {n}", f"0100000{n:04d}") for n in range(total)]
        return lambda dialog: PartySearch(
            dialog, label="العميل", lookup=lambda query, limit: everyone[:limit], pick=lambda row: None,
            new=lambda query: None, can_new=lambda: False)

    def item(self, total):
        for n in range(total):
            self.con.execute("INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super)"
                             " VALUES('tire',?,?,?,100000,100000,100000)", (f"T-{n}", f"اطار {n} 195/65R15", f"اطار {n} 195/65r15"))
        from morv.ui.item_search import ItemSearch
        return lambda dialog: ItemSearch(dialog, lambda: ("tire",), on_pick=lambda *args: None)

    def hints(self, field):
        from PySide6.QtWidgets import QLabel
        return [label for label in field.popup.findChildren(QLabel) if label.text() == HINT]

    def search(self, field, text):
        field.setText(text)
        field.search()
        self.assertTrue(field.popup.isVisible())

    def test_ten_customers_show_eight_and_a_hint(self):
        field = self.shown_with(self.party(10))
        self.search(field, "عميل")
        self.assertEqual(len(field.popup.buttons), 8)
        self.assertEqual(len(self.hints(field)), 1)

    def test_nine_customers_still_show_the_hint(self):
        field = self.shown_with(self.party(9))
        self.search(field, "عميل")
        self.assertEqual(len(field.popup.buttons), 8)
        self.assertEqual(len(self.hints(field)), 1)

    def test_eight_customers_are_all_shown_with_no_hint(self):
        field = self.shown_with(self.party(8))
        self.search(field, "عميل")
        self.assertEqual(len(field.popup.buttons), 8)
        self.assertEqual(self.hints(field), [])

    def test_twelve_items_show_eight_and_a_hint(self):
        build = self.item(12)
        field = self.shown_with(build)
        self.search(field, "195/65R15")
        self.assertEqual(field.popup._result_count, 8)
        self.assertEqual(len(self.hints(field)), 1)

    def test_eight_items_are_all_shown_with_no_hint(self):
        build = self.item(8)
        field = self.shown_with(build)
        self.search(field, "195/65R15")
        self.assertEqual(field.popup._result_count, 8)
        self.assertEqual(self.hints(field), [])

    def test_the_hint_is_not_a_choice_for_the_arrow_keys(self):
        field = self.shown_with(self.party(12))
        self.search(field, "عميل")
        for _ in range(9):
            field.popup.move_selection(1)
        self.assertEqual(field.popup.selected, 0)


if __name__ == "__main__":
    import unittest
    unittest.main()
