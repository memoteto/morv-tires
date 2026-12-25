"""Shared date field: ISO text in and out, calendar picker, optional blank, invalid input kept for the engine."""
import unittest
from datetime import date, timedelta

from tests.qt_app import get_app, require_qt


@require_qt()
class DateEditTest(unittest.TestCase):
    def setUp(self):
        self.app = get_app()

    def make(self, **kw):
        from morv.ui.widgets import DateEdit, dispose
        w = DateEdit(**kw)
        self.addCleanup(dispose, w, self.app)
        return w

    def test_defaults_to_today_as_iso_text_with_a_calendar(self):
        w = self.make()
        self.assertEqual(w.text(), date.today().isoformat())
        self.assertTrue(w.calendarPopup())

    def test_shown_text_starts_with_the_year_in_both_directions(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QDateEdit
        self.addCleanup(self.app.setLayoutDirection, self.app.layoutDirection())
        for direction in (Qt.LayoutDirection.RightToLeft, Qt.LayoutDirection.LeftToRight):
            with self.subTest(direction=direction):
                self.app.setLayoutDirection(direction)
                w = self.make()
                w.setText("2026-11-05")
                self.assertEqual(QDateEdit.text(w), "2026-11-05")      # what the box shows
                self.assertEqual(w.text(), "2026-11-05")               # the ISO value

    def test_date_digits_are_independent_of_default_locale(self):
        from PySide6.QtCore import QLocale, Qt
        from PySide6.QtWidgets import QDateEdit

        self.addCleanup(QLocale.setDefault, QLocale())
        self.addCleanup(self.app.setLayoutDirection,
                        self.app.layoutDirection())

        for locale in ("ar_SA", "en_US"):
            QLocale.setDefault(QLocale(locale))
            for direction in (Qt.LayoutDirection.RightToLeft,
                              Qt.LayoutDirection.LeftToRight):
                with self.subTest(locale=locale, direction=direction):
                    self.app.setLayoutDirection(direction)
                    w = self.make()
                    w.setText("2026-11-05")
                    self.assertEqual(QDateEdit.text(w), "2026-11-05")
                    self.assertEqual(w.text(), "2026-11-05")

    def test_set_and_read_back_iso(self):
        w = self.make()
        seen = []
        w.textChanged.connect(seen.append)
        w.setText("2026-11-05")
        self.assertEqual(w.text(), "2026-11-05")
        self.assertEqual(seen[-1], "2026-11-05")

    def test_posting_fields_offer_no_future_date(self):
        w = self.make()
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        w.setText(tomorrow)
        self.assertEqual(w.text(), tomorrow)              # kept as typed, so the engine refuses it
        self.assertEqual(w.maximumDate().toString("yyyy-MM-dd"), date.today().isoformat())

    def test_future_allowed_where_asked(self):
        w = self.make(allow_future=True)
        later = (date.today() + timedelta(days=40)).isoformat()
        w.setText(later)
        self.assertEqual(w.date().toString("yyyy-MM-dd"), later)

    def test_invalid_text_is_kept_until_a_valid_date_replaces_it(self):
        w = self.make()
        w.setText("2026-13-45")
        self.assertEqual(w.text(), "2026-13-45")
        w.setText("2026-11-01")
        self.assertEqual(w.text(), "2026-11-01")

    def test_optional_field_starts_blank_and_clears(self):
        w = self.make(optional=True)
        self.assertEqual(w.text(), "")
        w.setText("2026-10-31")
        self.assertEqual(w.text(), "2026-10-31")
        w.clear()
        self.assertEqual(w.text(), "")

    def test_delete_or_backspace_over_the_whole_text_empties_an_optional_field(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        for key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            with self.subTest(key=key):
                w = self.make(optional=True)
                w.show()
                w.setText("2026-11-10")
                w.setFocus()
                w.lineEdit().selectAll()
                QTest.keyClick(w, key)
                self.assertEqual(w.text(), "")

    def test_delete_inside_one_section_still_edits_that_section_of_an_optional_field(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        w = self.make(optional=True)
        w.show()
        w.setText("2026-11-10")
        w.setFocus()
        w.setSelectedSection(w.Section.DaySection)
        QTest.keyClick(w, Qt.Key.Key_Delete)
        self.assertNotEqual(w.text(), "", "a section edit is not a request to empty the field")

    def test_delete_over_the_whole_text_of_a_required_field_keeps_a_date(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        w = self.make()
        w.show()
        w.setText("2026-11-10")
        w.setFocus()
        w.lineEdit().selectAll()
        QTest.keyClick(w, Qt.Key.Key_Delete)
        self.assertEqual(w.text(), "2026-11-10")

    def test_blank_optional_field_opens_its_calendar_on_this_month(self):
        w = self.make(optional=True)
        cal = w.calendarWidget()
        popup = cal.window()                  # the field opens the calendar inside its popup window
        popup.show()
        self.app.processEvents()
        self.addCleanup(popup.hide)
        today = date.today()
        self.assertEqual((cal.yearShown(), cal.monthShown()), (today.year, today.month))
        self.assertEqual(w.text(), "")                       # opening the calendar picks no date

    def test_calendar_speaks_arabic_with_latin_digits_and_a_friday_saturday_weekend(self):
        from PySide6.QtCore import Qt
        w = self.make()
        loc = w.calendarWidget().locale()
        self.assertEqual(loc.monthName(5), "مايو")
        self.assertEqual(loc.dayName(5), "الجمعة")
        self.assertEqual(loc.toString(2026), "2026")
        cal = w.calendarWidget()
        self.assertEqual(cal.firstDayOfWeek(), Qt.DayOfWeek.Saturday)
        red = cal.weekdayTextFormat(Qt.DayOfWeek.Friday).foreground().color()
        self.assertEqual(cal.weekdayTextFormat(Qt.DayOfWeek.Saturday).foreground().color(), red)
        self.assertNotEqual(cal.weekdayTextFormat(Qt.DayOfWeek.Sunday).foreground().color(), red)
        self.assertEqual((cal.width(), cal.height()), (316, 272))

    def test_all_seven_days_fit_inside_the_calendar(self):
        from PySide6.QtWidgets import QTableView
        from morv.ui import theme
        self.app.setStyleSheet(theme.qss(dict(theme.colors(False), fs=14)))
        self.addCleanup(self.app.setStyleSheet, "")
        w = self.make()
        popup = w.calendarWidget().window()
        popup.show()
        self.app.processEvents()
        self.addCleanup(popup.hide)
        view = w.calendarWidget().findChild(QTableView)
        used = sum(view.horizontalHeader().sectionSize(c) for c in range(7))
        self.assertLessEqual(used, view.viewport().width(), "day columns are cut off")
        self.assertFalse(view.horizontalScrollBar().isVisible())

    def test_arrows_on_an_empty_field_start_from_today(self):
        w = self.make(optional=True, allow_future=True)
        w.stepBy(1)
        self.assertEqual(w.text(), date.today().isoformat())

    def test_no_text_date_fields_left_in_the_ui(self):
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent / "morv" / "ui"
        left = [p.name for p in root.glob("*.py") if 'ltr_edit("YYYY-MM-DD")' in p.read_text(encoding="utf-8")]
        self.assertEqual(left, [])
