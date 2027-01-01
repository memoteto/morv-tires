"""DOT age in whole weeks from the DOT week start, with invalid and future codes left blank."""
import unittest
from datetime import date

from morv.core import dot


class DotAgeTest(unittest.TestCase):
    def test_week_21_of_2024_starts_on_a_sunday_and_ages_by_whole_weeks(self):
        self.assertEqual(dot.age_weeks("2124", date(2024, 5, 26)), 0)
        self.assertEqual(dot.age_weeks("2124", date(2024, 6, 1)), 0)
        self.assertEqual(dot.age_weeks("2124", date(2024, 6, 2)), 1)
        self.assertEqual(dot.age_weeks("2124", date(2026, 11, 30)), 131)

    def test_valid_dot_notation_has_same_age(self):
        for code in ('٢١٢٤', '۲۱۲۴', '21 24', ' 2124 '):
            with self.subTest(code=code):
                self.assertEqual(dot.age_weeks(code, date(2026, 11, 30)), 131)
                self.assertIsNone(dot.age_weeks(code, date(2024, 5, 25)))

    def test_codes_later_than_the_date_or_not_real_weeks_have_no_age(self):
        self.assertIsNone(dot.age_weeks("2124", date(2024, 5, 25)))
        self.assertIsNone(dot.age_weeks("5325", date(2030, 1, 1)))
        self.assertIsNone(dot.age_weeks("0024", date(2030, 1, 1)))
        self.assertIsNone(dot.age_weeks("", date(2030, 1, 1)))
        self.assertIsNone(dot.age_weeks("12A4", date(2030, 1, 1)))

    def test_format_shows_years_and_weeks_or_nothing(self):
        self.assertEqual(dot.format_age(131), "2 سنة و27 أسبوع")
        self.assertEqual(dot.format_age(0), "0 سنة و0 أسبوع")
        self.assertEqual(dot.format_age(None), "")


if __name__ == "__main__":
    unittest.main()
