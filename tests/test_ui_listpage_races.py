"""A list page stays consistent when a reload lands late and honest when its query fails."""
import sqlite3
import unittest
from types import SimpleNamespace
from unittest import mock

from tests.qt_app import get_app, own_widget, require_qt


class _Deferred:
    """Stands in for run_async so a test decides when each fetch lands."""

    def __init__(self):
        self.jobs = []

    def __call__(self, fn, on_done, owner, con):
        self.jobs.append((fn, on_done))

    def land(self):
        fn, on_done = self.jobs.pop(0)
        on_done(fn(None), "")


@require_qt()
class ListPageRaceTest(unittest.TestCase):
    def _page(self):
        from morv.ui.listpage import PAGE, ListPage

        class Numbers(ListPage):
            columns = ["الرقم", "الاسم"]
            add_label = None

            def fetch(self, con, query, filter_key, offset):
                return [(n, f"سجل {n}") for n in range(offset, min(offset + PAGE, 4 * PAGE))]

            def build_preview(self, row_id):
                self.heading(f"سجل {row_id}")

        get_app()
        deferred = _Deferred()
        patcher = mock.patch("morv.ui.listpage.run_async", deferred)
        patcher.start()
        self.addCleanup(patcher.stop)
        page = own_widget(self, Numbers(SimpleNamespace(con=None)))
        deferred.land()
        return deferred, page, PAGE

    def test_load_more_pressed_while_a_reload_is_on_its_way_skips_no_page(self):
        deferred, page, size = self._page()
        page.refresh()
        page.load_more()
        deferred.land()
        page.load_more()
        ids = [row[0] for row in page.model.rows]
        self.assertEqual((len(ids), ids[size], ids[-1]), (2 * size, size, 2 * size - 1))

    def test_a_refresh_landing_after_another_row_was_clicked_keeps_the_newer_row(self):
        deferred, page, _size = self._page()
        page.show_preview_id(86)
        page.refresh()
        page.show_preview_id(299)
        deferred.land()
        self.assertEqual(page.current_id, 299)

    def test_a_refresh_still_redraws_the_record_that_stayed_open(self):
        deferred, page, _size = self._page()
        page.show_preview_id(86)
        with mock.patch.object(type(page), "build_preview", autospec=True) as build:
            page.refresh()
            deferred.land()
        build.assert_called_once_with(page, 86)
        self.assertEqual(page.current_id, 86)

    def test_a_search_result_still_opens_its_record_when_the_list_lands(self):
        deferred, page, _size = self._page()
        page.open_search_record(150, lambda: True)
        deferred.land()
        self.assertEqual(page.current_id, 150)

    def test_a_refresh_landing_after_the_preview_was_closed_keeps_it_closed(self):
        deferred, page, _size = self._page()
        page.show_preview_id(86)
        page.refresh()
        page.hide_preview()
        deferred.land()
        self.assertIsNone(page.current_id)

    def test_a_reload_asked_to_keep_another_record_still_opens_it(self):
        deferred, page, _size = self._page()
        page.show_preview_id(86)
        page.reload(keep_id=150)
        deferred.land()
        self.assertEqual(page.current_id, 150)


@require_qt()
class ListPageFailureTest(unittest.TestCase):
    def _page(self):
        from morv.ui.listpage import ListPage

        class Numbers(ListPage):
            columns = ["الرقم", "الاسم"]
            add_label = None
            failure = None

            def fetch(self, con, query, filter_key, offset):
                if self.failure is not None:
                    return self.failure()
                return [(n, f"سجل {n}") for n in range(5)]

            def build_preview(self, row_id):
                self.heading(f"سجل {row_id}")

        get_app()
        page = own_widget(self, Numbers(SimpleNamespace(con=None)))
        self.assertEqual(page.model.rowCount(), 5)
        return page

    def test_a_programming_error_in_the_query_is_shown_not_swallowed(self):
        page = self._page()

        def broken():
            raise sqlite3.ProgrammingError("Incorrect number of bindings supplied.")

        page.failure = broken
        page.reload()
        self.assertEqual(page.empty_label.text(), "تعذّر تحميل البيانات")
        self.assertFalse(page.empty_label.isHidden())
        self.assertEqual(page.model.rowCount(), 0)

    def test_a_really_closed_database_stays_silent_and_keeps_the_rows(self):
        page = self._page()
        closed = sqlite3.connect(":memory:")
        closed.close()
        page.failure = lambda: closed.execute("SELECT 1").fetchall()
        page.reload()
        self.assertTrue(page.empty_label.isHidden())
        self.assertEqual(page.model.rowCount(), 5)


@require_qt()
class ColumnScrollbarReconciliationTest(unittest.TestCase):
    """Qt's own Stretch-column layout can leave a stale 1-2px scrollbar range even once the header's
    measured length already fits the viewport exactly; _fit_columns must close that gap, and must
    never touch a genuine overflow."""

    def _page(self):
        from morv.ui.listpage import ListPage

        class Wide(ListPage):
            columns = [("Name", lambda r: r[1])] + [(f"C{i}", lambda r, i=i: str(r[2 + i])) for i in range(6)]
            add_label = None
            cache_column_widths = True

            def fetch(self, con, query, filter_key, offset):
                return [(1, "a name here", *range(6))]

            def build_preview(self, row_id):
                self.heading("x")

        get_app()
        page = own_widget(self, Wide(SimpleNamespace(con=None)))
        page.resize(900, 400)
        page.show()
        return page

    def test_a_stale_spurious_range_left_by_qt_is_closed_once_the_header_fits(self):
        page = self._page()
        header = page.view.horizontalHeader()
        bar = page.view.horizontalScrollBar()
        self.assertLessEqual(header.length(), page.view.viewport().width())
        bar.setRange(0, 1)        # simulate the native rounding quirk this fix guards against
        page._fit_columns()
        self.assertEqual(bar.maximum(), 0)

    def test_a_genuine_overflow_is_left_alone(self):
        page = self._page()
        header = page.view.horizontalHeader()
        bar = page.view.horizontalScrollBar()
        header.setMinimumSectionSize(400)   # force the fixed columns past any viewport this test gives them
        page.resize(300, 300)
        page._fit_columns()
        self.assertGreater(header.length(), page.view.viewport().width())
        self.assertGreater(bar.maximum(), 0)


if __name__ == "__main__":
    unittest.main()
