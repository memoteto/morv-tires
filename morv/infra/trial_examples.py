"""Seed only the dedicated licensed sample shop, never a production database."""
from datetime import date

from morv.core.sales_rules import Payment
from morv.infra import customers, items, paths, purchasing, sales, setup, suppliers
from morv.infra.db.connection import connection_gate, db_path, require_connection_write
from morv.infra.license_state import trial_data_dir
from morv.infra.purchasing import PurchaseLine
from morv.infra.sales import SaleLineIn


def seed(con, admin):
    from pathlib import Path

    if Path(db_path(con)).resolve() != (trial_data_dir() / paths.DB_FILE).resolve():
        raise ValueError("لا تُضاف بيانات وهمية إلى قاعدة بيانات المحل")
    if connection_gate(con) is None:
        raise ValueError("مساحة العرض تتطلب ترخيصًا")
    require_connection_write(con)
    if not setup.is_complete(con) or any(con.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
                                         for table in ("items", "customers", "suppliers", "sales", "purchase_invoices")):
        raise ValueError("مساحة العرض ليست جديدة وفارغة")
    customer = customers.create(con, admin, customers.Customer(None, "عميل تجريبي", "01000000011",
                                                                credit_limit=5000000))
    supplier = suppliers.create(con, admin, suppliers.Supplier(None, "مورد تجريبي", "01000000012"))
    tire = items.create(con, admin, items.Item(
        None, "tire", "DEMO-TR-01", "إطار تجريبي 205/55R16", brand="Michelin",
        price_retail=300000, min_qty=4, attrs={"size": "205/55R16", "li": "91", "si": "V",
                                            "cat": "ملاكي", "cons": "Radial"}))
    service = items.create(con, admin, items.Item(None, "service", "DEMO-SV-01", "خدمة تركيب تجريبية",
                                                   price_retail=15000))
    today = date.today()
    day = today.isoformat()
    purchasing.post_invoice(con, admin, request_key="trial-example-purchase-1", supplier_id=supplier.id,
                            supplier_invoice_no="DEMO-01", invoice_date=day,
                            lines=[PurchaseLine(tire.id, 12, 200000, f"01{(today.year - 1) % 100:02d}")])
    sales.post_sale(con, admin, request_key="trial-example-sale-1", customer_id=customer.id,
                    lines=[SaleLineIn(tire.id, 2, 300000), SaleLineIn(service.id, 1, 15000)],
                    payments=[Payment("cash", 615000, received=615000)], sale_date=day)
