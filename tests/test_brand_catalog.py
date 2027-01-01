"""Brand and country reference: file rules, saved-brand reuse, old data, codes and permissions."""
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from morv.core import brand_catalog as catalog
from morv.core import validate
from morv.core.text import norm_ar
from morv.infra import items, users
from morv.infra.db import migrator
from morv.infra.db.bootstrap import open_main_db


class CatalogRulesTest(unittest.TestCase):
    def test_cells_are_split_on_the_bar(self):
        self.assertEqual(catalog.parse_countries("تايلاند"), ("تايلاند",))
        self.assertEqual(catalog.parse_countries("إسبانيا | ألمانيا"), ("إسبانيا", "ألمانيا"))
        self.assertEqual(catalog.parse_countries(""), ())

    def test_the_catalogue_is_complete_and_brands_with_the_same_arabic_name_stay_apart(self):
        self.assertEqual(len(catalog._ROWS), 176)
        self.assertEqual((len(catalog._ENTRIES["tire"]), len(catalog._ENTRIES["battery"])), (128, 48))
        self.assertEqual(catalog.find("tire", "Kenda").arabic, catalog.find("tire", "Canada").arabic)
        self.assertNotEqual(catalog.find("tire", "Kenda"), catalog.find("tire", "Canada"))
        self.assertIsNone(catalog.find("tire", "كندا"))                 # the Arabic name alone cannot tell them apart
        self.assertEqual(catalog.find("tire", "ميشلان").brand, "Michelin")

    def test_only_a_proven_brand_country_is_stated_and_origins_are_suggestions_only(self):
        proven = [e for t in catalog._ENTRIES.values() for e in t.values() if e.brand_country]
        self.assertEqual(len(proven), 72)          # 27 proven in the catalogue file plus 45 from the owner's list
        for kind, brand, country in (("tire", "Michelin", "فرنسا"), ("battery", "Varta", "ألمانيا"),
                                     ("battery", "Bosch", "ألمانيا"), ("tire", "Toyo", "اليابان"),
                                     ("tire", "Kenda", "تايوان"), ("tire", "Canada", "")):
            self.assertEqual(catalog.find(kind, brand).brand_country, country, brand)
        self.assertEqual(catalog.find("tire", "CEAT").brand_country, "")           # a bracketed note is not stated
        self.assertEqual(catalog.find("tire", "Kenda").made_in, ())
        self.assertFalse(hasattr(catalog.BrandEntry, "auto_made_in"))

    def test_origin_suggestions_rank_documented_then_local_then_declared_then_region(self):
        self.assertEqual(catalog.find("tire", "Michelin").made_in,
                         ("إسبانيا", "ألمانيا", "المجر", "إيطاليا", "بولندا", "تايلاند"))
        self.assertEqual(catalog.find("battery", "ADECO").made_in, ("مصر",))          # a suggested local factory
        varta = catalog.find("battery", "Varta")
        self.assertEqual((varta.made_in, varta.region), (("إسبانيا", "ألمانيا"), "الاتحاد الأوروبي"))   # info only
        declared = catalog.find("tire", "Triangle")
        self.assertEqual(declared.made_in[:len(declared.documented)], declared.documented)
        self.assertTrue(set(declared.declared) <= set(declared.made_in))
        self.assertEqual(catalog.find("battery", "Apollo").made_in, ("تركيا",))      # its own row, not the tyre's
        self.assertEqual(catalog.find("tire", "Apollo").made_in, ())

    def test_no_country_in_the_list_is_a_region_or_carries_separators(self):
        self.assertNotIn("الاتحاد الأوروبي", catalog.countries())
        for country in catalog.countries():
            self.assertFalse(set("()|،") & set(country), country)

    def test_names_are_shown_in_arabic_and_brands_sharing_one_are_told_apart(self):
        shown = catalog.names("tire")
        self.assertIn("ميشلان", shown)
        self.assertIn("كندا (Kenda)", shown)
        self.assertIn("كندا (Canada)", shown)
        self.assertNotIn("كندا", shown)
        self.assertEqual(catalog.find("tire", "كندا (Kenda)").brand, "Kenda")
        self.assertEqual(catalog.find("tire", "Canada").display, "كندا (Canada)")
        self.assertEqual([n for n in shown if "(" in n].__len__(), 2)

    def test_search_finds_a_brand_by_its_listed_or_arabic_name_and_by_part(self):
        key = catalog.search_key
        self.assertIn("michelin", key("ميشلان"))
        self.assertIn("ميشلان", key("Michelin"))
        self.assertEqual(key("mich"), "mich")                                  # typed part matches by containment
        for typed, listed in (("Varta", "Varta"), ("Bosch", "Bosch"), ("Michelin", "Michelin"), ("mich", "Michelin"),
                              ("فارتا", "Varta"), ("ميشل", "Michelin"), ("كندا", "Kenda"), ("كندا", "Canada")):
            # The typed text is only normalised; the listed value carries both names to be found by it.
            self.assertIn(norm_ar(typed), catalog.search_key(listed), (typed, listed))

    def test_accessory_and_service_get_no_country_data_but_accessory_may_use_listed_brands(self):
        self.assertIsNone(catalog.find("accessory", "Michelin"))
        self.assertIsNone(catalog.find("service", "Michelin"))
        self.assertIn("ميشلان", catalog.names("accessory"))
        self.assertIn("فارتا", catalog.names("accessory"))
        self.assertNotIn("Varta", catalog.names("accessory"))          # the Latin name is for searching only
        self.assertEqual(len(catalog.names("accessory")), len(set(map(norm_ar, catalog.names("accessory")))))


class StoredBrandsTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "b.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cash1", "كاشير", "Cashier1234", "cashier")

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def tire(self, code, brand, **attrs):
        attrs = {"size": "205/55R16", "li": "91", "si": "V", "cat": "ملاكي", "cons": "Radial", **attrs}
        return items.create(self.con, self.admin, items.Item(None, "tire", code, f"إطار {code}", brand=brand,
                                                              price_retail=100_00, attrs=attrs))

    def test_a_new_brand_is_saved_and_offered_once_afterwards(self):
        self.assertNotIn("ماركة جديدة", items.brand_choices(self.con, "tire"))
        self.tire("T1", "ماركة جديدة")
        self.tire("T2", "ماركة جديدة")
        choices = items.brand_choices(self.con, "tire")
        self.assertEqual(choices.count("ماركة جديدة"), 1)
        self.assertEqual(choices[0], "ماركة جديدة")                              # saved brands come first
        self.assertNotIn("ماركة جديدة", items.brand_choices(self.con, "battery"))

    def test_a_saved_spelling_hides_its_listed_duplicate_whichever_name_was_used(self):
        for saved in ("ميشلان", "michelin", "Michelin"):
            with self.subTest(saved=saved):
                self.tire(f"T-{saved}", saved)
                choices = items.brand_choices(self.con, "tire")
                self.assertIn(saved, choices)
                self.assertEqual(len([c for c in choices if catalog.listed_name(c) == "ميشلان"]), 1)
                self.con.execute("DELETE FROM item_attrs")
                self.con.execute("DELETE FROM items")

    def test_spelling_variants_of_a_saved_brand_are_not_offered_twice(self):
        self.tire("T1", "ماركة")
        self.tire("T2", "ماركه")
        self.assertEqual(len([b for b in items.brand_choices(self.con, "tire") if b in ("ماركة", "ماركه")]), 1)

    def test_saved_brand_history_gives_its_country_when_they_agree_and_origins_by_use(self):
        self.tire("T1", "ماركة", origin="مصر", brand_country="الأردن")
        self.tire("T2", "ماركة", origin="مصر", brand_country="الأردن")
        self.tire("T3", "ماركة", origin="تركيا", brand_country="الأردن")
        self.assertEqual(items.brand_history(self.con, "tire", "ماركة"), ("الأردن", ["مصر", "تركيا"]))
        self.tire("T4", "ماركة", brand_country="لبنان")
        self.assertEqual(items.brand_history(self.con, "tire", "ماركة")[0], "")           # they disagree
        self.assertEqual(items.brand_history(self.con, "battery", "ماركة"), ("", []))
        self.assertEqual(items.brand_history(self.con, "tire", "غير محفوظة"), ("", []))

    def test_countries_come_from_the_list_plus_typed_ones_once(self):
        self.tire("T1", "ماركة", origin="بلد جديد", brand_country="بلد جديد")
        choices = items.country_choices(self.con)
        self.assertEqual(choices.count("بلد جديد"), 1)
        self.assertIn("تايلاند", choices)
        self.assertEqual(len(choices), len(set(choices)))

    def test_changing_the_brand_keeps_other_values_and_the_chosen_countries(self):
        item = self.tire("T1", "ميشلان", origin="إيطاليا", brand_country="فرنسا")
        current = items.get(self.con, item.id)
        current.brand = "بيريللي"
        items.update(self.con, self.admin, current)
        saved = items.get(self.con, item.id)
        self.assertEqual((saved.brand, saved.attrs["origin"], saved.attrs["brand_country"]),
                         ("بيريللي", "إيطاليا", "فرنسا"))
        self.assertEqual((saved.code, saved.price_retail), ("T1", 100_00))

    def test_several_manufacturing_countries_are_saved_as_the_one_the_user_chose(self):
        listed = catalog.find("tire", "Michelin")
        self.assertGreater(len(listed.made_in), 1)
        item = self.tire("T1", "Michelin", origin=listed.made_in[2])
        self.assertEqual(items.get(self.con, item.id).attrs["origin"], listed.made_in[2])

    def test_old_items_without_the_new_value_open_and_save_unchanged(self):
        item = self.tire("OLD", "ميشلان", origin="كوريا")
        current = items.get(self.con, item.id)
        self.assertNotIn("brand_country", current.attrs)
        items.update(self.con, self.admin, current)
        self.assertEqual(items.get(self.con, item.id).attrs, {"size": "205/55R16", "li": "91", "si": "V", "cat": "ملاكي", "cons": "Radial",
                                                              "origin": "كوريا"})

    def test_a_hidden_brand_country_keeps_its_value_and_a_cashier_cannot_hide_it(self):
        item = self.tire("T1", "ميشلان", brand_country="فرنسا")
        with self.assertRaises(items.ItemError):
            items.set_field(self.con, self.cashier, "common", "brand_country", show=False)
        items.set_field(self.con, self.admin, "common", "brand_country", show=False)
        current = items.get(self.con, item.id)
        current.name = "اسم جديد"
        items.update(self.con, self.admin, current)
        items.set_field(self.con, self.admin, "common", "brand_country", show=True)
        self.assertEqual(items.get(self.con, item.id).attrs["brand_country"], "فرنسا")

    def test_services_have_no_brand_or_country_fields(self):
        keys = {f.key for f in items.visible_fields(self.con, "service")}
        self.assertTrue({"brand", "origin", "brand_country"}.isdisjoint(keys))

    def test_a_tire_still_needs_a_brand(self):
        with self.assertRaises(items.ItemError):
            self.tire("T1", "")

    def test_codes_stay_unique_for_arabic_brands_of_the_same_size(self):
        codes = set()
        for brand in ("ميشلان", "بيريللي", "ميشلان", "ماركة جديدة"):
            attrs = {"size": "205/55R16", "li": "91", "si": "V", "cat": "ملاكي", "cons": "Radial"}
            code = validate.suggest_item_code("tire", brand, attrs, items.next_seq(self.con, "tire"))
            items.create(self.con, self.admin, items.Item(None, "tire", code, f"إطار {brand}", brand=brand,
                                                          price_retail=100_00, attrs=attrs))
            codes.add(code)
        self.assertEqual(len(codes), 4)
        self.assertTrue(all(c.startswith("TR-20555") for c in codes))

    def test_a_latin_brand_still_gives_letters_in_the_code(self):
        self.assertEqual(validate.suggest_item_code("battery", "Varta", {"ah": "70"}, 1), "BT-70-VAR")
        self.assertEqual(validate.suggest_item_code("battery", "فارتا", {"ah": "70"}, 7), "BT-70-007")


class MigrationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.con = sqlite3.connect(Path(tmp.name) / "m.db", isolation_level=None)
        self.addCleanup(self.con.close)
        self.con.execute("PRAGMA foreign_keys=ON")
        migrations = migrator.load_migrations()
        self.number = next(i for i, m in enumerate(migrations) if m.name == "brand_country_field")
        migrator.migrate(self.con, migrations[:self.number])
        self.migrations = migrations

    def test_old_data_survives_and_the_field_is_added_once(self):
        self.con.execute("INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
                         "VALUES ('tire','T-1','إطار','اطار',100,90,80)")
        self.con.execute("INSERT INTO item_attrs (item_id, field_key, value) VALUES (1,'origin','كوريا')")
        before = self.con.execute("SELECT count(*) FROM item_fields").fetchone()[0]
        migrator.migrate(self.con, self.migrations[:self.number + 1])
        self.assertEqual(self.con.execute("SELECT count(*) FROM item_fields").fetchone()[0], before + 1)
        self.assertEqual(self.con.execute("SELECT field_key, value FROM item_attrs").fetchall(), [("origin", "كوريا")])
        self.assertEqual(self.con.execute("SELECT label, show, required, builtin FROM item_fields "
                                          "WHERE key='brand_country'").fetchall(), [("بلد العلامة", 1, 0, 0)])
        self.assertEqual(self.con.execute("SELECT label FROM item_fields WHERE key='origin'").fetchone()[0],
                         "بلد التصنيع")
        self.assertEqual(migrator.migrate(self.con, self.migrations[:self.number + 1]), [])

    def test_a_label_the_owner_already_changed_is_left_alone(self):
        self.con.execute("UPDATE item_fields SET label='المنشأ' WHERE key='origin'")
        migrator.migrate(self.con, self.migrations[:self.number + 1])
        self.assertEqual(self.con.execute("SELECT label FROM item_fields WHERE key='origin'").fetchone()[0], "المنشأ")


if __name__ == "__main__":
    unittest.main()
