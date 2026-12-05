"""Benchmark report builders on fake data: median and P95 timings with SQL time split from Python."""
import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

START, END = "2026-01-01", "2026-12-31"
SCENARIOS = {
    "sales_profit": lambda r, c: r.sales_profit(c, START, END),
    "sales_profit_brand": lambda r, c: r.sales_profit(c, START, END, "brand"),
    "sales_profit_kind": lambda r, c: r.sales_profit(c, START, END, "kind"),
    "sales_profit_size": lambda r, c: r.sales_profit(c, START, END, "size"),
    "sales_profit_customer": lambda r, c: r.sales_profit(c, START, END, "customer"),
    "sales_profit_compare": lambda r, c: r.sales_profit(c, START, END, "item", True),
    "sales_profit_customer_compare": lambda r, c: r.sales_profit(c, START, END, "customer", True),
    "installment_expected": lambda r, c: r.installment_expected(c, START, END),
    "installment_efficiency": lambda r, c: r.installment_efficiency(c, "2026-11-01", "2026-11-30"),
    "installment_late": lambda r, c: r.installment_late(c, "2026-12-05"),
    "installment_interest": lambda r, c: r.installment_interest(c, "2026-12-05"),
    "purchases": lambda r, c: r.purchases(c, START, END),
    "purchases_item": lambda r, c: r.purchases(c, START, END, "item"),
    "purchases_brand": lambda r, c: r.purchases(c, START, END, "brand"),
    "purchases_compare": lambda r, c: r.purchases(c, "2026-07-01", "2026-12-31", "item", True),
    "purchase_returns": lambda r, c: r.purchase_returns(c, START, END),
    "supplier_performance": lambda r, c: r.supplier_performance(c, START, END),
    "top_items": lambda r, c: r.top_items(c, START, END),
    "daily_sales": lambda r, c: r.daily_sales(c, START, END),
    "stock_valuation": lambda r, c: r.stock_valuation(c, END),
    "slow_moving": lambda r, c: r.slow_moving(c, END, "30"),
    "slow_moving_past": lambda r, c: r.slow_moving(c, "2026-11-30", "30"),
    "stock_valuation_past": lambda r, c: r.stock_valuation(c, "2026-11-30"),
    "returns": lambda r, c: r.returns(c, START, END),
    "journal": lambda r, c: r.journal(c, START, END),
    "cash_flow": lambda r, c: r.cash_flow(c, START, END),
    "cash_flow_month": lambda r, c: r.cash_flow(c, "2026-06-01", "2026-06-30"),
    "balance_sheet": lambda r, c: r.balance_sheet(c, END),
    "balance_sheet_past": lambda r, c: r.balance_sheet(c, "2026-06-30"),
    "deposit_balances": lambda r, c: r.deposit_balances(c, END),
    "deposit_balances_past": lambda r, c: r.deposit_balances(c, "2026-06-30"),
    "bank_reconciliations": lambda r, c: r.bank_reconciliations(c, "all", "2000-01-01", END),
    "bank_reconciliations_one": lambda r, c: r.bank_reconciliations(c, "1210", "2000-01-01", END),
    "partner_distributions": lambda r, c: r.partner_distributions(c, START, END),
    "partner_distributions_month": lambda r, c: r.partner_distributions(c, "2026-01-01", "2026-01-31"),
    "reorder_level": lambda r, c: r.reorder_level(c),
    "dot_ages": lambda r, c: r.dot_ages(c, END),
    "dot_ages_past": lambda r, c: r.dot_ages(c, "2026-11-30"),
    "inventory_turnover": lambda r, c: r.inventory_turnover(c, START, END),
    "inventory_turnover_month": lambda r, c: r.inventory_turnover(c, "2026-06-01", "2026-06-30"),
    "count_variances": lambda r, c: r.count_variances(c, START, END),
    "count_variances_month": lambda r, c: r.count_variances(c, "2026-06-01", "2026-06-30"),
}


