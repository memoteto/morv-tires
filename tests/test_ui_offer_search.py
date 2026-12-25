"""Supplier offers page: live suggestions narrow the list by the chosen value and keep the state filter."""
import unittest

from tests import test_supplier_offer_search as fixtures
from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt, wait_until


@require_qt()
class OfferSuggestionPageTest(unittest.TestCase):
    def setUp(self):
        from morv.ui import theme
        from morv.ui.session import Session

        self.o = fixtures.OfferSearchTest("test_a_name_part_finds_every_supplier_with_the_start_first")
        self.addCleanup(self.o.doCleanups)
        self.o.setUp()
        self.app = get_app()
        theme.apply(self.app)
        assert_no_widget_leaks(self)
        self.session = Session(self.o.con, self.o.by)

    def page(self, **options):
        from morv.ui.rfq_page import RfqPage

        page = own_widget(self, RfqPage(self.session, **options))
        page.resize(1200, 700)
        page.show()
        self.app.processEvents()
        self.assertTrue(wait_until(lambda: bool(page.model.rows)))
        return page

    def ids(self, page):
        return sorted(row[0] for row in page.model.rows)

    def completer(self, page):
        return page.search.completer()

    def type(self, page, text):
        page.search.clear()
        page.search.setFocus()
        for character in text:      # one edit per character, as typing; keyClicks aborts the Qt test on non-Latin text
            page.search.insert(character)

    def pick(self, page, kind, key):
        """Choose a suggestion the way the popup does, by its kind and key."""
        from PySide6.QtCore import Qt

        completer = self.completer(page)
        model = completer.model()
        rows = [model.index(i, 0) for i in range(model.rowCount())]
        index = next(i for i in rows if (kind, key) == i.data(Qt.ItemDataRole.UserRole + 1)[0])
        completer.activated[type(index)].emit(index)
        return index

    def test_each_character_offers_suggestions_and_the_table_follows_the_choice(self):
        page = self.page()
        self.type(page, "محمد")
        model = self.completer(page).model()
        self.assertTrue(wait_until(lambda: model.rowCount() >= 2))
        suppliers = self.o.suggest("محمد")
        mine = next(s for s in suppliers if s.label == "محمد محمود علي")
        self.pick(page, "supplier", mine.key)
        self.assertTrue(wait_until(lambda: self.ids(page) == sorted([self.o.a, self.o.d])))      # both offers of that supplier
        self.assertEqual(page.search.text(), "محمد محمود علي")

    def test_a_chosen_value_keeps_the_users_state_filter(self):
        page = self.page()
        self.assertEqual(page.filter_key, "offered")
        self.type(page, "215")
        size = next(s for s in self.o.suggest("215") if s.kind == "size")
        self.assertTrue(wait_until(lambda: self.completer(page).model().rowCount() > 0))
        self.pick(page, "size", size.key)
        self.assertTrue(wait_until(lambda: self.ids(page) == sorted([self.o.b, self.o.d])))
        self.assertEqual(page.filter_key, "offered")

    def test_choosing_an_offer_number_shows_that_offer_preview(self):
        page = self.page()
        self.type(page, str(self.o.c))
        self.assertTrue(wait_until(lambda: self.completer(page).model().rowCount() > 0))
        self.pick(page, "offer", self.o.c)
        self.assertTrue(wait_until(lambda: self.ids(page) == [self.o.c] and page.current_id == self.o.c))

    def test_typing_again_replaces_a_chosen_value(self):
        page = self.page()
        self.type(page, "215")
        size = next(s for s in self.o.suggest("215") if s.kind == "size")
        self.assertTrue(wait_until(lambda: self.completer(page).model().rowCount() > 0))
        self.pick(page, "size", size.key)
        self.assertTrue(wait_until(lambda: self.ids(page) == sorted([self.o.b, self.o.d])))
        page.search.clear()
        self.assertTrue(wait_until(lambda: len(self.ids(page)) > 2))

    def test_requests_mode_has_no_suggestions(self):
        from morv.ui.rfq_page import RfqPage

        page = own_widget(self, RfqPage(self.session, requests=True))
        self.assertIsNone(page.search.completer())


if __name__ == "__main__":
    unittest.main()
