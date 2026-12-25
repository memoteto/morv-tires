"""Item code and barcode: invisible text marks are dropped and one scan never matches two items."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from morv.infra import items, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.items import Item


class ItemCodeBarcodeTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "i.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def make(self, code, barcode="", name="صنف وهمي"):
        return items.create(self.con, self.admin,
                            Item(None, "accessory", code, name, barcode=barcode, brand="G", price_retail=10000))

    def test_marks_carried_by_copy_and_paste_are_dropped_from_code_and_barcode(self):
        saved = self.make("\u2066abc-1\u2069", barcode="\u20666221234567890\u2069")
        self.assertEqual((saved.code, saved.barcode), ("ABC-1", "6221234567890"))
        self.assertEqual(self.make("DEF\u200b-2\u200f", name="صنف ثان").code, "DEF-2")
        with self.assertRaisesRegex(items.ItemError, "الكود مستخدم"):
            self.make("\u2066ABC-1\u2069", name="صنف ثالث")           # the same code, so a duplicate, not a twin
        self.assertEqual(items.by_barcode(self.con, "\u20666221234567890\u2069").id, saved.id)
        stored = self.con.execute("SELECT code, barcode FROM items WHERE id=?", (saved.id,)).fetchone()
        self.assertEqual(tuple(stored), ("ABC-1", "6221234567890"))
