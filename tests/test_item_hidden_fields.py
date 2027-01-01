"""Hiding an item field in settings never deletes the value already stored for it."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from morv.infra import items, users
from morv.infra.db.bootstrap import open_main_db


class HiddenFieldTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "h.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.key = items.add_custom_field(self.con, self.admin, "service", "الوزن", "text")

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_hidden_custom_field_keeps_its_value_through_an_update(self):
        item = items.create(self.con, self.admin, items.Item(
            None, "service", "HID-1", "خدمة", price_retail=1000, attrs={self.key: "خفيف"}))
        items.set_field(self.con, self.admin, "service", self.key, show=False)
        current = items.get(self.con, item.id)
        current.name = "خدمة معدلة"
        items.update(self.con, self.admin, current)
        items.set_field(self.con, self.admin, "service", self.key, show=True)
        self.assertEqual(items.get(self.con, item.id).attrs.get(self.key), "خفيف")

    def test_a_visible_field_cleared_by_the_user_is_still_removed(self):
        item = items.create(self.con, self.admin, items.Item(
            None, "service", "HID-2", "خدمة", price_retail=1000, attrs={self.key: "ثقيل"}))
        current = items.get(self.con, item.id)
        current.attrs = {self.key: ""}
        items.update(self.con, self.admin, current)
        self.assertNotIn(self.key, items.get(self.con, item.id).attrs)


if __name__ == "__main__":
    unittest.main()