def seed_adjustments(con, admin, count):
    """Seed fake count gains, a fifth reversed, and minimums above stock on a quarter of the items."""
    from datetime import date, timedelta
    from morv.infra import stock_adjustments as sa
    con.execute("UPDATE items SET min_qty = coalesce((SELECT sum(qty_on_hand) FROM stock_lots WHERE item_id = items.id), 0) + 3 "
                "WHERE id % 4 = 0 AND kind IN ('tire', 'battery')")
    lots = con.execute("SELECT item_id, min(id) FROM stock_lots GROUP BY item_id ORDER BY item_id").fetchall()
    first, posted = date(2026, 1, 1), []
    for i in range(count):
        item, lot = lots[i % len(lots)]
        day = (first + timedelta(days=i % 330)).isoformat()
        posted.append(sa.post_adjustment(con, admin, request_key=f"bench-sa-{i:07d}", adjust_date=day, reason="جرد وهمي",
                                         lines=[sa.AdjustLine(item, "gain", 1 + i % 3, source_lot_id=lot)]).id)
    for i, adj_id in enumerate(posted[::5]):
        try:
            sa.reverse_adjustment(con, admin, request_key=f"bench-sar-{i:07d}", adjustment_id=adj_id, reason="عكس وهمي")
        except sa.StockAdjustError:
            pass


def seed_installments(con, count):
    """Insert synthetic contracts directly: a third paid on time, a third late, a third partly paid."""
    from datetime import date, timedelta
    sales = [r[0] for r in con.execute("SELECT id FROM sales ORDER BY id LIMIT ?", (count,))]
    entries = [r[0] for r in con.execute("SELECT id FROM journal_entries ORDER BY id DESC")]
    for n in range(50):
        con.execute("INSERT INTO customers (name, name_norm, mobile, credit_limit) VALUES (?, ?, ?, 0)",
                    (f"عميل تقسيط {n}", f"عميل تقسيط {n}", f"0100000{n:04d}"))
    customers = [r[0] for r in con.execute("SELECT id FROM customers ORDER BY id")]
    used = 0
    for i, sale_id in enumerate(sales):
        start = date(2026, 1, 10) + timedelta(days=i % 200)
        amount = 9000 + i % 997                     # distinct schedules, as real contracts have
        cur = con.execute(
            "INSERT INTO installment_contracts (number, request_key, payload_hash, sale_id, customer_id, contract_date, cash_price, "
            "down, financed, rate_bp, markup, months, instalments_total, contract_total, first_due, national_id) "
            "VALUES (?, ?, 'x', ?, ?, ?, 100000, 0, 100000, 2400, ?, 12, ?, ?, ?, '29001011201234')",
            (f"BN-{i:07d}", f"bench-ic-{i:07d}", sale_id, customers[i % len(customers)], start.isoformat(),
             12 * amount - 100000, 12 * amount, 12 * amount, (start + timedelta(days=30)).isoformat()))
        cid, kind = cur.lastrowid, i % 3
        for no in range(1, 13):
            due = (start + timedelta(days=30 * no)).isoformat()
            row = con.execute("INSERT INTO installment_rows (contract_id, no, due_date, principal, markup, amount, balance_after) "
                              "VALUES (?, ?, ?, 8333, ?, ?, 0) RETURNING id", (cid, no, due, amount - 8333, amount)).fetchone()[0]
            paid = amount if kind == 0 and due <= "2026-12-05" else amount if kind == 1 and no <= 2 else 4000 if kind == 2 and no == 1 else 0
            if paid and used < len(entries):
                pay = con.execute(
                    "INSERT INTO installment_payments (number, request_key, payload_hash, contract_id, payment_date, method, amount, "
                    "journal_entry_id) VALUES (?, ?, 'x', ?, ?, 'cash', ?, ?) RETURNING id",
                    (f"BP-{i:07d}-{no}", f"bench-ip-{i:07d}-{no}", cid, min(due, "2026-12-05"), paid, entries[used])).fetchone()[0]
                used += 1
                con.execute("INSERT INTO installment_payment_lines (payment_id, row_id, amount) VALUES (?, ?, ?)", (pay, row, paid))
    con.commit()


