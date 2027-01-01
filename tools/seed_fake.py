"""Fake data for testing and performance runs. Never for a real database."""
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

FIRST = ["أحمد", "محمد", "محمود", "مصطفى", "إبراهيم", "خالد", "سامي", "ياسين", "عمر", "حسن", "منصور", "طارق"]
LAST = ["علي", "حسين", "عبد الله", "سالم", "إسماعيل", "فتحي", "رمضان", "الشرقاوي", "عبد الرحمن", "السيد"]
BRANDS = ["Michelin", "Continental", "Hankook", "Bridgestone", "Yokohama", "Pirelli", "Dunlop", "Lassa"]
BAT_BRANDS = ["ACDelco", "Varta", "Bosch", "Amaron", "Exide"]
SIZES = ["175/70R13", "185/65R15", "195/65R15", "205/55R16", "215/60R16", "225/45R17", "235/55R18", "7.50R16"]


def seed(con, by, n_customers=3000, n_items=1500, n_suppliers=200, rng=None) -> None:
    from morv.infra import customers, items, suppliers
    from morv.infra.customers import Customer, Vehicle
    from morv.infra.items import Item
    from morv.infra.suppliers import Supplier
    rng = rng or random.Random(7)
    if customers.count(con):
        raise SystemExit("القاعدة فيها عملاء؛ لا تُزرع بيانات وهمية فوق بيانات حقيقية")
    # One transaction per create, as in real use; disk sync is off because the data is fake
    con.execute("PRAGMA synchronous=OFF")
    try:
        for i in range(n_customers):
            name = f"{rng.choice(FIRST)} {rng.choice(FIRST)} {rng.choice(LAST)}"
            v = [Vehicle(rng.choice(["تويوتا", "هيونداي", "كيا", "نيسان"]), "موديل", 2015 + i % 10,
                         f"{rng.choice('أبجدهوزحطي')} {rng.choice('أبجدهوزحطي')} {rng.choice('أبجدهوزحطي')} {1000 + i}",
                         rng.choice(SIZES))] if i % 2 == 0 else []
            customers.create(con, by, Customer(None, name, f"01{i:09d}"[:11], price_level=rng.choice(["retail", "retail", "wholesale"]),
                                               vehicles=v))
        for i in range(n_suppliers):
            suppliers.create(con, by, Supplier(None, f"مورد {rng.choice(LAST)} {i}", f"015{i:08d}"[:11]))
        for i in range(n_items):
            r = i % 10
            if r < 7:
                size = rng.choice(SIZES)
                brand = rng.choice(BRANDS)
                items.create(con, by, Item(None, "tire", f"TR-{i:05d}", f"إطار {brand} M{i % 40} {size}", f"622{i:010d}",
                                           brand, f"M{i % 40}", rng.randint(2500, 9000) * 100, 0, 0, 4, "", True,
                                           {"size": size, "li": str(rng.randint(82, 104)), "si": rng.choice(["H", "T", "V"]),
                                            "cat": "ملاكي", "cons": "Radial"}))
            elif r < 9:
                ah = rng.choice(["45", "55", "60", "70", "75", "100"])
                items.create(con, by, Item(None, "battery", f"BT-{i:05d}", f"بطارية {rng.choice(BAT_BRANDS)} {ah} أمبير",
                                           f"623{i:010d}", rng.choice(BAT_BRANDS), "", rng.randint(2000, 6000) * 100, 0, 0, 3, "", True,
                                           {"volt": "12V", "ah": ah, "cca": "600", "tech": "EFB", "box": "L3", "pol": "الموجب يمين", "dims": "278×175×190"}))
            else:
                items.create(con, by, Item(None, "service", f"SV-{i:05d}", f"خدمة رقم {i}", price_retail=rng.randint(30, 300) * 100))
    finally:
        con.execute("PRAGMA synchronous=FULL")


def seed_activity(con, by, n_items: int, n_sales: int, seed_value: int = 11) -> list[int]:
    """Seed items, one purchase per 50 items and cash sales on an empty fake database; returns item ids."""
    import random as _random
    from datetime import date, timedelta
    from morv.core.sales_rules import Payment
    from morv.infra import purchasing, sales
    from morv.infra.purchasing import PurchaseLine
    from morv.infra.sales import SaleLineIn
    if con.execute("SELECT 1 FROM items LIMIT 1").fetchone() or con.execute("SELECT 1 FROM sales LIMIT 1").fetchone():
        raise SystemExit("القاعدة فيها أصناف أو مبيعات؛ لا تُزرع بيانات وهمية فوق بيانات حقيقية")
    rng = _random.Random(seed_value)
    con.execute("PRAGMA synchronous=OFF")
    try:
        supplier = con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد','مورد','01000000001') "
                               "RETURNING id").fetchone()[0]
        ids = [con.execute("INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
                           "VALUES ('tire',?,?,?,?,?,?) RETURNING id",
                           (f"T{i:05d}", f"إطار {i}", f"t{i}", 200000, 180000, 160000)).fetchone()[0]
               for i in range(n_items)]
        for n, chunk in enumerate(range(0, n_items, 50)):
            lines = [PurchaseLine(i, 100000, 100000, f"{rng.randint(1, 51):02d}{rng.randint(21, 25)}")
                     for i in ids[chunk:chunk + 50]]
            purchasing.post_invoice(con, by, request_key=f"seed-buy-{n:06d}", supplier_id=supplier,
                                    supplier_invoice_no=f"S{n:06d}", invoice_date="2026-01-01", lines=lines)
        for n in range(n_sales):
            day = (date(2026, 1, 1) + timedelta(days=rng.randint(1, 330))).isoformat()
            picked = {rng.choice(ids): None for _ in range(rng.randint(1, 3))}
            lines = [SaleLineIn(i, rng.randint(1, 4), 200000) for i in picked]
            total = sum(x.qty * x.unit_price for x in lines)
            sales.post_sale(con, by, request_key=f"seed-sale-{n:08d}", customer_id=None, lines=lines,
                            payments=[Payment("cash", total, received=total)], sale_date=day)
    finally:
        con.execute("PRAGMA synchronous=FULL")
    return ids


# Tables whose rows mean the shop is in real use; the seeded tables themselves count too.
REAL_DATA_TABLES = ("users", "items", "customers", "suppliers", "sales", "purchase_invoices", "journal_entries")


def shop_holds_data(con) -> list[str]:
    """Names of the tables in this shop that already hold rows."""
    return [t for t in REAL_DATA_TABLES if con.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone()]


def main(argv: list[str] | None = None) -> int:
    import os
    from morv.infra import users
    from morv.infra.db.bootstrap import open_main_db
    args = list(sys.argv[1:] if argv is None else argv)
    throwaway = "--throwaway" in args or os.environ.get("MORV_SEED_THROWAWAY") == "1"
    numbers = [int(a) for a in args if a != "--throwaway"]
    con = open_main_db()
    try:
        held = shop_holds_data(con)
        if held and not throwaway:
            raise SystemExit("هذا المحل فيه بيانات (" + "، ".join(held) + ")؛ لا تُزرع بيانات وهمية فوقها. "
                             "لمجلد مؤقت فقط: أضف --throwaway أو MORV_SEED_THROWAWAY=1")
        by = users.list_users(con)[0] if users.count_users(con) else None
        seed(con, by, *numbers)
    finally:
        con.close()
    print("تم")
    return 0


if __name__ == "__main__":
    sys.exit(main())
