"""Quick item card reader: attributes, lots with DOT, tier prices, last deals, cost visibility, read-only."""
import os
import shutil
import tempfile
import unittest
from dataclasses import fields as dataclass_fields
from pathlib import Path

from morv.core.sales_rules import Payment
from morv.infra import item_quick, lot_prices, purchasing, sale_returns, sales, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.purchasing import PurchaseLine
from morv.infra.sales import SaleLineIn

WRITE_TABLES = ("sales", "sale_lines", "sale_payments", "sale_returns", "purchase_invoices", "purchase_lines",
                "stock_lots", "stock_movements", "cost_layers", "cost_allocations", "stock_issues",
                "journal_entries", "journal_lines", "stock_lot_prices", "items", "item_attrs", "audit_log")


class ItemQuickTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "q.db")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.sup_a = self.supplier("مورد ألف", "01000000001")
        self.sup_b = self.supplier("مورد باء", "01000000002")
        self.cust = self.con.execute("INSERT INTO customers (name, name_norm, mobile, credit_limit) "
                                     "VALUES ('عميل وهمي','عميل وهمي','01000000011',0) RETURNING id").fetchone()[0]
        self.tire = self.item("tire", "TR-Q", "إطار وهمي", 150000, 140000, 130000,
                              size="205/55R16", brand_country="اليابان", origin="تايلاند", brand="برند")
        self.battery = self.item("battery", "BT-Q", "بطارية وهمية", 200000, 190000, 180000, ah="70")
        self.accessory = self.item("accessory", "AC-Q", "إكسسوار وهمي", 5000, 4500, 4000)
        self.service = self.item("service", "SV-Q", "خدمة وهمية", 25000, 25000, 25000)
        self.n = 0

    def supplier(self, name, mobile):
        return self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES (?,?,?) RETURNING id",
                                (name, name, mobile)).fetchone()[0]

    def item(self, kind, code, name, retail, wholesale, super_price, **attrs):
        brand = attrs.pop("brand", "")
        item_id = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, brand, price_retail, price_wholesale, price_super) "
            "VALUES (?,?,?,?,?,?,?,?) RETURNING id",
            (kind, code, name, name, brand, retail, wholesale, super_price)).fetchone()[0]
        for key, value in attrs.items():
            self.con.execute("INSERT INTO item_attrs (item_id, field_key, value) VALUES (?,?,?)",
                             (item_id, key, value))
        return item_id

    def buy(self, supplier, item_id, qty, cost, dot=None, day="2026-11-01"):
        self.n += 1
        purchasing.post_invoice(self.con, self.admin, request_key=f"quick-buy-{self.n:04d}", supplier_id=supplier,
                                supplier_invoice_no=f"INV-{self.n}", invoice_date=day,
                                lines=[PurchaseLine(item_id, qty, cost, dot)])

    def sell(self, item_id, qty, price, day, customer=None):
        self.n += 1
        return sales.post_sale(self.con, self.admin, request_key=f"quick-sale-{self.n:04d}", customer_id=customer,
                               lines=[SaleLineIn(item_id, qty, price)], sale_date=day,
                               payments=[Payment("cash", qty * price, received=qty * price)])

    def load(self, item_id, cost=True, customer=True):
        return item_quick.load(self.con, item_id, show_cost=cost, show_customer=customer)

    def snapshot(self):
        return {t: self.con.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in WRITE_TABLES}

    def test_tire_shows_size_brand_countries_stock_and_lots_with_dot(self):
        self.buy(self.sup_a, self.tire, 4, 80000, "2424")
        self.buy(self.sup_b, self.tire, 3, 90000, "2324", day="2026-11-05")
        self.sell(self.tire, 2, 150000, "2026-11-10")
        card = self.load(self.tire)
        self.assertEqual((card.kind, card.spec, card.brand, card.brand_country, card.origin),
                         ("tire", "205/55R16", "برند", "اليابان", "تايلاند"))
        self.assertEqual(card.on_hand, 5)
        # The same physical order the stock screens use: oldest DOT first.
        self.assertEqual([(lot.dot, lot.qty_on_hand) for lot in card.lots], [("2324", 1), ("2424", 4)])
        self.assertEqual(sum(lot.qty_on_hand for lot in card.lots), card.on_hand)
        self.assertTrue(all(lot.ref_no for lot in card.lots))

    def test_depleted_lots_are_left_out(self):
        self.buy(self.sup_a, self.tire, 1, 80000, "2424")
        self.buy(self.sup_a, self.tire, 2, 90000, "2524")
        self.sell(self.tire, 1, 150000, "2026-11-10")
        card = self.load(self.tire)
        self.assertEqual([lot.dot for lot in card.lots], ["2524"])

    def test_battery_shows_amperage_and_lots_without_dot(self):
        self.buy(self.sup_a, self.battery, 2, 120000)
        self.buy(self.sup_a, self.battery, 3, 125000, day="2026-11-03")
        card = self.load(self.battery)
        self.assertEqual((card.spec, card.on_hand), ("70 أمبير", 5))
        self.assertEqual([(lot.dot, lot.qty_on_hand) for lot in card.lots], [(None, 2), (None, 3)])

    def test_accessory_and_service(self):
        self.buy(self.sup_a, self.accessory, 10, 2000)
        accessory = self.load(self.accessory)
        self.assertEqual((accessory.spec, accessory.on_hand, len(accessory.lots)), ("", 10, 1))
        service = self.load(self.service)
        self.assertEqual((service.on_hand, service.lots, service.last_purchase), (None, (), None))

    def test_tier_prices_follow_the_enabled_tiers_and_batch_overrides(self):
        self.buy(self.sup_a, self.tire, 2, 80000, "2424")
        self.buy(self.sup_a, self.tire, 2, 90000, "2524")
        card = self.load(self.tire)
        self.assertEqual(card.tier_prices, {"retail": 150000, "wholesale": 140000, "super": 130000})
        self.assertTrue(all(lot.own_prices is None for lot in card.lots))
        lot_id = self.con.execute("SELECT id FROM stock_lots WHERE dot = '2524'").fetchone()[0]
        lot_prices.set_prices(self.con, self.admin, lot_id, 155000, None, None)
        card = self.load(self.tire)
        own = {lot.dot: lot.own_prices for lot in card.lots}
        self.assertIsNone(own["2424"])
        self.assertEqual(own["2524"], {"retail": 155000, "wholesale": 140000, "super": 130000})
        self.assertEqual(card.tier_prices["retail"], 150000)

    def test_only_a_manager_sees_every_tier_and_anyone_else_only_the_tier_in_force(self):
        from morv.infra import users
        cashier = users.create_user(self.con, self.admin, "cash9", "كاشير", "Cash12345", "cashier")
        self.assertEqual(item_quick.visible_tiers(self.con, self.admin, "retail"), ("retail", "wholesale", "super"))
        self.assertEqual(item_quick.visible_tiers(self.con, cashier, "wholesale"), ("wholesale",))
        self.assertEqual(item_quick.visible_tiers(self.con, cashier, "unknown"), ("retail",))
        self.assertEqual(item_quick.visible_tiers(self.con, cashier), ("retail",))
        self.buy(self.sup_a, self.tire, 2, 80000, "2424")
        lot_id = self.con.execute("SELECT id FROM stock_lots WHERE dot = '2424'").fetchone()[0]
        lot_prices.set_prices(self.con, self.admin, lot_id, 155000, 141000, 131000)
        card = item_quick.load(self.con, self.tire, show_cost=False, show_customer=False, tiers=("wholesale",))
        self.assertEqual(card.tier_prices, {"wholesale": 140000})
        self.assertEqual([lot.own_prices for lot in card.lots], [{"wholesale": 141000}])

    def test_last_purchase_is_the_price_purchasing_uses_and_names_its_tax_basis(self):
        from morv.infra import purchasing, settings
        self.buy(self.sup_a, self.tire, 2, 80000, "2424")
        plain = self.load(self.tire).last_purchase
        self.assertEqual((plain.unit_cost, plain.basis), (80000, ""))
        settings.put(self.con, "tax.enabled", "1")
        for inclusive, expected in ((True, "شامل الضريبة"), (False, "قبل الضريبة")):
            self.n += 1
            purchasing.post_invoice(
                self.con, self.admin, request_key=f"quick-vat-{self.n:04d}", supplier_id=self.sup_a,
                supplier_invoice_no=f"VAT-{self.n}", invoice_date="2026-11-02", prices_tax_inclusive=inclusive,
                lines=[PurchaseLine(self.tire, 1, 114000, "2424", input_tax_rate=1400, input_tax_deductible=True)])
            last = self.load(self.tire).last_purchase
            self.assertEqual((last.unit_cost, last.basis), (114000, expected))
            self.assertEqual(last.unit_cost, purchasing.last_cost(self.con, self.tire))

    def test_last_sale_is_the_latest_posted_sale_and_returns_do_not_count(self):
        self.buy(self.sup_a, self.tire, 10, 80000, "2424")
        self.assertIsNone(self.load(self.tire).last_sale)
        self.sell(self.tire, 1, 150000, "2026-11-10", self.cust)
        later = self.sell(self.tire, 2, 148000, "2026-11-12")
        card = self.load(self.tire)
        self.assertEqual((card.last_sale.number, card.last_sale.date, card.last_sale.qty, card.last_sale.unit_price,
                          card.last_sale.customer), (later.number, "2026-11-12", 2, 148000, "عميل نقدي"))
        line_id = self.con.execute("SELECT sl.id FROM sale_lines sl JOIN sales s ON s.id = sl.sale_id "
                                   "WHERE s.number = ?", (later.number,)).fetchone()[0]
        sale_returns.post_return(self.con, self.admin, request_key="quick-return-1", sale_id=later.id,
                                 lines=[sale_returns.ReturnLineIn(line_id, 2)], reason="مرتجع وهمي",
                                 return_date="2026-11-20")
        after = self.load(self.tire).last_sale
        self.assertEqual((after.number, after.date), (later.number, "2026-11-12"))

    def test_last_sale_names_its_tax_basis_only_when_the_line_carries_tax(self):
        self.buy(self.sup_a, self.tire, 10, 80000, "2424")
        self.sell(self.tire, 1, 150000, "2026-11-10")
        sale = self.load(self.tire).last_sale
        taxed = self.con.execute("SELECT tax_rate FROM sale_lines ORDER BY id DESC LIMIT 1").fetchone()[0]
        inclusive = self.con.execute("SELECT prices_tax_inclusive FROM sales ORDER BY id DESC LIMIT 1").fetchone()[0]
        expected = "" if not taxed else ("شامل الضريبة" if inclusive else "قبل الضريبة")
        self.assertEqual(sale.basis, expected)

    def test_last_sale_customer_name_is_withheld_when_not_allowed(self):
        self.buy(self.sup_a, self.tire, 3, 80000, "2424")
        self.sell(self.tire, 1, 150000, "2026-11-10", self.cust)
        self.assertEqual(self.load(self.tire).last_sale.customer, "عميل وهمي")
        hidden = self.load(self.tire, customer=False).last_sale
        self.assertIsNone(hidden.customer)
        self.assertEqual((hidden.date, hidden.qty, hidden.unit_price), ("2026-11-10", 1, 150000))

    def test_last_purchase_has_supplier_date_and_price_matching_the_central_last_cost(self):
        self.buy(self.sup_a, self.tire, 4, 80000, "2424", day="2026-11-01")
        self.buy(self.sup_b, self.tire, 3, 90000, "2324", day="2026-11-05")
        last = self.load(self.tire).last_purchase
        self.assertEqual((last.supplier, last.date, last.qty, last.unit_cost), ("مورد باء", "2026-11-05", 3, 90000))
        self.assertEqual(last.unit_cost, purchasing.last_cost(self.con, self.tire))

    def test_without_cost_right_no_cost_figure_or_supplier_is_returned(self):
        self.buy(self.sup_a, self.tire, 4, 80000, "2424")
        self.sell(self.tire, 1, 150000, "2026-11-10")
        card = self.load(self.tire, cost=False)
        self.assertFalse(card.cost_visible)
        self.assertIsNone(card.last_purchase)
        self.assertTrue(all(lot.unit_cost is None for lot in card.lots))
        text = repr(card)
        for secret in ("80000", "مورد ألف"):
            self.assertNotIn(secret, text)
        shown = self.load(self.tire)
        self.assertTrue(shown.cost_visible)
        self.assertEqual([lot.unit_cost for lot in shown.lots], [80000])

    def test_loading_changes_no_rows_in_stock_accounting_or_item_tables(self):
        self.buy(self.sup_a, self.tire, 4, 80000, "2424")
        self.buy(self.sup_b, self.battery, 2, 120000)
        self.sell(self.tire, 1, 150000, "2026-11-10", self.cust)
        before = self.snapshot()
        for item_id in (self.tire, self.battery, self.accessory, self.service):
            self.load(item_id)
            self.load(item_id, cost=False, customer=False)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.con.in_transaction)

    def test_cost_fields_are_declared_optional(self):
        # A cost-free card must be representable: every cost-bearing field accepts None.
        annotations = {f.name: str(f.type) for f in dataclass_fields(item_quick.QuickLot)}
        self.assertIn("None", annotations["unit_cost"])
        self.assertIn("None", {f.name: str(f.type) for f in dataclass_fields(item_quick.QuickItem)}["last_purchase"])


if __name__ == "__main__":
    unittest.main()
