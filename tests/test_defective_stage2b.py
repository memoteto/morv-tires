"""P07 defective stage 2b: supplier return from segments through purchase_returns, and the closed scrap write-off."""
from unittest import mock

from morv.infra import defective_disposals as dd
from morv.infra import inventory, ledger, purchase_returns as pr, settings
from morv.infra.defective_disposals import DefectiveError, ScrapIn, SegmentIn
from morv.infra.purchase_returns import PurchaseReturnError, ReturnLine
from tests.defective_helpers import Stage1Base
from tests.test_purchase_input_vat import Base as PurchaseVatBase

DAY = "2026-11-15"


class Base(Stage1Base):
    def setUp(self):
        super().setUp()
        self.writedown([self.layers[0]], 95000)                  # W = 100000 over 4 x 120000
        sale, line = self.sell(4, "sale-s3-0001")
        self.defect(sale, line, 4, "ret-s3-0001")                # base 380000, 95000 a unit
        self.seg = self.con.execute("SELECT id FROM defective_stock").fetchone()[0]
        self.pl = self.con.execute("SELECT purchase_line_id FROM cost_layers WHERE id=?",
                                   (self.layers[0],)).fetchone()[0]

    def back(self, qty, key="sr-s3-0001", settle=None, segment=None, day=DAY):
        return pr.post_return(self.con, self.admin, request_key=key, supplier_id=self.sup, reason="عيب مصنعي",
                              lines=[ReturnLine(self.pl, qty, segment_id=segment or self.seg)], return_date=day,
                              settlement_amount=settle, settlement_reason="اتفاق مع المورد" if settle else None)

    def last(self, source="purchase_return"):
        return self.con.execute(
            "SELECT l.account_code, l.debit, l.credit FROM journal_lines l WHERE l.entry_id = "
            "(SELECT max(id) FROM journal_entries WHERE source_type=?) ORDER BY l.line_no", (source,)).fetchall()

    def seg_row(self):
        return self.con.execute("SELECT qty_remaining, carried_remaining FROM defective_stock WHERE id=?",
                                (self.seg,)).fetchone()


