"""Fake defective-stock data (pending, cosmetic, safety, impaired, repaired, reversed) for demo and audit."""
from datetime import date, timedelta

from morv.core.sales_rules import Payment
from morv.infra import defective_disposals as dd
from morv.infra import inventory_writedowns as nw
from morv.infra import purchasing, sale_returns, sales, settings
from morv.infra.inventory_writedowns import LineIn
from morv.infra.purchasing import PurchaseLine
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn


def _day(offset: int) -> str:
    return (date.today() - timedelta(days=offset)).isoformat()


def seed_defective(con, admin) -> dict:
    """Create segments through the real engines; returns the segment ids by role."""
    settings.put(con, "inventory.nrv_enabled", "1")
    sup = con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES "
                      "('مورد إطارات وهمي','مورد إطارات وهمي','01000000077') RETURNING id").fetchone()[0]
    ids: dict[str, list] = {}
    plan = (("DEF-1", "إطار معيب تجريبي ١", (("2024", 4), ("2124", 3))), ("DEF-2", "إطار معيب تجريبي ٢", (("3023", 3),)),
            ("DEF-3", "إطار معيب تجريبي ٣", (("1224", 2),)))
    for n, (code, name, lots) in enumerate(plan):
        item = con.execute("INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
                           "VALUES ('tire', ?, ?, ?, 200000, 180000, 160000) RETURNING id",
                           (code, name, name)).fetchone()[0]
        for k, (dot, qty) in enumerate(lots):
            purchasing.post_invoice(con, admin, request_key=f"demo-def-buy-{n}{k}", supplier_id=sup,
                                    supplier_invoice_no=f"DEMO-DEF-{n}{k}", invoice_date=_day(30),
                                    lines=[PurchaseLine(item, qty, 120000 + 5000 * k, dot)])
            layer = con.execute("SELECT max(id) FROM cost_layers").fetchone()[0]
            if k == 0:
                d = nw.prepare(con, admin, request_key=f"demo-def-nw-{n}", valuation_date=_day(20),
                               reason="هبوط السوق", basis="عروض وهمية", lines=[LineIn(layer, 95000, 0)])
                nw.approve(con, admin, writedown_id=d.id)
            sale = sales.post_sale(con, admin, request_key=f"demo-def-sale-{n}{k}", customer_id=None,
                                   lines=[SaleLineIn(item, qty, 200000)], sale_date=_day(15),
                                   payments=[Payment("cash", 200000 * qty, received=200000 * qty)])
            line = con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
            sale_returns.post_return(con, admin, request_key=f"demo-def-ret-{n}{k}", sale_id=sale.id,
                                     lines=[ReturnLineIn(line, qty, "defective")], reason="عيب مصنعي وهمي",
                                     refund_method="cash", return_date=_day(10))
    segs = [r[0] for r in con.execute("SELECT id FROM defective_stock ORDER BY id")]

    def classify(seg, status, key):
        dd.classify(con, admin, request_key=key, segment_ids=[seg], status=status, disposal_date=_day(6),
                    reason="فحص فني وهمي", reference=f"فحص-{key[-3:]}")

    classify(segs[0], "cosmetic", "demo-def-cls-001")
    classify(segs[1], "safety", "demo-def-cls-002")
    classify(segs[2], "cosmetic", "demo-def-cls-003")
    classify(segs[3], "cosmetic", "demo-def-cls-004")                 # reclassified below through reversal
    wrong = con.execute("SELECT max(id) FROM defective_disposals").fetchone()[0]
    dd.reverse(con, admin, request_key="demo-def-rev-001", disposal_id=wrong, reverse_date=_day(5), reason="خطأ فحص")
    dd.impair(con, admin, request_key="demo-def-imp-001", lines=[dd.SegmentIn(segs[0], 20000)],
              disposal_date=_day(4), reason="تلف إضافي وهمي", reference="تقييم-1")
    dd.repair(con, admin, request_key="demo-def-rep-001", lines=[dd.RepairIn(segs[2], 1, 90000)],
              disposal_date=_day(3), reason="إصلاح خارجي وهمي", reference="عرض سعر-1")
    ids["all"] = segs
    return ids
