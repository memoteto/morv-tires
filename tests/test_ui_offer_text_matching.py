"""Pasted supplier offers against cards filled the way real shops fill them, through the real dialog."""
import dataclasses
import unittest
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from tests import test_supplier_offers as fixtures
from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt
from tests.test_offer_text import EXAMPLE

BRANDS = ["دينامو", "أطلس", "ديستون", "لاسا", "ماكسيس", "فيتور", "ماكسيس", "لاسا", "ميشلان"]
SIZES = ["205/70R15"] * 5 + ["235/65R16"] * 4
ORIGINS = ["الصين", "تايلاند", "تايلاند", "تركيا", "تايلاند", "الصين", "تايلاند", "تركيا", "تايلاند"]



from morv.core.offer_text import parse_offer_text
from morv.infra import items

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

    def make(self, origin=lambda b, o: o, size=lambda s: s, brand=lambda b: b, count=1, tag="REAL", name=lambda b, s: f"{b} {s}"):
        from morv.infra.items import Item, create
        made = []
        for i, (b, s, o) in enumerate(zip(BRANDS, SIZES, ORIGINS, strict=True), 1):
            for copy in range(count):
                attrs = {"size": s, "cat": "ملاكي", "cons": "Radial", "li": "95", "si": "H"}
                if origin(b, o):
                    attrs["origin"] = origin(b, o)
                card = create(self.f.con, self.f.by, Item(None, "tire", f"{tag}-{i}-{copy}", name(b, s), brand=brand(b),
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

    def test_paste_uses_saved_compound_brand_names_without_editing_cards(self):
        from morv.infra.items import Item, create
        attrs = {"size": "205/70R15", "cat": "ملاكي", "cons": "Radial", "li": "95", "si": "H",
                 "origin": "China"}
        card = create(self.f.con, self.f.by, Item(None, "tire", "LOCAL-COMPOUND", "Local Nova",
                      brand="Local Nova", price_retail=100000, attrs=attrs))
        before = self.snapshot()
        _, rows = self.paste("Local Nova 205/70R15 China 3500")
        self.assertEqual(rows[0].parsed.brand, "local nova")
        self.assertEqual(rows[0].item.id, card.id)
        self.assertTrue(rows[0].confirmed)
        self.assertEqual(self.snapshot(), before)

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

    def test_no_origin_warning_when_the_card_country_is_the_same_country_in_another_spelling(self):
        self.make(origin=lambda b, o: {"تايلاند": "Thailand", "الصين": "China", "تركيا": "Turkey"}[o])
        dlg, rows = self.paste()
        self.assertTrue(all(r.item is not None and r.origin_warning() == "" for r in rows))
        self.assertTrue(all(dlg.model.index(i, dlg.model.ORIGIN).data(Qt.ItemDataRole.ForegroundRole) is None
                            for i in range(len(dlg.model.rows)) if dlg.model.rows[i].editable()))

    def test_the_warning_stays_when_the_card_really_has_another_country_or_none(self):
        self.make(origin=lambda b, o: "فرنسا" if b == "ماكسيس" else "")
        dlg, rows = self.paste()
        warned = [r for r in rows if r.parsed.brand == "ماكسيس"]
        for r in warned:
            self.assertIn("فرنسا", r.near_text())
        pick = warned[0]
        dlg.pick_item(pick.near[0][0].id, None, None, row=pick)
        self.assertIn("فرنسا", pick.origin_warning())

    def test_picking_clears_the_stale_suggestion_and_near_list_and_keeps_the_full_candidate_pool(self):
        ids = self.make(origin=lambda b, o: "")
        dlg, rows = self.paste()
        first = rows[0]
        self.assertTrue(first.suggestion and first.near)
        other = rows[1].item
        dlg.pick_item(other.id, None, None, row=first)
        self.assertEqual((first.item.id, first.suggestion, first.near, first.confirmed), (other.id, "", (), False))
        self.assertEqual(first.status(), "راجع البيانات")
        self.assertEqual({i.id for i in first.pool}, set(ids[:5]))               # every card of that size

    def test_the_picker_lists_near_cards_first_even_when_a_text_search_cannot_find_them(self):
        from PySide6.QtCore import QPersistentModelIndex

        from morv.infra import items
        legacy = {"205/70R15": "205/70 r15", "235/65R16": "٢٣٥/٦٥ R١٦"}
        ids = self.make(origin=lambda b, o: "", size=lambda s: legacy[s], name=lambda b, s: f"{b} تايلندي")
        self.assertEqual(items.search(self.f.con, "205/70R15"), [])              # the old search finds none of them
        dlg, rows = self.paste()
        for index, r in enumerate(rows):
            at = QPersistentModelIndex(dlg.model.index(dlg.model.rows.index(r), dlg.model.ITEM))
            marking = r.parsed.size
            self.assertEqual(dlg.editor.pool_ids(at, marking)[0], ids[index])
            self.assertEqual(len(dlg.editor.pool_ids(at, marking)), 5 if marking == "205/70R15" else 4)
            self.assertEqual(dlg.editor.pool_ids(at, "zzz-nothing"), [])
            self.assertEqual(dlg.editor.pool_ids(at, r.pool[0].name[:4]) != [], True)

    def test_the_search_box_in_the_review_table_shows_the_pool(self):
        from morv.infra import items
        ids = self.make(origin=lambda b, o: "", size=lambda s: "205/70 r15" if s == "205/70R15" else s,
                        name=lambda b, s: f"{b} تايلندي")
        dlg, rows = self.paste()
        index = dlg.model.index(dlg.model.rows.index(rows[0]), dlg.model.ITEM)
        dlg.table.edit(index)
        editor = dlg.editor.active_editor
        editor.setText("205/70R15")
        editor.search()
        shown = items.rows_by_id(self.f.con, editor.pool("205/70R15"))
        self.assertEqual([r[0] for r in shown][0], ids[0])
        self.assertTrue(editor.popup.isVisible())

    def test_a_battery_card_with_a_decimal_capacity_matches_a_whole_number_offer(self):
        from morv.infra.items import Item, create
        card = create(self.f.con, self.f.by, Item(None, "battery", "BT-REAL", "Bosch 70", brand="Bosch",
                                                  price_retail=100000, attrs={"ah": "70", "volt": "12V", "cca": "640", "tech": "EFB", "box": "L3", "pol": "الموجب يمين", "eq": "DIN H6", "dims": "278×175×190", "rc": "120", "term": "مخروطي قياسي", "ss": "نعم"}))
        self.f.con.execute("UPDATE item_attrs SET value='70.0' WHERE item_id=? AND field_key='ah'", (card.id,))
        dlg, rows = self.paste("70 امبير\nBosch 3500")
        self.assertEqual([r.item.id for r in rows], [card.id])
        self.assertTrue(rows[0].confirmed)

    def test_a_code_or_barcode_in_the_offer_selects_exactly_that_card(self):
        from morv.infra.items import Item, create
        ids = self.make()
        barcoded = create(self.f.con, self.f.by, Item(None, "tire", "BAR-1", "Other label", brand="Atlas", barcode="6221234567890",
                                                      price_retail=1, attrs={"size": "205/70R15", "origin": "تايلاند",
                                                                             "cat": "ملاكي", "cons": "Radial", "li": "95", "si": "H"}))
        dlg, rows = self.paste("205/70R15\nباركود 6221234567890 3500\nكود REAL-4-0 3500")
        self.assertEqual([r.item.id for r in rows], [barcoded.id, ids[3]])
        self.assertTrue(all(r.candidate_count == 1 and r.confirmed for r in rows))
        wrong = self.paste("235/65R16\nكود REAL-4-0 3500")[1][0]                  # that card is a 205/70R15
        self.assertIsNone(wrong.item)
        self.assertIn("الكود", wrong.near_text())

    def test_selected_ready_rows_are_confirmed_or_excluded_together(self):
        from PySide6.QtCore import QItemSelectionModel
        self.make()
        dlg, rows = self.paste("205/70R15\nأطلس تايلندي 3500\nماكسيس 10\nلاسا تركيا 4600")
        for row in dlg.model.rows:
            row.confirmed = False
        flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
        def select_all():
            for n in range(len(dlg.model.rows)):
                dlg.table.selectionModel().select(dlg.model.index(n, 0), flags)
        select_all()
        dlg.confirm_selected()
        self.assertEqual([r.confirmed for r in rows], [r.item is not None and bool(r.price) for r in rows])
        self.assertIn("مراجعة فردية", dlg.notice.text())
        select_all()
        dlg.exclude_selected()
        self.assertTrue(all(r.excluded and not r.confirmed for r in rows))

    def test_a_new_item_card_is_filled_from_the_line(self):
        self.make()
        dlg, rows = self.paste("315/80R22.5\nلونج لونج صيني 9000")
        self.assertIn("لا يوجد صنف بالمقاس", rows[0].why)
        card = own_widget(self, dlg.item_card(rows[0].parsed))
        self.assertEqual(card.widgets["size"].text(), "315/80R22.5")
        self.assertEqual(card.widgets["origin"].text(), "الصين")
        self.assertTrue(card.widgets["brand"].text())

    def test_the_user_can_select_several_rows_with_the_mouse(self):
        self.make()
        dlg, rows = self.paste("205/70R15\nأطلس تايلندي 3500\nلاسا تركيا 4600")
        dlg.show()
        self.app.processEvents()
        before = [r.confirmed for r in dlg.model.rows]
        for number, modifier in ((1, Qt.KeyboardModifier.NoModifier), (2, Qt.KeyboardModifier.ShiftModifier)):
            rect = dlg.table.visualRect(dlg.model.index(number, dlg.model.SOURCE))
            QTest.mouseClick(dlg.table.viewport(), Qt.MouseButton.LeftButton, modifier, rect.center())
        self.assertEqual(len(dlg.selected_rows()), 2)
        self.assertEqual([r.confirmed for r in dlg.model.rows], before)
        dlg.exclude_selected()
        self.assertTrue(all(r.excluded for r in rows))

    def test_a_hand_picked_card_with_another_ply_rating_is_asked_about(self):
        self.make()
        dlg, rows = self.paste("205/70R15\nأطلس تايلندي 16PR 3500")
        row = rows[0]
        atlas = next(i for i in items.with_marking(self.session.con, "tire", size="205/70R15") if "أطلس" in i.name)
        dlg.pick_item(atlas.id, atlas.kind, atlas.name, row=row)
        dlg.table.selectAll()
        dlg.confirm_selected()
        self.assertFalse(row.confirmed)
        with mock.patch("morv.ui.offer_text_dialog.ask", return_value=False) as asked:
            dlg.confirm_row(row)
        self.assertIn("PR", asked.call_args.args[2])
        card = own_widget(self, dlg.item_card(row.parsed))
        pr = card.widgets["pr"]
        self.assertIn("16", pr.currentText() if hasattr(pr, "currentText") else pr.text())

    def test_the_first_row_is_not_selected_for_bulk_actions_after_analysis(self):
        self.make()
        dlg, _rows = self.paste("205/70R15\nأطلس تايلندي 3500")
        self.assertEqual(dlg.selected_rows(), [])

    def test_bulk_confirm_leaves_lines_that_need_their_own_review(self):
        self.make()
        dlg, rows = self.paste("205/70R15\nأطلس تايلندي 3500\nلاسا تركيا\nالسعر 4600")
        no_origin, next_line_price = rows
        no_origin.item = dataclasses.replace(no_origin.item, attrs={**no_origin.item.attrs, "origin": ""})
        no_origin.confirmed = False
        dlg.table.selectAll()
        dlg.confirm_selected()
        self.assertEqual([no_origin.confirmed, next_line_price.confirmed], [False, False])
        self.assertIn("مراجعة فردية", dlg.notice.text())
        dlg.confirm_row(next_line_price)
        self.assertTrue(next_line_price.confirmed)

    def test_a_card_with_another_code_than_the_line_is_never_confirmed_silently(self):
        self.make()
        dlg, rows = self.paste("205/70R15\nكود ZZ-99 أطلس تايلندي 3500")
        row = rows[0]
        atlas = next(i for i in items.with_marking(self.session.con, "tire", size="205/70R15")
                     if "أطلس" in i.name)
        dlg.pick_item(atlas.id, atlas.kind, atlas.name, row=row)
        self.assertIn("ZZ-99", row.status())
        dlg.table.selectAll()
        dlg.confirm_selected()
        self.assertFalse(row.confirmed)
        with mock.patch("morv.ui.offer_text_dialog.ask", return_value=False) as asked:
            dlg.confirm_row(row)
        self.assertIn("ZZ-99", asked.call_args.args[2])
        self.assertFalse(row.confirmed)

    def test_conditions_over_the_limit_keep_the_review_open(self):
        from morv.infra import items
        ids = self.make()
        dlg, rows = self.paste("205/70R15\nأطلس تايلندي 3500")
        row = rows[0]
        row.item, row.confirmed = items.get(self.f.con, ids[0]), True
        row.parsed = dataclasses.replace(row.parsed, conditions=("ضمان سنة",))
        dlg.existing_conditions = "x" * 2000
        dlg.apply()
        self.assertEqual(dlg.result_items, ())
        self.assertIn("الحد المسموح", dlg.notice.text())
        dlg.existing_conditions = ""
        dlg.apply()
        self.assertEqual(len(dlg.result_items), 1)

    def test_a_saved_card_code_written_bare_is_passed_to_the_parser(self):
        from morv.infra import items
        ids = self.make()
        self.f.con.execute("UPDATE items SET code='TR-0000777' WHERE id=?", (ids[1],))
        self.assertEqual(items.identities(self.f.con)["TR-0000777"], ("code", "tire"))
        row = self.paste("TR-0000777 3500")[1][0]
        self.assertEqual((row.item.id, row.parsed.code, row.parsed.price), (ids[1], "TR-0000777", 350000))
        self.f.con.execute("UPDATE items SET active=0 WHERE id=?", (ids[1],))
        self.assertNotIn("TR-0000777", items.identities(self.f.con))

    def test_a_picked_card_of_another_brand_or_capacity_is_asked_about_at_confirmation(self):
        from morv.infra import items
        from morv.ui.offer_text_dialog import marking_difference
        ids = self.make()
        dlg, rows = self.paste("205/70R15\nأطلس تايلندي 3500")
        other = next(i for i in ids if items.get(self.f.con, i).attrs["size"] == "205/70R15"
                     and items.get(self.f.con, i).brand != "أطلس")
        dlg.pick_item(other, "tire", "other", row=rows[0])
        with mock.patch("morv.ui.offer_text_dialog.ask", return_value=False) as asked:
            dlg.confirm_row(rows[0])
        self.assertTrue(asked.called)
        self.assertFalse(rows[0].confirmed)
        battery = items.Item(None, "battery", "B", "B", attrs={"ah": "80"})
        self.assertTrue(marking_difference(parse_offer_text("70 امبير لاسا 3500")[0], battery))

    def test_another_kind_is_refused_and_another_size_is_asked_about(self):
        from morv.infra.items import Item, create
        ids = self.make()
        battery = create(self.f.con, self.f.by, Item(None, "battery", "B-1", "B", brand="Atlas", price_retail=1,
                                                     attrs={"ah": "70", "volt": "12V", "cca": "640", "tech": "EFB", "box": "L3", "pol": "الموجب يمين", "dims": "278×175×190", "origin": "مصر", "cat": "ملاكي"}))
        dlg, rows = self.paste("205/70R15\nأطلس تايلندي 3500")
        row, chosen = rows[0], rows[0].item
        dlg.pick_item(battery.id, "battery", "B", row=row)
        self.assertEqual(row.item, chosen)
        dlg.pick_item(ids[-1], "tire", "other size", row=row)
        self.assertTrue(row.suggestion)
        with mock.patch("morv.ui.offer_text_dialog.ask", return_value=False) as asked:
            dlg.confirm_row(row)
        self.assertTrue(asked.called)
        self.assertFalse(row.confirmed)

    def test_the_read_only_diagnostic_names_the_fact_that_excludes_each_card(self):
        import importlib.util
        from pathlib import Path
        spec = importlib.util.spec_from_file_location(
            "diagnose_offer_matching", Path(__file__).resolve().parents[1] / "tools" / "diagnose_offer_matching.py")
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        self.make(origin=lambda b, o: "فرنسا" if b == "ماكسيس" else ("" if b == "أطلس" else o),
                  brand=lambda b: "Pirelli" if b == "ميشلان" else b)
        before = self.snapshot()
        report = "\n".join(tool.explain(self.f.con, EXAMPLE))
        self.assertEqual(report.count("=>  MATCH"), 5)
        self.assertEqual(report.count("NEAR: بلد الصنع غير مسجل في بطاقة الصنف"), 1)
        self.assertEqual(report.count("NEAR: بلد الصنع في بطاقة الصنف فرنسا"), 2)
        self.assertIn("EXCLUDED: الماركة في البطاقة", report)
        self.assertEqual(self.snapshot(), before)

    def test_titles_and_terms_are_not_rows_to_pick_and_an_unknown_code_is_only_reviewed(self):
        ids = self.make()
        text = ("عرض سعر شركة النور\n205/70R15\nأطلس تايلندي كود NOPE-1 3500\n"
                "أطلس تايلندي 3500\nمدة التوريد 3 أيام\nالشحن مجاني")
        from morv.ui.offer_text_dialog import OfferTextDialog
        dlg = own_widget(self, OfferTextDialog(self.session))
        dlg.show()
        dlg.source.setPlainText(text)
        dlg.analyze()
        by_status = [(r.parsed.status, r.item and r.item.id) for r in dlg.model.rows]
        self.assertNotIn("title", [status for status, _ in by_status])
        self.assertEqual([(s, i) for s, i in by_status if s == "item"], [("item", None), ("item", ids[1])])
        unknown = next(r for r in dlg.model.rows if r.parsed.code)
        self.assertEqual(unknown.status(), "أصناف قريبة تحتاج مراجعة")
        self.assertIn("الكود", unknown.near_text())
        self.assertEqual([r.parsed.status for r in dlg.model.rows if r.parsed.status == "condition"], ["condition"] * 2)

    def test_the_five_offers_pasted_together_against_the_shop_cards(self):
        from tests.test_offer_text_matching import FIVE_OFFERS
        self.make()
        before = self.snapshot()
        dlg, rows = self.paste("\n".join(FIVE_OFFERS))
        sources = {r.parsed.source: r for r in dlg.model.rows}
        qty = sources["ماكسيس 205/70R15 تايلندي - 10 قطع - 4500 جنيه"]
        self.assertEqual((qty.parsed.price, qty.parsed.qty), (450000, 10))
        self.assertNotIn("عرض أسعار الإطارات", [r.parsed.source for r in dlg.model.rows if r.parsed.status == "item"])
        inherited = sources["لاسا تركي 5700"]
        self.assertEqual((inherited.parsed.status, inherited.item), ("unparsed", None))
        self.assertEqual(self.snapshot(), before)

    def test_item_type_prefix_and_suffix_select_real_cards_in_the_dialog(self):
        from morv.infra.items import Item, create
        ids = self.make()
        battery = create(self.f.con, self.f.by, Item(
            None, "battery", "BT-PREFIX", "Bosch 70", brand="Bosch", price_retail=100000,
            attrs={"ah": "70", "origin": "ألمانيا", "volt": "12V", "cca": "640", "tech": "EFB",
                   "box": "L3", "pol": "الموجب يمين", "eq": "DIN H6", "dims": "278×175×190",
                   "rc": "120", "term": "مخروطي قياسي", "ss": "نعم"}))
        before = self.snapshot()
        _dlg, rows = self.paste("إطار ماكسيس 235/65R16 تايلندي 5450 عدد 2\n"
                                "أطلس إطار 205/70R15 تايلندي 3500 عدد 4\n"
                                "بطارية بوش 70 أمبير ألماني 3500 عدد 3")
        self.assertEqual([r.item.id for r in rows], [ids[6], ids[1], battery.id])
        self.assertTrue(all(r.confirmed and r.parsed.qty for r in rows))
        self.assertEqual(self.snapshot(), before)

    def test_known_brand_anywhere_selects_only_the_matching_card_and_keeps_review(self):
        ids = self.make()
        before = self.snapshot()
        dialog, rows = self.paste("متوفر الآن ماكسيس 235/65R16 تايلندي 5450 عدد 2\n"
                                  "كوتش أطلس 205/70R15 تايلندي 3500 عدد 4\n"
                                  "ماكسيس ميشلان 235/65R16 تايلندي 7400 عدد 2")
        self.assertEqual([r.item.id for r in rows], [ids[6], ids[1]])
        self.assertFalse(rows[0].confirmed)
        self.assertIn("متوفر الان", rows[0].parsed.notes)
        self.assertTrue(rows[1].confirmed)
        ambiguous = next(r for r in dialog.model.rows if r.parsed.status == "unparsed")
        self.assertIsNone(ambiguous.item)
        self.assertFalse(ambiguous.confirmed)
        self.assertEqual(self.snapshot(), before)
