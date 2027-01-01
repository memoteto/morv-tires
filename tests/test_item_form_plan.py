"""Item card layout plan: required first, every key once, folds only hold optional extras."""
import tempfile
import unittest
from pathlib import Path

from morv.ui import item_form
from morv.infra import items
from morv.infra.db import connection, migrator


class ItemFormPlanTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.con = connection.open_db(Path(tmp.name) / "t.db", create=True)
        self.addCleanup(self.con.close)
        migrator.migrate(self.con)

    def plan(self, kind):
        fields = items.visible_fields(self.con, kind)
        return fields, item_form.plan(fields, kind)

    def test_every_visible_field_is_placed_exactly_once(self):
        for kind in items.KINDS:
            fields, plan = self.plan(kind)
            placed = [*plan.specs, *plan.identity, *plan.prices, *plan.everyday, *plan.popular, *plan.folded,
                      *plan.group]
            self.assertEqual(sorted(placed), sorted(f.key for f in fields), kind)

    def test_required_fields_never_sit_in_the_folded_region(self):
        for kind in items.KINDS:
            fields, plan = self.plan(kind)
            required = {f.key for f in fields if f.required}
            self.assertFalse(required & set(plan.folded), kind)
            self.assertFalse(required & set(plan.everyday), kind)

    def test_tyre_leads_with_size_category_and_brand(self):
        _fields, plan = self.plan("tire")
        self.assertEqual(plan.specs[:2], ("size", "cat"))
        self.assertEqual(plan.group, ("brand", "brand_country", "origin"))
        self.assertNotIn("brand", plan.specs)
        self.assertEqual(plan.popular, ("xl", "rf", "tl", "season"))
        self.assertNotIn("rf", plan.folded)
        self.assertEqual(plan.identity, ("name", "code", "barcode"))
        self.assertEqual(plan.folded[-1], "notes")

    def test_accessory_has_no_kind_specific_fields_or_empty_regions(self):
        _fields, plan = self.plan("accessory")
        self.assertEqual((plan.specs, plan.group), ((), ("brand", "brand_country", "origin")))
        self.assertTrue({"size", "ah", "volt"}.isdisjoint({*plan.specs, *plan.popular, *plan.folded}))
        self.assertEqual(plan.popular, ("war", "cond", "loc"))

    def test_the_brand_stays_with_the_lead_fields_when_its_countries_are_hidden(self):
        self.con.execute("UPDATE item_fields SET show=0 WHERE key IN ('brand_country','origin')")
        _fields, plan = self.plan("tire")
        self.assertEqual(plan.group, ())
        self.assertIn("brand", plan.specs)

    def test_a_field_made_required_moves_up_and_leaves_the_fold(self):
        self.con.execute("UPDATE item_fields SET required=1 WHERE kind='tire' AND key='tread'")
        _fields, plan = self.plan("tire")
        self.assertIn("tread", plan.specs)
        self.assertNotIn("tread", plan.folded)

    def test_a_required_popular_field_is_a_spec_not_a_popular_extra(self):
        self.con.execute("UPDATE item_fields SET required=1 WHERE kind='tire' AND key='rf'")
        _fields, plan = self.plan("tire")
        self.assertIn("rf", plan.specs)
        self.assertNotIn("rf", plan.popular)

    def test_examples_follow_the_kind(self):
        self.assertEqual(item_form.example("battery", "brand", "Michelin"), "Varta")
        self.assertEqual(item_form.example("tire", "brand", "Michelin"), "Michelin")


if __name__ == "__main__":
    unittest.main()
