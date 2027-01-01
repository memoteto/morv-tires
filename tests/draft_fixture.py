"""Shared fake shop for the draft UI tests: items with lots, a customer and signature helpers."""
import sqlite3
from datetime import date, timedelta
from unittest import mock

from morv.core.text import norm_ar
from morv.infra import customers, purchasing, suppliers, users
from morv.infra.db.bootstrap import open_main_db
from tests.test_ui_pos_customer_lookup import PosFixture

LEDGER_TABLES = ("sales", "sale_lines", "sale_payments", "purchase_invoices", "purchase_lines", "journal_entries",
                 "journal_lines", "stock_lots", "stock_movements", "cost_layers")
POSTED_SIGNATURE = (
    "SELECT number, customer_id, sale_date, subtotal, line_discount, invoice_discount, total, odometer, "
    "vehicle_plate, notes, tax_total FROM sales ORDER BY id",
    "SELECT sale_id, line_no, item_id, qty, unit_price, line_discount, invoice_share, net_total, tax_amount "
    "FROM sale_lines ORDER BY id",
    "SELECT sale_id, method, amount, received, reference FROM sale_payments ORDER BY id",
    "SELECT e.entry_date, e.source_type, e.source_id, l.account_code, l.debit, l.credit FROM journal_lines l "
    "JOIN journal_entries e ON e.id=l.entry_id ORDER BY l.id",
    "SELECT item_id, lot_id, kind, qty FROM stock_movements ORDER BY id",
    "SELECT id, qty_on_hand FROM stock_lots ORDER BY id",
    "SELECT qty, cost FROM cost_allocations ORDER BY id",
    "SELECT serial, start_date, end_date, terms, source FROM battery_warranties ORDER BY id",
)


PURCHASE_SIGNATURE = (
    "SELECT number, supplier_id, supplier_invoice_no, invoice_date, received_date, total, notes, freight_amount, "
    "freight_basis, invoice_discount, tax_total FROM purchase_invoices ORDER BY id",
    "SELECT invoice_id, line_no, item_id, dot, qty, unit_cost, line_total, line_discount, invoice_share, "
    "freight_share, net_total FROM purchase_lines ORDER BY id",
    "SELECT e.entry_date, e.source_type, e.source_id, l.account_code, l.debit, l.credit FROM journal_lines l "
    "JOIN journal_entries e ON e.id=l.entry_id ORDER BY l.id",
    "SELECT item_id, dot, received_date, qty_received, qty_on_hand, purchase_unit_cost FROM stock_lots ORDER BY id",
    "SELECT item_id, qty_received, cost_total, qty_remaining, cost_remaining FROM cost_layers ORDER BY id",
)


def purchase_signature(con) -> list:
    return [con.execute(sql).fetchall() for sql in PURCHASE_SIGNATURE]


def ledger_rows(con) -> dict:
    return {t: con.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in LEDGER_TABLES}


def posted_signature(con) -> list:
    return [con.execute(sql).fetchall() for sql in POSTED_SIGNATURE]