def seed_purchases(con, admin, count):
    """Post `count` invoices over 50 suppliers and the seeded items, and return one unit from every tenth."""
    from datetime import date, timedelta
    from morv.infra import purchase_returns, purchasing
    from morv.infra.purchase_returns import ReturnLine
    from morv.infra.purchasing import PurchaseLine
    suppliers = [con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES (?, ?, ?) RETURNING id",
                             (f"مورد قياس {n}", f"مورد قياس {n}", f"0111{n:07d}")).fetchone()[0] for n in range(50)]
    items = [r[0] for r in con.execute("SELECT id FROM items ORDER BY id")]
    con.execute("PRAGMA synchronous=OFF")
    for i in range(count):
        day = (date(2026, 1, 2) + timedelta(days=i % 330)).isoformat()
        lines = [PurchaseLine(items[(i * 7 + k) % len(items)], 5, 90000 + (i % 40) * 500, "2325") for k in range(2)]
        inv = purchasing.post_invoice(con, admin, request_key=f"bench-buy-{i:07d}", supplier_id=suppliers[i % 50],
                                      supplier_invoice_no=f"B{i:07d}", invoice_date=day, lines=lines)
        if i % 10 == 0:
            line = con.execute("SELECT id FROM purchase_lines WHERE invoice_id = ? ORDER BY id", (inv.id,)).fetchone()[0]
            purchase_returns.post_return(con, admin, request_key=f"bench-ret-{i:07d}", supplier_id=suppliers[i % 50],
                                         lines=[ReturnLine(line, 1)], reason="عيب تصنيع", return_date=day)


