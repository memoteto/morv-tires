"""Custom numeric item fields accept plain decimals only."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from morv.infra import items, users
from morv.infra.db.bootstrap import open_main_db


class NumericFieldTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "n.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.key = items.add_custom_field(self.con, self.admin, "service", "الوزن", "num")

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def _create(self, value, code):
        item = items.Item(None, "service", code, "خدمة", price_retail=100, attrs={self.key: value})
        return items.create(self.con, self.admin, item)

    def test_non_finite_and_exponent_values_are_refused(self):
        for i, bad in enumerate(("nan", "inf", "-inf", "1e999", "1e5", "1_000", "0x10", "--5", "1" * 30)):
            with self.subTest(value=bad), self.assertRaisesRegex(items.ItemError, "رقمًا"):
                self._create(bad, f"BAD{i}")

    def test_plain_decimals_including_arabic_digits_are_kept(self):
        for i, good in enumerate(("12", "12.5", "-3", "١٢٫٥".replace("٫", "."), "1,250.5",
                                  ".5", "5.", "+5", "0.1234567", "007")):
            with self.subTest(value=good):
                self._create(good, f"OK{i}")

    def test_a_comma_that_does_not_group_thousands_is_refused_instead_of_read_ten_times_larger(self):
        for i, bad in enumerate(("62,5", "1,2,3", "1,25", "12,", ",5", "0,500", "1,2500", "1,250,5")):
            with self.subTest(value=bad), self.assertRaisesRegex(items.ItemError, "رقمًا"):
                self._create(bad, f"COMMA{i}")
        for i, good in enumerate(("1,250", "12,345,678", "999", "1,250.75", "-1,250")):
            with self.subTest(value=good):
                self._create(good, f"GROUP{i}")
        self.assertEqual(items.get(self.con, self._create("1,250.5", "GROUPED").id).attrs[self.key], "1250.5")

    def test_a_measure_that_ships_with_the_program_cannot_be_negative(self):
        def accessory(value, code):
            return items.create(self.con, self.admin, items.Item(None, "accessory", code, "إكسسوار", brand="G",
                                                                 price_retail=100, attrs={"war": value}))
        for i, bad in enumerate(("-1", "-65", "-0.5")):
            with self.subTest(value=bad), self.assertRaisesRegex(items.ItemError, "سالبًا"):
                accessory(bad, f"NEG{i}")
        self.assertEqual(accessory("12", "WAR12").attrs["war"], "12")
        self.assertEqual(self._create("-3", "CUSTOM-NEG").attrs[self.key], "-3")     # a custom number keeps its sign
