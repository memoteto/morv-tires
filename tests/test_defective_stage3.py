"""P07 defective stage 3: sale of defective units through post_sale and their return."""
from morv.core.sales_rules import Payment
from morv.infra import defective_disposals as dd
from morv.infra import inventory, ledger, sale_returns, sales
from morv.infra.sale_returns import ReturnError, ReturnLineIn
from morv.infra.sales import SaleError, SaleLineIn
from tests.defective_helpers import Stage1Base

DAY = "2026-11-15"


class Base(Stage1Base):
    def setUp(self):
        super().setUp()
        self.writedown([self.layers[0]], 95000)                  # W = 100000 over 4 x 120000
        sale, line = self.sell(4, "sale-s3b-0001")
        self.defect(sale, line, 4, "ret-s3b-0001")               # base 380000, 95000 a unit
        self.seg = self.con.execute("SELECT id FROM defective_stock").fetchone()[0]

    def classify(self, status="cosmetic", key="cls-s3b-0001"):
        return dd.classify(self.con, self.admin, request_key=key, segment_ids=[self.seg], status=status,
                           disposal_date=DAY, reason="فحص", reference="فحص-1")

    def sell_defective(self, qty, price, key="dsale-0001", notes=None, declared=False, day=DAY):
        return sales.post_sale(self.con, self.admin, request_key=key, customer_id=None, sale_date=day, notes=notes,
                               lines=[SaleLineIn(self.tire, qty, price, defective=((self.seg, qty),),
                                                 scrap_declared=declared)],
                               payments=[Payment("cash", price * qty, received=price * qty)])

    def seg_row(self):
        return self.con.execute("SELECT qty_remaining, carried_remaining FROM defective_stock WHERE id=?",
                                (self.seg,)).fetchone()

    def sale_line(self, sale):
        return self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]


class SellTest(Base):
    def test_cosmetic_sale_posts_cost_once_against_1430_and_no_stock_issue(self):
        self.classify()
        stock = (self.layer(self.layers[0]), self.layer(self.layers[1]), inventory.on_hand(self.con, self.tire))
        sale = self.sell_defective(1, 70000)
        self.assertEqual(self.entry("defective_disposal"), [("5110", 95000, 0), ("1430", 0, 95000)])
        self.assertEqual(self.seg_row(), (3, 285000))
        self.assertEqual(ledger.account_balance(self.con, "1430"), 285000)
        self.assertEqual((self.layer(self.layers[0]), self.layer(self.layers[1]), inventory.on_hand(self.con, self.tire)),
                         stock)
        self.assertIsNone(self.con.execute("SELECT 1 FROM stock_issues WHERE source_id=? AND source_type='sale'",
                                           (sale.id,)).fetchone())
        head = self.con.execute("SELECT kind, ledger_amount, sale_id, entry_id IS NOT NULL FROM defective_disposals "
                                "WHERE kind='sell'").fetchone()
        self.assertEqual(head, ("sell", 95000, sale.id, 1))

    def test_pending_units_are_refused(self):
        with self.assertRaisesRegex(SaleError, "بانتظار الفحص"):
            self.sell_defective(1, 70000)
        self.assertEqual(self.seg_row(), (4, 380000))

    def test_safety_needs_declaration_and_note(self):
        self.classify("safety")
        with self.assertRaisesRegex(SaleError, "فئة السلامة"):
            self.sell_defective(1, 5000)
        with self.assertRaisesRegex(SaleError, "فئة السلامة"):
            self.sell_defective(1, 5000, key="dsale-0002", declared=True)
        self.sell_defective(1, 5000, key="dsale-0003", declared=True, notes="خردة غير صالح للطريق")
        self.assertEqual(self.seg_row(), (3, 285000))

    def test_below_cost_needs_permission(self):
        self.classify()
        cashier = self.user("cashierd", perms=("sales.post", "sales.price_override", "inventory.defective.dispose"))
        with self.assertRaisesRegex(SaleError, "أقل من التكلفة"):
            sales.post_sale(self.con, cashier, request_key="dsale-0004", customer_id=None, sale_date=DAY,
                            lines=[SaleLineIn(self.tire, 1, 70000, defective=((self.seg, 1),))],
                            payments=[Payment("cash", 70000, received=70000)])

    def test_permission_and_gate_are_required(self):
        self.classify()
        plain = self.user("cashiere", perms=("sales.post",))
        with self.assertRaisesRegex(SaleError, "صلاحية"):
            sales.post_sale(self.con, plain, request_key="dsale-0005", customer_id=None, sale_date=DAY,
                            lines=[SaleLineIn(self.tire, 1, 200000, defective=((self.seg, 1),))],
                            payments=[Payment("cash", 200000, received=200000)])

    def test_quantity_and_duplicate_rules(self):
        self.classify()
        with self.assertRaisesRegex(SaleError, "مجموع كميات"):
            sales.post_sale(self.con, self.admin, request_key="dsale-0006", customer_id=None, sale_date=DAY,
                            lines=[SaleLineIn(self.tire, 2, 100000, defective=((self.seg, 1),))],
                            payments=[Payment("cash", 200000, received=200000)])
        with self.assertRaisesRegex(SaleError, "الكمية المتاحة"):
            self.sell_defective(5, 70000, key="dsale-0007")

    def test_replay_returns_the_same_invoice_without_a_second_exit(self):
        self.classify()
        first = self.sell_defective(1, 70000)
        again = self.sell_defective(1, 70000)
        self.assertEqual((first.id, again.replayed), (again.id, True))
        self.assertEqual(self.seg_row(), (3, 285000))

    def test_zero_carried_units_sell_without_a_cost_entry(self):
        self.classify()
        dd.impair(self.con, self.admin, request_key="imp-s3b-0001", lines=[dd.SegmentIn(self.seg, 380000)],
                  disposal_date=DAY, reason="لا قيمة", reference="عرض-1")
        before = len(self.entry("defective_disposal"))
        self.sell_defective(1, 5000)
        head = self.con.execute("SELECT ledger_amount, entry_id FROM defective_disposals WHERE kind='sell'").fetchone()
        self.assertEqual(head, (0, None))
        self.assertEqual(len(self.entry("defective_disposal")), before)

    def test_reconcile_is_clean_after_a_sale(self):
        self.classify()
        self.sell_defective(2, 70000)
        self.assertEqual(inventory.reconcile(self.con), [])


