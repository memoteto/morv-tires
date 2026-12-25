"""Choosing an item suggestion opens the existing comparison for that one item across every matching offer."""
from contextlib import contextmanager
from unittest import mock
import unittest

from morv.core.money import fmt
from morv.core.rfq import QuoteLine, QuoteTerms
from morv.infra import rfq, supplier_offers
from morv.core.text import norm_ar
from tests import test_rfq as fixtures
from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt, wait_until

ITEMS = (("Michelin Primacy", "TR-MIC", "205/55R16"), ("Pirelli Cinturato", "TR-PIR", "205/55R16"),
         ("Hankook Ventus", "TR-HAN", "215/60R17"), ("Bridgestone Turanza", "TR-BRI", "225/45R17"),
         ("Goodyear Assurance", "TR-GOO", "195/65R15"))
PRICES = (250000, 245000, 260000, 248000)      # the chosen tire, one price per supplier


@require_qt()
class OfferItemCompareTest(unittest.TestCase):
    def setUp(self):
        from morv.ui import theme
        from morv.ui.session import Session

        self.f = fixtures.RfqTest("test_request_revisions_snapshots_stale_editor_and_replay")
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.con, self.by = self.f.con, self.f.admin
        self.app = get_app()
        theme.apply(self.app)
        assert_no_widget_leaks(self)
        self.session = Session(self.con, self.by)
        self.items = []
        for code, name, size in ((c, n, s) for n, c, s in ITEMS):
            item = self.con.execute("INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super)"
                                    " VALUES('tire',?,?,?,100,100,100)", (code, name, norm_ar(name))).lastrowid
            self.con.execute("INSERT INTO item_attrs(item_id,field_key,value) VALUES(?,'size',?)", (item, size))
            self.items.append(item)
        self.offers = [self.offer(n) for n in range(4)]

    def offer(self, n, supplier=None, reference=None, items=None, price=None):
        lines = tuple(QuoteLine(None, f"lot{k}", 5, price or (PRICES[n] if k == 0 else 100000 + 7000 * k + n),
                                offered_item_id=self.items[k], conformity="match") for k in (items if items is not None else range(5)))
        return rfq.save_quote(
            self.con, self.by, request_key=f"item-compare-{self.f.seq}-{n}-{reference}", rfq_revision_id=None,
            supplier_id=self.f.suppliers[n if supplier is None else supplier], reference=reference or f"R-{n}",
            issued=self.f.issued, expires=self.f.expires, terms=QuoteTerms(price_mode="none"),
            lines=lines).offer_id

    def page(self):
        from morv.ui.rfq_page import RfqPage

        page = own_widget(self, RfqPage(self.session))
        page.resize(1200, 700)
        page.show()
        self.app.processEvents()
        self.assertTrue(wait_until(lambda: bool(page.model.rows)))
        return page

    def dialog(self, selection=None, item=None):
        from morv.ui.rfq_decision import DecisionDialog

        selection = selection or supplier_offers.offers_for_item(self.con, self.by, self.items[0])
        window = own_widget(self, DecisionDialog(
            self.session, selection, advisory=True, item=item or dict(id=self.items[0], name=ITEMS[0][0])))
        window.show()
        self.assertTrue(wait_until(lambda: window.data is not None and window.ready_serial == window.serial))
        return window

    @contextmanager
    def captured_dialog(self):
        """Record the comparison the page opens instead of blocking in its modal loop."""
        from morv.ui.rfq_decision import DecisionDialog

        opened = []

        def fake_exec(window):
            opened.append(window)
            self.assertTrue(wait_until(lambda: window.data is not None and window.ready_serial == window.serial))
            opened.append(self.snapshot(window))
            return 0

        with mock.patch.object(DecisionDialog, "exec", fake_exec):
            yield opened

    def snapshot(self, window):
        from PySide6.QtCore import Qt

        matrix = window.matrix
        header = [matrix.headerData(c, Qt.Orientation.Horizontal) for c in range(3, matrix.columnCount())]
        cells = [[matrix.index(r, c).data() for c in range(matrix.columnCount())] for r in range(matrix.rowCount())]
        return dict(selection=window.selection, rows=matrix.rowCount(), header=header, cells=cells,
                    title=window.windowTitle())

    def type(self, page, text):
        from PySide6.QtTest import QTest

        page.search.clear()
        page.search.setFocus()
        QTest.keyClicks(page.search, text)
        completer = page.search.completer()
        self.assertTrue(wait_until(lambda: completer.popup().isVisible() and completer.model().rowCount() > 0))

    def test_one_item_shows_its_four_prices_and_none_of_the_other_items(self):
        window = self.dialog()
        snap = self.snapshot(window)
        self.assertEqual(snap["rows"], 1)
        self.assertEqual(len(snap["header"]), 4)
        row = snap["cells"][0]
        self.assertIn(ITEMS[0][0], row[0])
        for price, cell in zip(PRICES, row[3:], strict=True):
            self.assertIn(fmt(price), cell)
        everything = " ".join(str(c) for r in snap["cells"] for c in r) + " ".join(snap["header"])
        for name, *_ in ITEMS[1:]:
            self.assertNotIn(name, everything)
        for other in (107000, 114000, 121000, 128000):      # prices of the other four items in the first offer
            self.assertNotIn(fmt(other), everything)
        self.assertIsNone(window.plan)      # nothing is bought or totalled until a quantity is typed
        self.assertEqual([e["item_id"] for e in window.entries], [self.items[0]])

    def test_the_item_row_stays_alone_when_the_user_removes_it_and_when_all_items_are_requested(self):
        window = self.dialog()
        window.change_need(0, remove=True)
        self.assertTrue(wait_until(lambda: window.ready_serial == window.serial and bool(window.entries)))
        self.assertEqual([e["item_id"] for e in window.entries], [self.items[0]])
        visible = {a.text() for a in window.options_button.menu().actions() if a.isVisible()}
        window.update_advisory_options()
        for label in ("كل الأصناف المعروضة", "الأصناف المشتركة والمطلوبة"):
            self.assertFalse(window.advisory_actions[label].isVisible(), label)
            self.assertNotIn(label, visible)
        self.assertFalse(window.advisory_actions["إضافة صنف"].isVisible())

    def test_a_quantity_totals_only_the_chosen_item_for_each_supplier(self):
        from PySide6.QtCore import Qt

        window = self.dialog()
        self.assertTrue(window.matrix.setData(window.matrix.index(0, 0), 4, Qt.ItemDataRole.EditRole))
        self.assertTrue(wait_until(lambda: window.ready_serial == window.serial))
        self.assertTrue(window.plan.complete)
        chosen = [(window.data.offers[p.offer_index].name, p.qty) for p in window.plan.picks]
        self.assertEqual([qty for _, qty in chosen], [4])
        self.assertEqual(window.plan.payable, 4 * min(PRICES))

    def test_picking_the_item_suggestion_with_the_keyboard_opens_that_comparison(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        page = self.page()
        with self.captured_dialog() as opened:
            self.type(page, "michelin")
            popup = page.search.completer().popup()      # the open list receives the keys; offscreen cannot grab them
            QTest.keyClick(popup, Qt.Key.Key_Down)
            QTest.keyClick(popup, Qt.Key.Key_Return)
            self.assertTrue(wait_until(lambda: len(opened) == 2))
        snap = opened[1]
        self.assertEqual(snap["rows"], 1)
        self.assertEqual([offer for offer, _ in snap["selection"]], self.offers)
        self.assertEqual(len(snap["header"]), 4)
        self.assertIn(ITEMS[0][0], snap["cells"][0][0])
        self.assertEqual(page.search.text(), ITEMS[0][0])

    def test_picking_it_with_the_mouse_opens_that_comparison(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        page = self.page()
        with self.captured_dialog() as opened:
            self.type(page, "michelin")
            popup = page.search.completer().popup()
            index = popup.model().index(0, 0)
            QTest.mouseClick(popup.viewport(), Qt.MouseButton.LeftButton, pos=popup.visualRect(index).center())
            self.assertTrue(wait_until(lambda: len(opened) == 2))
        self.assertEqual([offer for offer, _ in opened[1]["selection"]], self.offers)

    def test_a_code_suggestion_is_the_same_item_and_a_size_or_supplier_does_not_open_a_comparison(self):
        page = self.page()
        with self.captured_dialog() as opened:
            self.type(page, "tr-mic")
            code = next(s for s in supplier_offers.suggest_values(self.con, self.by, "tr-mic") if s.kind == "code")
            page._pick_suggestion(("code", code.key), code.label, "")
            self.assertTrue(wait_until(lambda: len(opened) == 2))
            opened.clear()
            for kind, key, label in (("size", "205/55R16", "205/55R16"), ("supplier", self.f.suppliers[0], "x"),
                                     ("offer", self.offers[0], str(self.offers[0])), ("ah", "70", "70"),
                                     ("reference", "R-0", "R-0")):
                page._pick_suggestion((kind, key), label, "")
                self.app.processEvents()
            self.app.processEvents()
            self.assertEqual(opened, [])

    def test_offers_beyond_the_visible_page_and_repeated_supplier_offers_are_all_compared(self):
        extra = self.offer(0, supplier=0, reference="SECOND", items=(0, 2), price=255000)
        page = self.page()
        with mock.patch("morv.ui.rfq_page.PAGE", 2), self.captured_dialog() as opened:
            page._pick_suggestion(("item", self.items[0]), ITEMS[0][0], "")
            self.assertTrue(wait_until(lambda: len(opened) == 2))
        snap = opened[1]
        self.assertEqual([offer for offer, _ in snap["selection"]], [*self.offers, extra])
        self.assertEqual(len(snap["header"]), 5)
        first, second = snap["header"][0], snap["header"][4]
        self.assertIn(f"عرض {self.offers[0]}", first)
        self.assertIn(f"عرض {extra}", second)
        self.assertIn(self.f.issued, second)
        self.assertEqual(snap["rows"], 1)
        self.assertIn(fmt(255000), snap["cells"][0][7])

    def test_offers_without_the_item_are_left_out_and_other_items_of_the_same_size_stay_separate(self):
        other = self.offer(1, supplier=1, reference="NOPE", items=(2, 3))
        page = self.page()
        with self.captured_dialog() as opened:
            page._pick_suggestion(("item", self.items[1]), ITEMS[1][0], "")      # same size as the first item
            self.assertTrue(wait_until(lambda: len(opened) == 2))
        snap = opened[1]
        self.assertNotIn(other, [offer for offer, _ in snap["selection"]])
        self.assertEqual([offer for offer, _ in snap["selection"]], self.offers)
        self.assertIn(ITEMS[1][0], snap["cells"][0][0])
        self.assertNotIn(ITEMS[0][0], " ".join(str(c) for c in snap["cells"][0]))

    def test_the_state_filter_decides_which_offers_are_compared_and_an_empty_result_says_so(self):
        page = self.page()
        with mock.patch("morv.ui.rfq_page.info") as info, self.captured_dialog() as opened:
            page.filter_key = "withdrawn"
            page._pick_suggestion(("item", self.items[0]), ITEMS[0][0], "")
            self.app.processEvents()
            self.assertTrue(wait_until(lambda: info.called))
        self.assertEqual(opened, [])

    def pirelli_line(self):
        return self.con.execute("SELECT min(id) FROM supplier_quote_lines WHERE offered_item_id=?",
                                (self.items[1],)).fetchone()[0]

    def test_a_confirmed_other_item_can_never_be_linked_into_the_item_comparison(self):
        from PySide6.QtCore import Qt
        from morv.core.rfq import RfqError
        from morv.infra import rfq_comparison

        selection = supplier_offers.offers_for_item(self.con, self.by, self.items[0])
        need, link = [(self.items[0], 4, None)], [(self.pirelli_line(), 1)]
        # The ordinary comparison still lets a confirmed alternative be linked, and that lowers the total.
        linked = rfq_comparison.load(self.con, self.by, selection, need, link, advisory=True)
        self.assertIn(self.pirelli_line(), linked.sources)
        # The one-item comparison refuses the link and holds no line of any other item.
        with self.assertRaises(RfqError):
            rfq_comparison.load(self.con, self.by, selection, need, link, advisory=True, only_item=self.items[0])
        alone = rfq_comparison.load(self.con, self.by, selection, need, advisory=True, only_item=self.items[0])
        self.assertEqual({v["item"]["id"] for v in alone.sources.values()}, {self.items[0]})
        window = self.dialog()
        self.assertEqual({v["item"]["id"] for v in window.data.sources.values()}, {self.items[0]})
        self.assertTrue(window.matrix.setData(window.matrix.index(0, 0), 4, Qt.ItemDataRole.EditRole))
        self.assertTrue(wait_until(lambda: window.ready_serial == window.serial))
        self.assertEqual(window.plan.payable, 4 * min(PRICES))
        self.assertEqual(window.alternative_source_ids(), set())
        window.update_advisory_options()
        self.assertFalse(window.advisory_actions["ربط البدائل"].isVisible())
        with mock.patch("morv.ui.rfq_decision_options.DocumentTableDialog") as links:
            from morv.ui.rfq_decision_options import edit_matches
            edit_matches(window)
        links.assert_not_called()
        window.matches = {self.pirelli_line(): 1}      # even a forced link cannot reach another item's price
        window.invalidate("suggestion")
        self.assertTrue(wait_until(lambda: not window.running and window.ready_serial != window.serial or window.plan is None))
        self.assertTrue(window.plan is None or window.plan.payable == 4 * min(PRICES))

    def test_the_whole_offers_comparison_is_unchanged(self):
        from morv.ui.rfq_decision import DecisionDialog

        selection = tuple(supplier_offers.current_revisions(self.con, self.by, self.offers[:2]).items())
        window = own_widget(self, DecisionDialog(self.session, selection, advisory=True))
        window.show()
        self.assertTrue(wait_until(lambda: window.data is not None and window.ready_serial == window.serial))
        self.assertEqual(window.matrix.rowCount(), 5)
        self.assertIsNone(window.focus_item)
        self.assertEqual(window.matrix.columnCount(), 5)


if __name__ == "__main__":
    unittest.main()
