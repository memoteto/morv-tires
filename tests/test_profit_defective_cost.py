"""The sales profit report charges the carried cost of defective units sold, so it ties to the ledger."""
from morv.core.sales_rules import Payment
from morv.infra import defective_disposals as dd
from morv.infra import income_statement, inventory, profit_report, sale_returns, sales
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn
from tests.defective_helpers import Stage1Base

COST_CODES = ("5110", "5120", "5170")
MONTH = ("2026-11-01", "2026-11-30")
DAYS = ("2026-11-10", "2026-11-12", "2026-11-15", "2026-11-20")


class DefectiveSaleProfitTest(Stage1Base):
    nrv_price = 95000                  # W = 100000 over 4 x 120000, so one unit releases 25000 of 1490
    carried = 95000                    # what 1430 carries for the returned unit

    def setUp(self):
        super().setUp()
        if self.nrv_price:
            self.writedown([self.layers[0]], self.nrv_price)
        sale, line = self.sell(1, "sale-pdc-0001", "2026-11-10")
        self.defect(sale, line, 1, "ret-pdc-0001")
        seg = self.con.execute("SELECT id FROM defective_stock").fetchone()[0]
        dd.classify(self.con, self.admin, request_key="cls-pdc-0001", segment_ids=[seg], status="cosmetic",
                    disposal_date="2026-11-15", reason="فحص", reference="فحص-1")
        self.customer = self.con.execute("INSERT INTO customers (name, name_norm, mobile, credit_limit) "
                                         "VALUES ('عميل وهمي','عميل وهمي','01000000002', 0) RETURNING id").fetchone()[0]
        self.dsale = sales.post_sale(
            self.con, self.admin, request_key="dsale-pdc-0001", customer_id=self.customer, sale_date="2026-11-15",
            lines=[SaleLineIn(self.tire, 1, 80000, defective=((seg, 1),))],
            payments=[Payment("cash", 80000, received=80000)])
        self.dline = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (self.dsale.id,)).fetchone()[0]

    def return_defective_sale(self):
        sale_returns.post_return(self.con, self.admin, request_key="ret-pdc-0002", sale_id=self.dsale.id,
                                 lines=[ReturnLineIn(self.dline, 1, "defective")], reason="سبب وهمي",
                                 refund_method="cash", return_date="2026-11-20")

    def ledger_cost(self, start, end):
        lines = income_statement.build(self.con, start, end).cost_of_sales
        return sum(x.amount for x in lines if x.code in COST_CODES)

    def report_cost(self, start, end, group):
        return sum(f.net_cost for f in profit_report.collect(self.con, start, end, group).values())

    def assert_report_ties_to_ledger(self):
        for start, end in [MONTH, *[(d, d) for d in DAYS]]:
            for group, _label in profit_report.CHOICES:
                with self.subTest(start=start, end=end, group=group):
                    self.assertEqual(self.report_cost(start, end, group), self.ledger_cost(start, end))

    def test_defective_sale_is_charged_the_cost_it_took_out_of_1430(self):
        figures = profit_report.collect(self.con, "2026-11-15", "2026-11-15", "item")[("TR-1", "TR-1")]
        self.assertEqual((figures.sales, figures.net_cost, figures.profit),
                         (80000, self.carried, 80000 - self.carried))

    def test_every_day_and_grouping_ties_to_the_ledger_after_the_defective_sale(self):
        self.assert_report_ties_to_ledger()

    def test_returning_the_defective_sale_keeps_the_report_on_the_ledger(self):
        self.return_defective_sale()
        self.assert_report_ties_to_ledger()
        month = profit_report.collect(self.con, *MONTH, "item")[("TR-1", "TR-1")]
        self.assertEqual(month.net_cost, 0)                       # sold, returned, resold, returned: no net cost
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_sale_of_defective_units_by_customer_is_charged_to_that_customer(self):
        costs = {k: f.net_cost for k, f in profit_report.collect(self.con, *MONTH, "customer").items()}
        self.assertEqual(costs[self.customer], self.carried)


class DefectiveSaleWithoutWritedownTest(DefectiveSaleProfitTest):
    nrv_price = None
    carried = 120000
