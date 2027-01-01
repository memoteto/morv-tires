"""Live suggestions on the central completer: paging, stale answers, choice by key and the empty state."""
import unittest

from tests.qt_app import get_app, own_widget, require_qt, wait_until


@require_qt()
class LiveSuggestionsTest(unittest.TestCase):
    def setUp(self):
        from PySide6.QtWidgets import QLineEdit

        from morv.ui.widgets import suggest_completer

        self.app = get_app()
        self.asked, self.picked, self.late = [], [], []
        self.total = 120
        self.edit = own_widget(self, QLineEdit())
        self.edit.resize(300, 30)
        self.edit.show()
        self.completer = suggest_completer(self.edit, self.source, lambda *a: self.picked.append(a), delay=1)

    def source(self, text, offset, limit, deliver):
        self.asked.append((text, offset, limit))
        count = 0 if text == "none" else self.total
        rows = [("مورد", n, f"{text}-{n:03d}", f"تفصيل {n}") for n in range(offset, min(offset + limit, count))]
        if text.startswith("slow"):
            self.late.append((deliver, rows))
        else:
            deliver(rows)

    def type(self, text):
        from PySide6.QtTest import QTest

        self.edit.clear()
        self.edit.setFocus()
        QTest.keyClicks(self.edit, text)

    def rows(self):
        model = self.completer.model()
        return [model.item(i).text() for i in range(model.rowCount())]

    def test_suggestions_appear_after_the_first_character_and_follow_each_one(self):
        self.type("2")
        self.assertTrue(wait_until(lambda: len(self.rows()) == 50))
        self.assertEqual(self.rows()[0], "2-000")
        self.type("21")
        self.assertTrue(wait_until(lambda: self.rows()[:1] == ["21-000"]))
        self.assertEqual(self.asked[-1], ("21", 0, 50))
        self.assertTrue(self.completer.popup().isVisible())

    def test_more_rows_load_in_pages_until_the_source_runs_out_without_a_cap(self):
        self.type("x")
        self.assertTrue(wait_until(lambda: len(self.rows()) == 50))
        for expected in (100, 120):
            self.completer.load_more()
            self.assertEqual(len(self.rows()), expected)
        self.completer.load_more()
        self.assertEqual(len(self.rows()), 120)
        self.assertEqual([call[1] for call in self.asked], [0, 50, 100])      # no request once it is exhausted
        self.assertEqual(len(set(self.rows())), 120)

    def test_scrolling_to_the_end_of_the_list_loads_the_next_page(self):
        self.type("x")
        self.assertTrue(wait_until(lambda: len(self.rows()) == 50))
        bar = self.completer.popup().verticalScrollBar()
        self.assertTrue(wait_until(lambda: bar.maximum() > 0))
        bar.setValue(bar.maximum())
        self.assertTrue(wait_until(lambda: len(self.rows()) == 100))
        self.assertGreater(bar.value(), 0)      # the list stays where the user was

    def test_an_answer_for_older_text_is_dropped(self):
        self.type("slow")
        self.assertTrue(wait_until(lambda: len(self.late) == 1))
        self.type("fast")
        self.assertTrue(wait_until(lambda: self.rows()[:1] == ["fast-000"]))
        deliver, rows = self.late[0]
        deliver(rows)      # the old answer arrives after the text changed
        self.assertEqual(self.rows()[:1], ["fast-000"])
        self.assertEqual(len(self.rows()), 50)

    def test_a_late_page_of_older_text_is_not_appended(self):
        self.type("fast")
        self.assertTrue(wait_until(lambda: len(self.rows()) == 50))
        self.type("slowpage")
        self.assertTrue(wait_until(lambda: len(self.late) == 1))
        self.type("fast2")
        self.assertTrue(wait_until(lambda: self.rows()[:1] == ["fast2-000"]))
        self.late[0][0](self.late[0][1])
        self.assertEqual(self.rows()[:1], ["fast2-000"])
        self.assertEqual(len(self.rows()), 50)

    def test_choosing_a_row_reports_its_key_label_and_kind(self):
        from PySide6.QtCore import QModelIndex

        self.type("a")
        self.assertTrue(wait_until(lambda: len(self.rows()) == 50))
        self.completer.activated[QModelIndex].emit(self.completer.popup().model().index(3, 0))
        self.assertEqual(self.picked, [(3, "a-003", "مورد")])

    def test_no_results_shows_a_row_that_cannot_be_chosen(self):
        from PySide6.QtCore import QModelIndex

        self.type("none")
        self.assertTrue(wait_until(lambda: self.rows() == ["لا توجد نتائج"]))
        self.completer.activated[QModelIndex].emit(self.completer.popup().model().index(0, 0))
        self.assertEqual(self.picked, [])
        self.completer.load_more()      # nothing more is asked of an empty source
        self.assertEqual(self.asked[-1][1], 0)

    def test_clearing_the_text_closes_the_list_and_asks_nothing(self):
        self.type("a")
        self.assertTrue(wait_until(lambda: len(self.rows()) == 50))
        asked = len(self.asked)
        self.edit.clear()
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        QTest.keyClicks(self.edit, " ")
        QTest.keyClick(self.edit, Qt.Key.Key_Backspace)
        self.assertFalse(self.completer.popup().isVisible())
        self.assertEqual(self.rows(), [])
        self.assertEqual(len(self.asked), asked)


if __name__ == "__main__":
    unittest.main()
