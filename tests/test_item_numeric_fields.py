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
