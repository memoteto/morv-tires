"""Contains-search over supplier offers: list matching, suggested values, kinds, paging and staleness."""
import unittest

from morv.core.rfq import QuoteLine, QuoteTerms, RfqError
from morv.core.text import norm_ar
from morv.infra import rfq, search_sql, supplier_offers
from tests import test_rfq as fixtures

PAGE_SIZE = 300


class SearchSqlTest(unittest.TestCase):
    def test_words_fold_digits_hamza_and_case(self):
        self.assertEqual(search_sql.words("  أحمد   ٢١٥ Varta "), ("احمد", "215", "varta"))
        self.assertEqual(search_sql.words(""), ())
        self.assertEqual(search_sql.words("x" * 250), ("x" * 200,))      # cut at the longest reference, not dropped

    def test_typed_wildcards_are_literal(self):
        self.assertEqual(search_sql.contains("5%_!"), "%5!%!_!!%")
        self.assertEqual(search_sql.prefix("a_b"), "a!_b%")


class OfferSearchTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.RfqTest('test_request_revisions_snapshots_stale_editor_and_replay')
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.con, self.by = self.f.con, self.f.admin
        for supplier, name in zip(self.f.suppliers, ("محمد محمود علي", "أحمد محمد حسن", "سعيد إبراهيم", "Other"), strict=True):
            self.con.execute("UPDATE suppliers SET name=?, name_norm=? WHERE id=?",
                             (name, norm_ar(name), supplier))
        for item, name, code, kind, field, value in (
                (0, "ميشلان بريمسي", "TR-0", "tire", "size", "205/55R16"),
                (1, "بريدجستون", "TR-1", "tire", "size", "215/60R17"),
                (2, "بطارية فارتا", "BT-70", "battery", "ah", "70")):
            self.con.execute("UPDATE items SET name=?, name_norm=?, code=?, kind=? WHERE id=?",
                             (name, norm_ar(name), code, kind, self.f.items[item]))
            self.con.execute("INSERT INTO item_attrs(item_id, field_key, value) VALUES(?,?,?)",
                             (self.f.items[item], field, value))
        self.a = self.offer(0, 0, "IN-100")
        self.b = self.offer(1, 1, "IN-200")
        self.c = self.offer(2, 2, "X-70")
        self.d = self.offer(0, 1, "IN-300")      # a second offer of the same size and item as `b`

    def offer(self, supplier, item, reference, **kw):
        return rfq.save_quote(self.con, self.by, request_key=self.f.key(), rfq_revision_id=None,
                              supplier_id=self.f.suppliers[supplier], reference=reference, issued=self.f.issued,
                              expires=kw.get("expires", self.f.expires), terms=QuoteTerms(price_mode="none"),
                              lines=(QuoteLine(None, "lot", 5, 9000, offered_item_id=self.f.items[item]),)).offer_id

    def suggest(self, query, **kw):
        return supplier_offers.suggest_values(self.con, self.by, query, **kw)

    def pairs(self, query, **kw):
        return [(s.kind, s.label) for s in self.suggest(query, **kw)]

    def test_a_name_part_finds_every_supplier_with_the_start_first(self):
        found = [s for s in self.suggest("محمد") if s.kind == "supplier"]
        self.assertEqual([s.label for s in found], ["محمد محمود علي", "أحمد محمد حسن"])
        self.assertEqual([s.label for s in self.suggest("حسن") if s.kind == "supplier"], ["أحمد محمد حسن"])
        self.assertEqual([s.label for s in self.suggest("محمد علي") if s.kind == "supplier"], ["محمد محمود علي"])

    def test_one_digit_lists_every_value_that_holds_it_and_narrows_with_each_digit(self):
        sizes = [s.label for s in self.suggest("2") if s.kind == "size"]
        self.assertEqual(sizes, ["205/55R16", "215/60R17"])                     # both start with 2
        self.assertEqual([s.label for s in self.suggest("21") if s.kind == "size"], ["215/60R17"])
        self.assertEqual([s.label for s in self.suggest("٢١٥") if s.kind == "size"], ["215/60R17"])
        self.assertEqual([s.label for s in self.suggest("55") if s.kind == "size"], ["205/55R16"])
        self.assertEqual([s.label for s in self.suggest("205 55") if s.kind == "size"], ["205/55R16"])

    def test_code_offer_number_reference_and_amperage_stay_distinct(self):
        kinds = {(s.kind, s.label) for s in self.suggest("70")}
        self.assertEqual(kinds, {("ah", "70"), ("code", "BT-70"), ("reference", "X-70")})
        self.assertIn(("offer", str(self.c)), self.pairs(str(self.c)))
        self.assertIn(("reference", "IN-100"), self.pairs("in-100"))

    def test_repeated_values_appear_once_with_their_offer_count(self):
        sizes = [s for s in self.suggest("215") if s.kind == "size"]
        self.assertEqual([(s.label, s.offers) for s in sizes], [("215/60R17", 2)])
        items = [s for s in self.suggest("بريدجستون") if s.kind in ("item", "code")]
        self.assertEqual([(s.kind, s.key, s.offers) for s in items], [("item", self.f.items[1], 2)])
        by_code = [s for s in self.suggest("tr-1") if s.kind in ("item", "code")]
        self.assertEqual([(s.kind, s.key, s.label) for s in by_code], [("code", self.f.items[1], "TR-1")])

    def test_values_follow_the_state_filter(self):
        withdrawn = rfq.withdraw_quote(self.con, self.by, quote_id=self.con.execute(
            "SELECT max(id) FROM supplier_quote_revisions WHERE quote_id=?", (self.c,)).fetchone()[0],
            request_key=self.f.key(), reason="supplier withdrew")
        self.assertEqual(withdrawn.offer_id, self.c)
        self.assertFalse([s for s in self.suggest("فارتا") if s.kind == "item"])
        # A withdrawn revision carries no lines, so only the supplier, number and reference remain searchable.
        self.assertEqual(self.pairs("x-70", state="withdrawn"), [("reference", "X-70")])
        self.assertEqual(self.pairs("x-70"), [])
        self.assertEqual(self.pairs("x-70", state="all"), [("reference", "X-70")])

    def test_pages_continue_without_a_final_limit(self):
        for i in range(120):
            self.offer(3, 0, f"BULK-{i:03d}")
        seen, offset = [], 0
        while page := self.suggest("bulk", limit=50, offset=offset):
            seen += [s.label for s in page]
            offset += 50
        self.assertEqual(len(seen), 120)
        self.assertEqual(seen, sorted(seen))
        self.assertEqual(len(set(seen)), 120)

    def test_prefix_matches_come_before_matches_in_the_middle(self):
        labels = [s.label for s in self.suggest("in-") if s.kind == "reference"]
        self.assertEqual(labels, ["IN-100", "IN-200", "IN-300"])
        self.offer(3, 0, "ZZ-IN-1")
        refs = [s.label for s in self.suggest("in") if s.kind == "reference"]
        self.assertEqual(refs, ["IN-100", "IN-200", "IN-300", "ZZ-IN-1"])      # the middle match comes last

    def test_wildcards_blank_input_and_permission(self):
        self.assertEqual(self.suggest("%"), [])
        self.assertEqual(self.suggest("_"), [])
        self.assertEqual(self.suggest("   "), [])
        with self.assertRaises(RfqError):
            supplier_offers.suggest_values(self.con, self.f.cashier, "محمد")
        with self.assertRaises(RfqError):
            supplier_offers.suggest_values(self.con, self.by, "x", state="bad")

    def test_the_list_uses_the_same_words_and_narrows_by_the_chosen_value(self):
        def ids(**kw):
            return sorted(r[0] for r in supplier_offers.list_offers(self.con, self.by, state="all", words=True, **kw))
        self.assertEqual(ids(query="محمد علي"), [self.a, self.d])
        self.assertEqual(ids(query="215"), [self.b, self.d])
        self.assertEqual(ids(query="٢١٥"), [self.b, self.d])
        self.assertEqual(ids(query="x-70"), [self.c])
        self.assertEqual(ids(query="IN 300"), [self.d])
        self.assertEqual(ids(supplier_id=self.f.suppliers[1]), [self.b])
        self.assertEqual(ids(item_id=self.f.items[1]), [self.b, self.d])
        self.assertEqual(ids(size="215/60R17"), [self.b, self.d])
        self.assertEqual(ids(ah="70"), [self.c])
        self.assertEqual(ids(reference="in-100"), [self.a])
        self.assertEqual(ids(offer_id=self.b), [self.b])
        self.assertEqual(ids(query="محمود", item_id=self.f.items[1]), [self.d])
        self.assertEqual(ids(query="%"), [])

    def test_offers_of_one_item_are_every_offer_in_the_state_not_one_page(self):
        item = self.f.items[1]
        pinned = supplier_offers.offers_for_item(self.con, self.by, item)
        self.assertEqual([offer for offer, _ in pinned], [self.b, self.d])
        self.assertEqual(dict(pinned), supplier_offers.current_revisions(self.con, self.by, [self.b, self.d]))
        for i in range(PAGE_SIZE + 20):      # more offers than one list page or one query limit
            self.offer(3, 1, f"MANY-{i:03d}")
        found = supplier_offers.offers_for_item(self.con, self.by, item)
        self.assertEqual(len(found), PAGE_SIZE + 22)
        self.assertEqual([offer for offer, _ in found], sorted(offer for offer, _ in found))
        self.assertEqual(supplier_offers.offers_for_item(self.con, self.by, self.f.items[2]), [(self.c, dict(
            supplier_offers.current_revisions(self.con, self.by, [self.c]))[self.c])])

    def test_offers_of_one_item_ignore_other_items_of_the_same_size_and_follow_the_state(self):
        twin = self.con.execute("INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super)"
                                " VALUES('tire','TR-1B','بريدجستون ثانٍ',?,100,100,100)",
                                (norm_ar("بريدجستون ثانٍ"),)).lastrowid
        self.con.execute("INSERT INTO item_attrs(item_id, field_key, value) VALUES(?,?,?)", (twin, "size", "215/60R17"))
        self.f.items = (*self.f.items, twin)
        other = self.offer(1, len(self.f.items) - 1, "TWIN-1")
        self.assertEqual([o for o, _ in supplier_offers.offers_for_item(self.con, self.by, twin)], [other])
        self.assertEqual([o for o, _ in supplier_offers.offers_for_item(self.con, self.by, self.f.items[1])],
                         [self.b, self.d])
        self.assertEqual(supplier_offers.offers_for_item(self.con, self.by, twin, state="withdrawn"), [])
        with self.assertRaises(RfqError):
            supplier_offers.offers_for_item(self.con, self.by, twin, state="bad")
        with self.assertRaises(RfqError):
            supplier_offers.offers_for_item(self.con, self.f.cashier, twin)

    def test_arabic_digits_in_a_stored_reference_are_found_and_selected_exactly(self):
        e = self.offer(3, 0, "ألف-٢١٥")
        self.assertIn(("reference", "ألف-٢١٥"), self.pairs("215"))
        self.assertIn(("reference", "ألف-٢١٥"), self.pairs("الف 215"))
        listed = supplier_offers.list_offers(self.con, self.by, state="all", words=True, query="215")
        self.assertIn(e, [r[0] for r in listed])
        chosen = supplier_offers.list_offers(self.con, self.by, state="all", words=True, reference="ألف-٢١٥")
        self.assertEqual([r[0] for r in chosen], [e])
        self.assertEqual([r[0] for r in supplier_offers.list_offers(
            self.con, self.by, state="all", words=True, reference="الف-215")], [e])

    def test_values_come_from_the_saved_offer_not_the_current_catalogue(self):
        self.con.execute("UPDATE item_attrs SET value='195/65R15' WHERE item_id=? AND field_key='size'",
                         (self.f.items[0],))
        self.con.execute("UPDATE items SET name='اسم جديد', name_norm='اسم جديد', code='NEW-1' WHERE id=?",
                         (self.f.items[0],))
        self.assertEqual([s.label for s in self.suggest("195") if s.kind == "size"], [])
        self.assertEqual([s.label for s in self.suggest("205/55") if s.kind == "size"], ["205/55R16"])
        self.assertEqual([s.label for s in self.suggest("اسم جديد") if s.kind == "item"], [])
        self.assertEqual([(s.label, s.detail) for s in self.suggest("ميشلان") if s.kind == "item"],
                         [("ميشلان بريمسي", "TR-0")])
        ids = lambda **kw: sorted(r[0] for r in supplier_offers.list_offers(  # noqa: E731
            self.con, self.by, state="all", words=True, **kw))
        self.assertEqual(ids(query="195"), [])
        self.assertEqual(ids(size="195/65R15"), [])
        self.assertEqual(ids(size="205/55R16"), [self.a])
        self.assertEqual(ids(item_id=self.f.items[0]), [self.a])      # identity still follows the item

    def test_the_longest_reference_is_found_and_never_widens_the_list(self):
        for length in (129, 200):
            reference = "r" * (length - 1) + "z"
            offer = self.offer(3, 0, reference)
            self.assertEqual([(s.kind, s.label) for s in self.suggest(reference) if s.kind == "reference"],
                             [("reference", reference)])
            listed = supplier_offers.list_offers(self.con, self.by, state="all", words=True, query=reference)
            self.assertEqual([r[0] for r in listed], [offer])

    def test_the_default_list_keeps_its_original_phrase_matching(self):
        def ids(query):
            return sorted(r[0] for r in supplier_offers.list_offers(self.con, self.by, state="all", query=query))
        self.assertEqual(ids("محمد علي"), [])                 # a phrase, not words: unchanged for the reuse dialog
        self.assertEqual(ids("TR-1"), [self.b, self.d])       # item code
        self.assertEqual(ids("IN-100"), [self.a])
        self.assertEqual(ids(str(self.c)), [self.c, self.d])   # the number is matched whole; "3" also sits in IN-300
        self.assertEqual(ids("215"), [])                      # sizes are not part of the original match

    def test_historical_codes_keep_their_own_labels_and_exact_selection(self):
        item = self.f.items[0]
        self.con.execute("UPDATE items SET name=?, name_norm=?, code=? WHERE id=?",
                         ("ميشلان الف", norm_ar("ميشلان الف"), "TR-99", item))
        new = self.offer(3, 0, "NEW-2026")
        codes = [s for s in self.suggest("TR") if s.kind == "code" and s.key == item]
        self.assertEqual([(s.label, s.detail, s.offers) for s in codes],
                         [("TR-0", "ميشلان بريمسي", 1), ("TR-99", "ميشلان الف", 1)])
        names = [s for s in self.suggest("ميشلان") if s.kind == "item" and s.key == item]
        self.assertEqual(len(names), 1)
        self.assertIn((names[0].label, names[0].detail),
                      [("ميشلان بريمسي", "TR-0"), ("ميشلان الف", "TR-99")])
        self.assertEqual(names[0].offers, 2)
        # A reused code on another item must not satisfy selection of the old item.
        self.con.execute("UPDATE items SET code='TR-0' WHERE id=?", (self.f.items[1],))
        mixed = rfq.save_quote(
            self.con, self.by, request_key=self.f.key(), rfq_revision_id=None,
            supplier_id=self.f.suppliers[3], reference="MIXED", issued=self.f.issued,
            expires=self.f.expires, terms=QuoteTerms(price_mode="none"),
            lines=(QuoteLine(None, "a", 5, 9000, offered_item_id=item),
                   QuoteLine(None, "b", 5, 9000, offered_item_id=self.f.items[1]))).offer_id
        def ids(**kw):
            return sorted(r[0] for r in supplier_offers.list_offers(
                self.con, self.by, state="all", words=True, **kw))
        self.assertEqual(ids(item_id=codes[0].key, code=codes[0].label), [self.a])
        self.assertEqual(ids(item_id=codes[1].key, code=codes[1].label), [new, mixed])
        self.assertEqual(ids(item_id=item), [self.a, new, mixed])
        self.assertEqual(ids(code="tr-0"), [self.a, mixed])


if __name__ == "__main__":
    unittest.main()