class ShopFixture(PosFixture):
    """A manager session, a cashier, three items (two tire lots), a supplier and a customer."""

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch("morv.ui.pos_page.ask_forgotten_old_battery", return_value="none"))
        self.guidance = self.enterContext(mock.patch("morv.ui.pos_page.show_guidance", return_value=False))
        self.enterContext(mock.patch("morv.ui.guidance_dialog.show_guidance", new=self.guidance))
        self.reviews = self.enterContext(mock.patch("morv.ui.draft_ui.show_review"))
        self.admin = self.session.user
        self.cashier = users.create_user(self.con, self.admin, "cash1", "كاشير", "Cash12345", "cashier")
        self.ids = {}
        for kind, code, name, retail, wholesale in (
                ("tire", "TR-D", "إطار مسودة 205/60R16", 150000, 140000),
                ("battery", "BT-D", "بطارية مسودة 70 أمبير", 200000, 190000),
                ("service", "SV-D", "خدمة مسودة", 25000, 25000)):
            self.ids[kind] = self.con.execute(
                "INSERT INTO items (kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
                "VALUES (?,?,?,?,?,?,?)", (kind, code, name, norm_ar(name), retail, wholesale, retail)).lastrowid
        supplier = suppliers.create(self.con, self.admin, suppliers.Supplier(None, "مورد مسودة", "01012345678"))
        self.supplier = supplier
        for key, lines in (("draft-buy-1", [purchasing.PurchaseLine(self.ids["tire"], 2, 80000, "2424"),
                                            purchasing.PurchaseLine(self.ids["battery"], 3, 120000)]),
                           ("draft-buy-2", [purchasing.PurchaseLine(self.ids["tire"], 3, 90000, "2324")])):
            purchasing.post_invoice(self.con, self.admin, request_key=key, supplier_id=supplier.id,
                                    supplier_invoice_no=key, invoice_date="2026-11-01", lines=lines)
        self.customer_id = self.con.execute(
            "INSERT INTO customers (name, name_norm, mobile, credit_limit) VALUES ('عميل مسودة','عميل مسودة',"
            "'01011112222',500000)").lastrowid

    def customer_row(self):
        return customers.get_search_row(self.con, self.customer_id)

    def add(self, page, kind, qty, price=None, disc=None):
        name = self.con.execute("SELECT name FROM items WHERE id=?", (self.ids[kind],)).fetchone()[0]
        row = page._add_row(self.ids[kind], kind, name, qty=qty)
        if price is not None:
            row["price_edit"].setText(price)
        if disc is not None:
            row["disc_edit"].setText(disc)
        return row

    def fill_rich(self, page):
        """A full invoice: customer, tier, split rows, warranty, discounts, old battery, split payment."""
        page._pick_customer(self.customer_row())
        page._set_tier("wholesale")
        self.add(page, "tire", 3, disc="50.00")
        self.add(page, "battery", 1, price="1900.00")
        battery = next(r for r in page._rows if r["kind"] == "battery")
        today = date.today()
        page.set_row_warranty(battery, [{"serial": "SN-DRAFT-1", "start": today.isoformat(),
                                         "end": (today + timedelta(days=365)).isoformat(), "terms": "ضمان وهمي",
                                         "source": "manual"}])
        self.add(page, "service", 2)
        page.invoice_disc.setText("20.00")
        old = page.add_old_row("battery")
        old.description.setText("بطارية قديمة وهمية")
        old.unit_value.setText("300.00")
        tire = page.add_old_row("tire")
        tire.qty.setText("2")
        tire.unit_value.setText("50.00")
        page.split_btn.setChecked(True)
        page.pay2_method.setCurrentIndex(page.pay2_method.findData("card"))
        page.pay1_amount.setText("1000.00")
        page.pay2_ref.setText("REF-DRAFT-9")
        page.pay1_received.setText("1500.00")
        page.note.setText("ملاحظة وهمية")
        page.odometer.setText("84500")
        page.plate.setText("ABC123")
        page.extra_toggle.setChecked(True)
        self.app.processEvents()

    def clone_db(self, name="clone.db"):
        path = self.tmp / name
        dest = sqlite3.connect(path)
        self.con.backup(dest)
        dest.close()
        con = open_main_db(path)
        self.addCleanup(con.close)
        return con


class PurchaseFixture(ShopFixture):
    """The same shop seen from the purchases screen."""

    def purchases_page(self, session=None):
        from morv.ui.purchases_page import PurchasesPage
        from morv.ui.widgets import dispose
        page = PurchasesPage(session or self.session)
        self.addCleanup(dispose, page, self.app)
        page.resize(1366, 768)
        page.show()
        page.open_form()
        self.app.processEvents()
        return page

    def fill_purchase(self, form, *, paid=True):
        form._pick_supplier(self.supplier.id, self.supplier.name, self.supplier.mobile)
        form.inv_no.setText("SUP-INV-77")
        form.notes.setText("ملاحظة شراء وهمية")
        form.ship.setText("100.00")
        form.freight_basis.setCurrentIndex(form.freight_basis.findData("value"))
        form.disc_edit.setText("10.00")
        for kind, qty, cost, dot, disc in (("tire", 4, "850.00", "2525", "5"), ("battery", 2, "1250.00", "", "")):
            name = self.con.execute("SELECT name FROM items WHERE id=?", (self.ids[kind],)).fetchone()[0]
            form._add_row(self.ids[kind], kind, name)
            row = form._rows[-1]
            row["qty_spin"].setValue(qty)
            row["cost_edit"].setText(cost)
            row["dot_edit"].setText(dot)
            if disc:
                row["disc_unit_btn"].setChecked(True)
                row["disc_edit"].setText(disc)
        if paid:
            form.paid.setText("500.00")
        form.extra_toggle.setChecked(True)
        self.app.processEvents()