class SupplierReturnTest(Base):
    def test_return_credits_1430_at_carried_value_and_leaves_sellable_stock_alone(self):
        stock = (self.layer(self.layers[0]), self.layer(self.layers[1]), inventory.on_hand(self.con, self.tire))
        r = self.back(1)
        self.assertEqual(sorted(self.last()), sorted([("1430", 0, 95000), ("2110", 95000, 0)]))
        self.assertEqual(self.seg_row(), (3, 285000))
        self.assertEqual(ledger.account_balance(self.con, "1430"), 285000)
        self.assertEqual((self.layer(self.layers[0]), self.layer(self.layers[1]), inventory.on_hand(self.con, self.tire)),
                         stock)
        head = self.con.execute("SELECT kind, ledger_amount, purchase_return_id, entry_id IS NOT NULL "
                                "FROM defective_disposals").fetchone()
        self.assertEqual(head, ("supplier_return", 95000, r.id, 1))
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_settlement_difference_goes_to_5160_and_value_follows_earlier_impairment(self):
        dd.impair(self.con, self.admin, request_key="imp-s3-0001", lines=[SegmentIn(self.seg, 40000)],
                  disposal_date="2026-11-14", reason="هبوط سعر", reference="عرض-1")
        self.back(1, settle=80000)                                  # one unit now carries 85000
        self.assertEqual(sorted(self.last()), sorted([("1430", 0, 85000), ("2110", 80000, 0), ("5160", 5000, 0)]))
        self.assertEqual(self.seg_row(), (3, 255000))
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_reverse_restores_the_units_and_value_and_cannot_repeat(self):
        r = self.back(2)
        pr.reverse_return(self.con, self.admin, request_key="rev-s3-0001", return_id=r.id, reason="خطأ مستند")
        self.assertEqual(self.seg_row(), (4, 380000))
        self.assertEqual(ledger.account_balance(self.con, "1430"), 380000)
        self.assertEqual(self.con.execute("SELECT count(*) FROM defective_disposals WHERE reverses_id IS NOT NULL")
                         .fetchone()[0], 1)
        self.assertEqual(inventory.reconcile(self.con), [])
        with self.assertRaises(PurchaseReturnError):
            pr.reverse_return(self.con, self.admin, request_key="rev-s3-0002", return_id=r.id, reason="تكرار")

    def test_reverse_is_refused_after_a_later_operation_on_the_segment(self):
        r = self.back(1)
        dd.impair(self.con, self.admin, request_key="imp-s3-0002", lines=[SegmentIn(self.seg, 1000)],
                  disposal_date=DAY, reason="هبوط سعر", reference="عرض-1")
        with self.assertRaises(PurchaseReturnError):
            pr.reverse_return(self.con, self.admin, request_key="rev-s3-0003", return_id=r.id, reason="خطأ مستند")
        self.assertEqual(self.seg_row(), (3, 284000))

    def test_one_document_can_mix_sellable_stock_and_a_defective_segment(self):
        second = self.con.execute("SELECT purchase_line_id FROM cost_layers WHERE id=?", (self.layers[1],)).fetchone()[0]
        pr.post_return(self.con, self.admin, request_key="sr-s3-mixed", supplier_id=self.sup, reason="عيب مصنعي",
                       lines=[ReturnLine(self.pl, 1, segment_id=self.seg), ReturnLine(second, 1)], return_date=DAY)
        self.assertEqual(sorted(self.last()), sorted([("1430", 0, 95000), ("1410", 0, 130000), ("2110", 225000, 0)]))
        self.assertEqual(self.layer(self.layers[1])[0], 1)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_refusals_zero_value_foreign_segment_quantity_permission_and_gate(self):
        with self.assertRaises(PurchaseReturnError):
            self.back(5, key="sr-s3-0002")
        with self.assertRaises(PurchaseReturnError):
            self.back(1, key="sr-s3-0003", segment=999)
        with self.assertRaises(PurchaseReturnError):
            pr.post_return(self.con, self.user("clerk1"), request_key="sr-s3-0004", supplier_id=self.sup, reason="عيب",
                           lines=[ReturnLine(self.pl, 1, segment_id=self.seg)], return_date=DAY)
        settings.put(self.con, "inventory.nrv_enabled", "0")
        with self.assertRaises(PurchaseReturnError):
            self.back(1, key="sr-s3-0005")
        settings.put(self.con, "inventory.nrv_enabled", "1")
        dd.impair(self.con, self.admin, request_key="imp-s3-0003", lines=[SegmentIn(self.seg, 380000)],
                  disposal_date="2026-11-14", reason="تلف كامل", reference="فحص-1")
        with self.assertRaises(PurchaseReturnError):
            self.back(1, key="sr-s3-0006")
        self.assertEqual(self.con.execute("SELECT count(*) FROM purchase_returns").fetchone()[0], 0)

    def test_replay_does_not_move_the_units_twice(self):
        first = self.back(1)
        again = self.back(1)
        self.assertEqual((again.id, again.replayed), (first.id, True))
        self.assertEqual(self.seg_row(), (3, 285000))

    def test_failure_while_recording_the_move_rolls_the_whole_return_back(self):
        with mock.patch.object(dd, "record_move", side_effect=RuntimeError("boom")), self.assertRaises(RuntimeError):
            self.back(1)
        self.assertEqual(self.con.execute("SELECT count(*) FROM purchase_returns").fetchone()[0], 0)
        self.assertEqual(self.seg_row(), (4, 380000))
        self.assertEqual(ledger.account_balance(self.con, "1430"), 380000)

    def test_listing_shows_the_remaining_defective_units_of_the_supplier(self):
        self.back(1)
        self.assertEqual(pr.returnable_defective(self.con, self.sup),
                         [(self.seg, self.pl, "TR-1", "2024", 3, 285000, "pending")])

    def test_reconcile_catches_a_quantity_that_does_not_match_the_documents(self):
        self.back(1)
        self.con.execute("UPDATE defective_stock SET qty_remaining = 4")
        self.assertTrue(any("الكمية المتبقية" in p for p in inventory.reconcile(self.con)))


