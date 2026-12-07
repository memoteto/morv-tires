"""Measure supplier price history queries on synthetic data (never real customer data)."""
import argparse
import statistics
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path

from morv.core.rfq import QuoteTerms, RequestLine, encode
from morv.infra import rfq, rfq_prices, users
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import migrate

SUPPLIERS, ITEMS, LOTS, PER_INVOICE = 50, 500, 10, 10


def seed(con, admin, total):
    today = date.today()
    sup = [con.execute("INSERT INTO suppliers(name,name_norm,mobile) VALUES(?,?,?)",
                       (f"Supplier {i}", f"supplier {i}", f"010{i:08d}")).lastrowid for i in range(SUPPLIERS)]
    items = [con.execute(
        "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
        "VALUES('tire',?,?,?,1,1,1)", (f"C{i}", f"Tire model {i}", f"tire model {i}")).lastrowid
        for i in range(ITEMS)]
    quote_lines = total // 2
    requests = max(1, quote_lines // (SUPPLIERS * LOTS))
    terms = encode(QuoteTerms(price_mode="exclusive"))
    con.execute("PRAGMA foreign_keys=OFF")
    n = 0
    for r in range(requests):
        saved = rfq.save_request(con, admin, request_key=f"bench-request-{r:06d}", issued=today.isoformat(),
                                 expires=(today + timedelta(days=30)).isoformat(),
                                 lines=(RequestLine("a", items[r % ITEMS], 4),), supplier_ids=tuple(sup))
        line = con.execute("SELECT id FROM rfq_lines WHERE revision_id=?", (saved.revision_id,)).fetchone()[0]
        for s in sup:
            qid = con.execute(
                "INSERT INTO supplier_quote_revisions(rfq_revision_id,supplier_id,revision_no,request_key,"
                "payload_hash,supplier_reference,issued_on,expires_on,terms_json,reason,state,sealed,user_id) "
                "VALUES(?,?,1,?,'h','R',?,?,?,'','offered',0,?)",
                (saved.revision_id, s, f"bench-quote-{r:06d}-{s}",
                 (today - timedelta(days=n % 900)).isoformat(), (today + timedelta(days=30)).isoformat(),
                 terms, admin.id)).lastrowid
            con.executemany(
                "INSERT INTO supplier_quote_lines(quote_revision_id,rfq_revision_id,request_line_id,line_no,lot_key,"
                "offered_item_id,available_qty,unit_price,data_json,item_snapshot) VALUES(?,?,?,?,?,?,4,?,'{}','{}')",
                [(qid, saved.revision_id, line, k + 1, f"lot{k}", items[(n + k) % ITEMS], 1000 + (n + k) % 997)
                 for k in range(LOTS)])
            con.execute("UPDATE supplier_quote_revisions SET sealed=1 WHERE id=?", (qid,))
            n += LOTS
    invoices = (total - n) // PER_INVOICE
    for i in range(invoices):
        day = (today - timedelta(days=i % 900)).isoformat()
        inv = i + 1
        # This isolated benchmark uses synthetic history without ledger/stock rows.
        con.execute("INSERT INTO financial_document_shapes(kind,document_id,line_count,payment_count) "
                    "VALUES ('purchase',?,?,0)", (inv, PER_INVOICE))
        con.execute(
            "INSERT INTO purchase_invoices(id,number,request_key,payload_hash,supplier_id,supplier_invoice_no,"
            "invoice_date,received_date,total,journal_entry_id) VALUES(?,?,?,'h',?,?,?,?,?,?)",
            (inv, f"B-{i}", f"bench-invoice-{i:08d}", sup[i % SUPPLIERS], f"S{i}", day, day,
             PER_INVOICE * 1000, i + 1))
        con.executemany(
            "INSERT INTO purchase_lines(invoice_id,line_no,item_id,qty,unit_cost,line_total,net_total) "
            "VALUES(?,?,?,2,500,1000,1000)",
            [(inv, k + 1, items[(i + k) % ITEMS]) for k in range(PER_INVOICE)])
        con.execute("UPDATE financial_document_shapes SET sealed=1 WHERE kind='purchase' AND document_id=?", (inv,))
    con.execute("PRAGMA foreign_keys=ON")
    return sup, items, n + invoices * PER_INVOICE


def timed(fn, repeat=5):
    samples = []
    for _ in range(repeat):
        start = time.perf_counter()
        rows = fn()
        samples.append((time.perf_counter() - start) * 1000)
    return len(rows), statistics.median(samples), max(samples)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("total", type=int)
    total = parser.parse_args().total
    with tempfile.TemporaryDirectory() as folder:
        con = open_db(Path(folder) / "bench.db", create=True)
        migrate(con)
        admin = users.create_user(con, None, "admin", "Admin", "Admin12345", "manager")
        sup, items, made = seed(con, admin, total)
        quote_count, invoice_count = (con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                                      for t in ("supplier_quote_lines", "purchase_lines"))
        print(f"lines: quote={quote_count} invoice={invoice_count}")
        today = date.today()
        cases = {
            "first page": {}, "item filter": {"item_id": items[7]}, "supplier filter": {"supplier_id": sup[3]},
            "item+supplier": {"item_id": items[7], "supplier_id": sup[3]},
            "last 30 days": {"start": (today - timedelta(days=30)).isoformat()},
            "text filter": {"item_text": "model 42"}, "text no match": {"item_text": "zzz"},
            "quote only": {"source": "quote"}, "invoice only": {"source": "invoice"},
            "deep offset 5000": {"offset": 5000}, "deep offset 20000": {"offset": 20000}}
        for name, args in cases.items():
            rows, median, worst = timed(lambda args=args: rfq_prices.history(con, admin, limit=100, **args))
            print(f"{name:20s} rows={rows:4d} median={median:8.1f} ms max={worst:8.1f} ms")
        con.close()


if __name__ == "__main__":
    main()
