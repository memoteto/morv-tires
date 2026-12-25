"""A list page stays consistent when a reload lands after the user has already acted."""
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


if __name__ == "__main__":
    unittest.main()