class ScrapTest(Base):
    def scrap(self, qty, key="scr-s3-0001"):
        return dd.scrap_loss(self.con, self.admin, request_key=key, lines=[ScrapIn(self.seg, qty)], disposal_date=DAY,
                             reason="تلف نهائي", reference="محضر-1")

    def classify(self):
        dd.classify(self.con, self.admin, request_key="cls-s3-0001", segment_ids=[self.seg], status="safety",
                    disposal_date=DAY, reason="فحص فني", reference="فحص-1")

    def test_scrap_stays_closed_until_the_switch_and_needs_a_classified_segment(self):
        self.classify()
        with self.assertRaises(DefectiveError):
            self.scrap(1)
        settings.put(self.con, dd.SCRAP_KEY, "1")
        self.scrap(1)
        self.assertEqual(self.last("defective_disposal"), [("5290", 95000, 0), ("1430", 0, 95000)])
        self.assertEqual(self.seg_row(), (3, 285000))
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_pending_segment_cannot_be_scrapped(self):
        settings.put(self.con, dd.SCRAP_KEY, "1")
        with self.assertRaises(DefectiveError):
            self.scrap(1)

    def test_scrap_reverse_restores_and_zero_value_scrap_posts_no_entry(self):
        settings.put(self.con, dd.SCRAP_KEY, "1")
        self.classify()
        d = self.scrap(2)
        dd.reverse(self.con, self.admin, request_key="rev-s3-0010", disposal_id=d.id, reverse_date=DAY, reason="خطأ إدخال")
        self.assertEqual(self.seg_row(), (4, 380000))
        self.assertEqual(self.last("defective_disposal"), [("1430", 190000, 0), ("5290", 0, 190000)])
        self.assertEqual(inventory.reconcile(self.con), [])
        dd.impair(self.con, self.admin, request_key="imp-s3-0010", lines=[SegmentIn(self.seg, 380000)],
                  disposal_date=DAY, reason="تلف كامل", reference="فحص-2")
        before = self.con.execute("SELECT count(*) FROM journal_entries").fetchone()[0]
        z = self.scrap(4, key="scr-s3-0002")
        self.assertEqual(self.con.execute("SELECT ledger_amount, entry_id FROM defective_disposals WHERE id=?",
                                          (z.id,)).fetchone(), (0, None))
        self.assertEqual(self.con.execute("SELECT count(*) FROM journal_entries").fetchone()[0], before)
        self.assertEqual(self.seg_row(), (0, 0))
        self.assertEqual(inventory.reconcile(self.con), [])


class VatTest(PurchaseVatBase):
    """Original deductible input VAT of the purchase line follows the units returned from a defective segment."""

    def test_default_settlement_adds_the_deductible_vat_share_and_clears_it(self):
        from morv.core.sales_rules import Payment
        from morv.infra import sale_returns, sales
        from morv.infra.sale_returns import ReturnLineIn
        from morv.infra.sales import SaleLineIn
        self.enable_tax()
        item = self.item()
        invoice = self.buy(item, 2, 100000, rate=1400, deductible=True)          # 2 x 100000 + 28000 VAT
        line = self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (invoice.id,)).fetchone()[0]
        settings.put(self.con, "tax.enabled", "0")
        sale = sales.post_sale(self.con, self.admin, request_key="vat-sale-0001", customer_id=None,
                               lines=[SaleLineIn(item, 2, 150000)], payments=[Payment("cash", 300000, received=300000)],
                               sale_date="2026-11-28")
        sline = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        sale_returns.post_return(self.con, self.admin, request_key="vat-ret-0001", sale_id=sale.id,
                                 lines=[ReturnLineIn(sline, 2, "defective")], reason="سبب وهمي", refund_method="cash",
                                 return_date="2026-11-29")
        settings.put(self.con, "inventory.nrv_enabled", "1")
        seg = self.con.execute("SELECT id FROM defective_stock").fetchone()[0]
        pr.post_return(self.con, self.admin, request_key="vat-sr-0001", supplier_id=self.sup, reason="عيب مصنعي",
                       lines=[ReturnLine(line, 1, segment_id=seg)], return_date="2026-11-30")
        rows = self.con.execute(
            "SELECT l.account_code, l.debit, l.credit FROM journal_lines l WHERE l.entry_id = "
            "(SELECT max(id) FROM journal_entries WHERE source_type='purchase_return')").fetchall()
        self.assertEqual(sorted(rows), sorted([("1430", 0, 100000), ("1520", 0, 14000), ("2110", 114000, 0)]))
        self.assertEqual(ledger.account_balance(self.con, "1430"), 100000)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertEqual(inventory.reconcile(self.con), [])