class ReturnTest(Base):
    def setUp(self):
        super().setUp()
        self.classify()
        self.sale = self.sell_defective(2, 70000)
        self.line = self.sale_line(self.sale)

    def give(self, qty, key, condition="defective"):
        return sale_returns.post_return(self.con, self.admin, request_key=key, sale_id=self.sale.id,
                                        lines=[ReturnLineIn(self.line, qty, condition)], reason="سبب وهمي",
                                        refund_method="cash", return_date="2026-11-20")

    def test_sound_condition_is_refused(self):
        with self.assertRaisesRegex(ReturnError, "من المعيب"):
            self.give(1, "sret-s3b-0001", "sound")

    def test_return_posts_cost_once_and_creates_a_pending_segment(self):
        stock = (self.layer(self.layers[0]), self.layer(self.layers[1]), inventory.on_hand(self.con, self.tire))
        self.give(1, "sret-s3b-0002")
        self.assertEqual([r for r in self.entry("sale_return")[:4] if r[0] in ("1430", "5110")],
                         [("1430", 95000, 0), ("5110", 0, 95000)])
        self.assertEqual(ledger.account_balance(self.con, "1430"), 190000 + 95000)
        self.assertEqual((self.layer(self.layers[0]), self.layer(self.layers[1]), inventory.on_hand(self.con, self.tire)),
                         stock)
        new = self.con.execute("SELECT qty_in, hist_in, base_in, carried_remaining, status, layer_id FROM "
                               "defective_stock WHERE id<>?", (self.seg,)).fetchone()
        self.assertEqual(new, (1, 120000, 95000, 95000, "pending", self.layers[0]))
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_second_return_beyond_sold_quantity_is_refused(self):
        self.give(2, "sret-s3b-0003")
        with self.assertRaises(ReturnError):
            self.give(1, "sret-s3b-0004")
        self.assertEqual(ledger.account_balance(self.con, "1430"), 380000)

    def test_value_after_later_impairment_returns_at_the_sold_value(self):
        dd.impair(self.con, self.admin, request_key="imp-s3b-0002", lines=[dd.SegmentIn(self.seg, 40000)],
                  disposal_date="2026-11-18", reason="هبوط", reference="عرض-2")
        self.give(2, "sret-s3b-0005")
        self.assertEqual(ledger.account_balance(self.con, "1430"), 380000 - 40000)
        self.assertEqual(inventory.reconcile(self.con), [])
