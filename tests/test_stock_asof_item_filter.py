"""The per-item stock history query must equal the shop-wide one and must not scan every item's history."""
import random
from unittest import mock

from morv.core.sales_rules import Payment
from morv.infra import inventory, purchase_returns, purchasing, sale_returns, sales, stock_adjustments, stock_asof
from morv.infra.purchase_returns import ReturnLine
from morv.infra.purchasing import PurchaseLine
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn
from morv.infra.stock_adjustments import AdjustLine
from tests import test_reports_batch2 as base
from tests.stock_guard import unguarded

DAYS = [f"2026-11-{d:02d}" for d in range(1, 29)]


def _reference_negative_days(con, item_id=None):
    """The original single-filter query, kept as the oracle the new per-branch filter is compared with."""
    joins, event_date = stock_asof._paths(con, "a")
    return con.execute(
        "WITH ev AS (SELECT item_id, d, sum(q) q FROM ("
        "SELECT item_id, received_date AS d, qty_received AS q FROM cost_layers "
        f"UNION ALL SELECT l.item_id, {event_date} AS d, -a.qty FROM cost_allocations a "
        f"JOIN cost_layers l ON l.id = a.layer_id {joins}) WHERE d IS NOT NULL AND (? IS NULL OR item_id = ?) "
        "GROUP BY item_id, d), run AS (SELECT item_id, d, sum(q) OVER (PARTITION BY item_id ORDER BY d) r FROM ev) "
        "SELECT item_id, d, r FROM run WHERE r < 0 ORDER BY item_id, d", (item_id, item_id)).fetchall()


class ItemFilterTest(base._Base):
    def setUp(self):
        super().setUp()
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        self.items = [self.item("tire", f"TR-{n}") for n in range(1, 5)]

    def history(self, seed):
        rnd = random.Random(seed)
        sale_ids = []
        for _ in range(150):
            item, day = rnd.choice(self.items), rnd.choice(DAYS)
            kind = rnd.choice(("buy", "buy", "sell", "sell", "sell", "loss", "sret", "pret"))
            qty = rnd.randint(1, 4)
            try:
                if kind == "buy":
                    purchasing.post_invoice(self.con, self.admin, request_key=self.key("buy"), supplier_id=1,
                                            supplier_invoice_no=self.key("S"), invoice_date=day, received_date=day,
                                            lines=[PurchaseLine(item, qty + 2, rnd.choice((90000, 100000, 120000)), "2124")])
                elif kind == "sell":
                    # The guard is bypassed on purpose so histories with real shortfalls are compared too.
                    with unguarded():
                        sale_ids.append(sales.post_sale(
                            self.con, self.admin, request_key=self.key("sale"), customer_id=None,
                            lines=[SaleLineIn(item, qty, 200000)],
                            payments=[Payment("cash", 200000 * qty, received=200000 * qty)], sale_date=day).id)
                elif kind == "loss":
                    with mock.patch.object(inventory, "require_history"):
                        stock_adjustments.post_adjustment(self.con, self.admin, request_key=self.key("adj"),
                                                          adjust_date=day, reason="سبب وهمي",
                                                          lines=[AdjustLine(item, "loss", 1)])
                elif kind == "sret" and sale_ids:
                    sale = rnd.choice(sale_ids)
                    line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=? LIMIT 1", (sale,)).fetchone()[0]
                    sale_returns.post_return(self.con, self.admin, request_key=self.key("sr"), sale_id=sale,
                                             lines=[ReturnLineIn(line, 1, "sound")], reason="سبب وهمي", return_date=day)
                elif kind == "pret":
                    line = self.con.execute("SELECT id FROM purchase_lines ORDER BY random() LIMIT 1").fetchone()
                    if line:
                        with mock.patch.object(inventory, "require_history"):
                            purchase_returns.post_return(self.con, self.admin, request_key=self.key("pr"), supplier_id=1,
                                                         lines=[ReturnLine(line[0], 1)], reason="سبب وهمي", return_date=day)
            except Exception:  # noqa: BLE001 - a refused random operation just leaves the history as it was
                continue

    def test_filtered_and_shopwide_results_equal_the_original_query(self):
        shortfalls = 0
        for seed in range(6):
            self.history(seed)
            whole = _reference_negative_days(self.con)
            self.assertEqual(stock_asof._negative_days(self.con), whole)
            for item in self.items:
                expected = _reference_negative_days(self.con, item)
                self.assertEqual(stock_asof._negative_days(self.con, item), expected)
                shortfalls += bool(expected)
                for day in DAYS:
                    first = next(((d, r) for _i, d, r in expected if d >= day), None)
                    self.assertEqual(stock_asof.first_shortfall(self.con, item, day), first)
        self.assertGreater(shortfalls, 0, "the random histories must include real shortfalls")
        self.assertGreater(self.con.execute("SELECT count(*) FROM cost_allocations").fetchone()[0], 20)

    def steps(self, item):
        count = [0]

        def tick():
            count[0] += 1
            return 0
        self.con.set_progress_handler(tick, 1)
        stock_asof._negative_days(self.con, item)
        self.con.set_progress_handler(None, 1)
        return count[0]

    def test_work_for_one_item_does_not_grow_with_other_items_history(self):
        mine, other = self.items[:2]
        for n in range(2):
            purchasing.post_invoice(self.con, self.admin, request_key=self.key("buy"), supplier_id=1,
                                    supplier_invoice_no=self.key("S"), invoice_date="2026-11-01",
                                    lines=[PurchaseLine(other, 400, 100000, "2124")] if n else
                                    [PurchaseLine(mine, 10, 100000, "2124")])
        sell = lambda item, day: sales.post_sale(  # noqa: E731
            self.con, self.admin, request_key=self.key("sale"), customer_id=None, lines=[SaleLineIn(item, 1, 200000)],
            payments=[Payment("cash", 200000, received=200000)], sale_date=day)
        sell(mine, "2026-11-02")
        small = self.steps(mine)
        for n in range(150):
            sell(other, DAYS[n % 20 + 2])
        self.assertLess(self.steps(mine), small * 1.05)
