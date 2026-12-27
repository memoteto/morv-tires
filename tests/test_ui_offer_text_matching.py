"""Pasted supplier offers against cards filled the way real shops fill them, through the real dialog."""
import unittest

from tests import test_supplier_offers as fixtures
from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt
from tests.test_offer_text import EXAMPLE

BRANDS = ["دينامو", "أطلس", "ديستون", "لاسا", "ماكسيس", "فيتور", "ماكسيس", "لاسا", "ميشلان"]
SIZES = ["205/70R15"] * 5 + ["235/65R16"] * 4
ORIGINS = ["الصين", "تايلاند", "تايلاند", "تركيا", "تايلاند", "الصين", "تايلاند", "تركيا", "تايلاند"]


@require_qt()
class PasteDialogRealCardsTest(unittest.TestCase):
    def setUp(self):
        from morv.ui import theme
        from morv.ui.session import Session
        self.f = fixtures.SupplierOffersTest("test_standalone_save_replay_multiple_offers_and_no_fake_request_or_posting")
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.app = get_app()
        theme.apply(self.app)
        assert_no_widget_leaks(self)
        self.session = Session(self.f.con, self.f.by)

    def make(self, origin=lambda b, o: o, size=lambda s: s, brand=lambda b: b, count=1, tag="REAL"):
        from morv.infra.items import Item, create
        made = []
        for i, (b, s, o) in enumerate(zip(BRANDS, SIZES, ORIGINS, strict=True), 1):
            for copy in range(count):
                attrs = {"size": s, "cat": "ملاكي", "cons": "Radial", "li": "95", "si": "H"}
                if origin(b, o):
                    attrs["origin"] = origin(b, o)
                card = create(self.f.con, self.f.by, Item(None, "tire", f"{tag}-{i}-{copy}", f"{b} {s}", brand=brand(b),
                                                          price_retail=100000, attrs=attrs))
                self.f.con.execute("UPDATE item_attrs SET value=? WHERE item_id=? AND field_key='size'",
                                   (size(s), card.id))
                made.append(card.id)
        return made

    def paste(self, text=EXAMPLE):
        from morv.ui.offer_text_dialog import OfferTextDialog
        dlg = own_widget(self, OfferTextDialog(self.session))
        dlg.show()
        dlg.source.setPlainText(text)
        dlg.analyze()
        return dlg, [r for r in dlg.model.rows if r.parsed.status == "item"]

    def snapshot(self):
        return {t: self.f.con.execute(f"SELECT * FROM {t} ORDER BY 1, 2").fetchall() for t in ("items", "item_attrs")}

    def test_cards_without_a_manufacturing_country_are_offered_for_review_and_never_confirmed(self):
        ids = self.make(origin=lambda b, o: "")
        before = self.snapshot()
        dlg, rows = self.paste()
        self.assertEqual([r.item.id for r in rows], ids)                    # the one card of each line is shown
        self.assertFalse(any(r.confirmed for r in rows))
        self.assertTrue(all(r.status() == "راجع: بلد الصنع غير مسجل في بطاقة الصنف" for r in rows))
        self.assertFalse(dlg.apply_button.isEnabled())
        for r in rows:
            dlg.confirm_row(r)
        self.assertTrue(dlg.apply_button.isEnabled())                       # confirmation is explicit, one per line
        self.assertEqual(self.snapshot(), before)                           # the shop's cards were not touched
        self.assertEqual(self.f.con.execute("SELECT count(*) FROM items").fetchone()[0], len(before["items"]))

    def test_cards_written_in_english_or_with_typing_variants_are_confirmed_automatically(self):
        for label, spell in (("english", {"الصين": "China", "تايلاند": "Thailand", "تركيا": "Turkey"}),
                             ("typed", {"الصين": "الصين", "تايلاند": "تايلند", "تركيا": "تركيه"})):
            with self.subTest(label):
                self.f.con.execute("DELETE FROM items WHERE code LIKE 'REAL-%'")
                ids = self.make(origin=lambda b, o, spell=spell: spell[o])
                dlg, rows = self.paste()
                self.assertEqual([r.item.id for r in rows], ids)
                self.assertTrue(all(r.confirmed == (not r.parsed.issues) for r in rows))
                self.assertTrue(all(r.status() in ("جاهز", "راجع البيانات") for r in rows))

    def test_a_card_with_another_country_is_not_chosen_and_the_conflict_is_explained(self):
        ids = self.make(origin=lambda b, o: "فرنسا" if b == "ميشلان" else o)
        dlg, rows = self.paste()
        last = rows[-1]
        self.assertIsNone(last.item)
        self.assertFalse(last.confirmed)
        self.assertEqual(last.status(), "أصناف قريبة تحتاج مراجعة")
        self.assertIn("فرنسا", last.near_text())
        self.assertIn("فرنسا", dlg.model.index(dlg.model.rows.index(last), dlg.model.STATUS).data(0x0003))
        self.assertEqual([r.item.id for r in rows[:-1]], ids[:-1])
        self.assertEqual(last.near[0][0].id, ids[-1])

    def test_two_look_alike_cards_are_never_picked_for_the_user(self):
        self.make(origin=lambda b, o: "", count=2)
        dlg, rows = self.paste()
        self.assertTrue(all(r.item is None and not r.confirmed for r in rows))
        self.assertTrue(all(len(r.near) == 2 for r in rows))
        self.assertEqual(rows[0].status(), "أصناف قريبة تحتاج مراجعة")

    def test_one_exact_card_wins_over_look_alikes_without_a_country(self):
        exact = self.make()
        self.make(origin=lambda b, o: "", tag="ALT")
        dlg, rows = self.paste()
        self.assertEqual([r.item.id for r in rows], exact)
        self.assertTrue(all(r.candidate_count == 1 for r in rows))

    def test_cards_saved_with_a_legacy_size_spelling_are_found(self):
        legacy = {"205/70R15": "205/70 r15", "235/65R16": "٢٣٥/٦٥R١٦"}
        ids = self.make(size=lambda s: legacy[s])
        dlg, rows = self.paste()
        self.assertEqual([r.item.id for r in rows], ids)

    def test_quantity_price_and_size_variants_of_the_offer_still_reach_the_same_cards(self):
        ids = self.make()
        dlg, rows = self.paste("16/235/65\nماكسيس تايلندي ٥٤٥٠ عدد ٤\nلاسا تركي 5700 qty 6")
        self.assertEqual([r.item.id for r in rows], [ids[6], ids[7]])
        self.assertEqual([(r.parsed.price, r.parsed.qty) for r in rows], [(545000, 4), (570000, 6)])