def seed_documents(con, admin, count):
    """Seed `count` fake deposits, reconciliations and distributions each, for volume measurements."""
    from datetime import date, timedelta
    from morv.infra import customer_deposits, ledger, profit, treasury
    from morv.infra.db.connection import transaction
    customers = [r[0] for r in con.execute("SELECT id FROM customers ORDER BY id LIMIT 200")]
    if not customers:
        for n in range(200):
            customers.append(con.execute("INSERT INTO customers (name, name_norm, mobile, credit_limit) VALUES (?,?,?,0) "
                                         "RETURNING id", (f"عميل {n}", f"عميل {n}", f"0100{n:07d}")).fetchone()[0])
    first = date(2026, 1, 1)
    for i in range(count):
        customer_deposits.post_document(con, admin, request_key=f"bench-dep-{i:07d}", customer_id=customers[i % 200],
                                        kind="deposit", amount=10_000 + i % 90 * 1_000, method="cash",
                                        doc_date=(first + timedelta(days=i % 330)).isoformat())
    start, accounts = date(2000, 1, 1), ("1210", "1220", "1230")
    rows = []
    for i in range(count):            # rows written directly: a frozen balance is only a stored value to this report
        day, account = (start + timedelta(days=i // 3)).isoformat(), accounts[i % 3]
        program = 100_000 + i * 7
        diff = i % 5
        rows.append((i + 1, f"BR-{day[:4]}-{i + 1:06d}", f"bench-br-{i:07d}", "x", "reconciliation", account, day,
                     program + diff, program, diff, "فرق وهمي" if diff else None, None))
    con.executemany("INSERT INTO bank_reconciliations (id, number, request_key, payload_hash, kind, account_code, "
                    "statement_date, statement_balance, program_balance, difference, memo, reference) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    a, b = (treasury.add_partner(con, admin, n) for n in ("أحمد", "بهاء"))
    sets = profit.set_shares(con, admin, request_key="bench-shares-01", effective_from="2026-01-01",
                             shares=[(a.id, 6000), (b.id, 4000)], memo="حصص وهمية")
    share_set = getattr(sets, "id", None) or con.execute("SELECT max(id) FROM profit_share_sets").fetchone()[0]
    originals = []
    for i in range(count):
        day = (first + timedelta(days=i % 330)).isoformat()
        amount, reserve = 10_000 + i % 40 * 500, (1_000 if i % 4 == 0 else 0)
        mirrored = i >= count * 4 // 5 and originals           # the last fifth reverse earlier ones, once each
        source = originals.pop(0) if mirrored else None
        new_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM profit_distributions").fetchone()[0]
        parts = ((amount * 6 // 10), amount - amount * 6 // 10)
        if source:
            amount, reserve, parts = source[1], source[2], source[3]
        lines = [("3200", amount + reserve, 0)] + ([("3250", 0, reserve)] if reserve else []) \
            + [("3301", 0, parts[0]), ("3302", 0, parts[1])]
        if source:
            lines = [(acc, c, d) for acc, d, c in lines]
        with transaction(con):
            entry = ledger.post_entry(con, admin, day, "profit_distribution", new_id, "توزيع وهمي", lines)
            con.execute("INSERT INTO profit_distributions (id, number, request_key, payload_hash, kind, from_date, "
                        "through_date, period_net, reserve_bp, reserve_amount, amount, share_set_id, reverses_id, memo, "
                        "journal_entry_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (new_id, f"PD-{day[:4]}-{new_id:06d}", f"bench-pd-{i:07d}", "x",
                         "reversal" if source else "distribution", day, day, 2_000_000, 0, reserve, amount,
                         None if source else share_set, source[0] if source else None, "وهمي", entry))
            if not source:
                con.executemany("INSERT INTO profit_distribution_lines (distribution_id, partner_id, share_bp, amount) "
                                "VALUES (?,?,?,?)", [(new_id, a.id, 6000, parts[0]), (new_id, b.id, 4000, parts[1])])
                originals.append((new_id, amount, reserve, parts))


class _Clock:
    def __init__(self):
        self.sql = 0.0


class _Cursor:
    """Counts the time spent stepping a cursor, since rows are produced lazily."""

    def __init__(self, cursor, clock):
        self._c, self._k = cursor, clock

    def _timed(self, fn, *args):
        t = time.perf_counter()
        try:
            return fn(*args)
        finally:
            self._k.sql += time.perf_counter() - t

    def __iter__(self):
        it = iter(self._c)
        while True:
            t = time.perf_counter()
            try:
                row = next(it)
            except StopIteration:
                self._k.sql += time.perf_counter() - t
                return
            self._k.sql += time.perf_counter() - t
            yield row

    def fetchone(self):
        return self._timed(self._c.fetchone)

    def fetchall(self):
        return self._timed(self._c.fetchall)

    def __getattr__(self, name):
        return getattr(self._c, name)


class _Timed:
    """Connection proxy that accumulates SQL execution time into a clock."""

    def __init__(self, con, clock):
        self._con, self._k = con, clock

    def execute(self, *args):
        t = time.perf_counter()
        cur = self._con.execute(*args)
        self._k.sql += time.perf_counter() - t
        return _Cursor(cur, self._k)

    def __getattr__(self, name):
        return getattr(self._con, name)


def p95(values):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))]


def measure(con, name, repeat):
    from morv.infra import reports
    totals, sqls, rows = [], [], 0
    for _ in range(repeat):
        clock = _Clock()
        t = time.perf_counter()
        rows = len(SCENARIOS[name](reports, _Timed(con, clock)).rows)
        totals.append((time.perf_counter() - t) * 1000)
        sqls.append(clock.sql * 1000)
    return {"rows": rows, "total_median_ms": round(statistics.median(totals), 1), "total_p95_ms": round(p95(totals), 1),
            "sql_median_ms": round(statistics.median(sqls), 1)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--items", type=int, default=1000)
    ap.add_argument("--sales", type=int, default=10000)
    ap.add_argument("--documents", type=int, default=0, help="fake deposits, reconciliations and distributions each")
    ap.add_argument("--adjustments", type=int, default=0, help="fake count adjustments")
    ap.add_argument("--installments", type=int, default=0, help="synthetic installment contracts")
    ap.add_argument("--purchases", type=int, default=0, help="fake supplier invoices, a tenth with a return")
    ap.add_argument("--repeat", type=int, default=5)
    ap.add_argument("--only", nargs="*", default=list(SCENARIOS))
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    from tools.seed_fake import seed_activity
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["MORV_DATA_DIR"] = tmp
        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        con = open_main_db(Path(tmp) / "bench.db")
        try:
            admin = users.create_user(con, None, "admin", "المدير", "Admin12345", "manager")
            seed_activity(con, admin, args.items, args.sales)
            if args.adjustments:
                seed_adjustments(con, admin, args.adjustments)
            if args.purchases:
                seed_purchases(con, admin, args.purchases)
            if args.installments:
                seed_installments(con, args.installments)
            if args.documents:
                seed_documents(con, admin, args.documents)
            result = {"items": args.items, "sales": args.sales, "repeat": args.repeat,
                      "reports": {n: measure(con, n, args.repeat) for n in args.only}}
        finally:
            con.close()
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
