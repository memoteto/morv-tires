"""Per-invoice sales profitability, with the old item's fate beside invoices that took one in."""
import sqlite3
from collections import Counter
from dataclasses import dataclass
from itertools import groupby

from morv.core import money
from morv.core.old_goods import deal_breakeven
from morv.core.sales_rules import PAYMENT_ACCOUNT
from morv.infra import profit_report, tax_settings


# One date-range subquery instead of an id list: a long period must not hit SQLite's variable limit.
_IN_RANGE = "(SELECT id FROM sales WHERE sale_date BETWEEN ? AND ?)"
# Accounts that hold money: a credit or instalment share of an invoice is a receivable, not cash taken.
_MONEY_METHODS = tuple(m for m in PAYMENT_ACCOUNT if m not in ("credit", "installment"))
_MONEY_ACCOUNTS = tuple(PAYMENT_ACCOUNT[m] for m in _MONEY_METHODS)
EXCHANGE_CHOICES = (("all", "الكل"), ("with", "باستبدال"), ("without", "بدون استبدال"))


@dataclass(frozen=True)
class DealRow:
    sale_id: int
    number: str
    sale_date: str
    customer: str
    has_trade_in: bool
    revenue: int
    cost: int
    received_value: int
    collected_at_sale: int                    # money methods only; never credit, instalments or later receipts
    refunded: int                             # money paid back by this invoice's returns up to `end`
    remaining_value: int
    realized_old_profit: int
    # Both None together: nothing left in stock to judge against, or no loss exists - never shown as zero.
    compensation_before_tax: int | None        # the breakeven sale price itself: book value plus the open loss
    compensation_with_tax: int | None          # the same price with VAT added on top, at the rate in force today

    @property
    def items_profit(self) -> int:
        return self.revenue - self.cost

    @property
    def invoice_profit(self) -> int:
        return self.items_profit + self.realized_old_profit


def _old_goods_figures(con: sqlite3.Connection, start: str,
                       end: str) -> dict[int, tuple[int, int, int, int]]:
    """(received value, remaining book value, realized profit, remaining qty) per trade-in invoice."""
    trade_ins = con.execute(
        f"SELECT id, sale_id, qty, value FROM sale_trade_ins WHERE sale_id IN {_IN_RANGE}", (start, end)).fetchall()
    received: Counter = Counter()
    remaining: Counter = Counter()
    remaining_qty: Counter = Counter()
    realized: Counter = Counter()
    for _tid, sid, _qty, value in trade_ins:
        received[sid] += value
    # A physical hand-back (handling='item') empties the row from the shelf entirely as of its own return date;
    # it never partially applies, and sale_returns.py refuses it once any unit of the row was already sold.
    given_back = {tid for tid, in con.execute(
        f"SELECT t.id FROM sale_trade_ins t JOIN sale_return_trade_ins r ON r.sale_id = t.sale_id "
        f"JOIN sale_returns sr ON sr.id = r.return_id WHERE t.sale_id IN {_IN_RANGE} AND r.handling='item' "
        "AND sr.return_date <= ?", (start, end, end))}
    tid_sale = {tid: sid for tid, sid, _qty, _value in trade_ins}
    sold_cost: dict[int, int] = {}
    sold_qty: dict[int, int] = {}
    # Resale documents touching at least one of our invoices' trade-ins, not reversed as of `end`.
    doc_ids = [r[0] for r in con.execute(
        f"SELECT DISTINCT g.id FROM old_goods_sale_lines l JOIN old_goods_sales g ON g.id = l.sale_id "
        "JOIN sale_trade_ins t ON t.id = l.trade_in_id "
        f"WHERE t.sale_id IN {_IN_RANGE} AND g.sale_date <= ? AND NOT EXISTS ("
        "SELECT 1 FROM old_goods_sale_reversals v WHERE v.sale_id = g.id AND v.reversal_date <= ?)",
        (start, end, end, end))]
    if doc_ids:
        doc_marks = ",".join("?" * len(doc_ids))
        # Every line of each implicated document, whichever invoice its own trade-in came from - not only the
        # lines whose invoice happens to fall in `sale_ids`. A document's net total already accounts once for
        # its own tax-inclusive or tax-exclusive entry (old_goods.sell computes it via sale_amounts); each
        # line's share of that net is money.allocate's exact, remainder-distributed split by the line's own
        # price, so the shares always sum to exactly the document's net_total - no re-deducting tax and no
        # drift. Dropping an out-of-range invoice's line before this split would hand its share to whichever
        # line stayed visible, inflating that invoice's profit - so every line is pulled in first, and only
        # the ones that belong to our own invoices are kept afterward.
        all_lines = con.execute(
            f"SELECT g.id, l.id, l.trade_in_id, l.qty, l.price, l.cost, g.net_total "
            "FROM old_goods_sale_lines l JOIN old_goods_sales g ON g.id = l.sale_id "
            f"WHERE g.id IN ({doc_marks}) ORDER BY g.id, l.id", doc_ids).fetchall()
        for _doc_id, doc_lines in groupby(all_lines, key=lambda r: r[0]):
            doc_lines = list(doc_lines)
            net_total = doc_lines[0][6]
            shares = money.allocate([r[4] for r in doc_lines], net_total)
            for (_g, _l, tid, qty, _price, cost, _net_total), net in zip(doc_lines, shares, strict=True):
                if tid not in tid_sale:            # belongs to an invoice outside this report's own range
                    continue
                sold_cost[tid] = sold_cost.get(tid, 0) + cost
                sold_qty[tid] = sold_qty.get(tid, 0) + qty
                realized[tid_sale[tid]] += net - cost
    for tid, sid, qty, value in trade_ins:
        if tid in given_back:
            continue
        remaining[sid] += value - sold_cost.get(tid, 0)
        remaining_qty[sid] += qty - sold_qty.get(tid, 0)
    return {sid: (received[sid], remaining[sid], realized[sid], remaining_qty[sid]) for sid in received}


def _cash_figures(con: sqlite3.Connection, start: str, end: str) -> tuple[dict[int, int], dict[int, int]]:
    """(money taken at the sale, money paid back by its returns up to `end`) per sale_id."""
    methods = ",".join("?" * len(_MONEY_METHODS))
    collected = dict(con.execute(
        f"SELECT sale_id, sum(amount) FROM sale_payments WHERE method IN ({methods}) AND sale_id IN {_IN_RANGE} "
        "GROUP BY sale_id", (*_MONEY_METHODS, start, end)))
    # A return's own entry credits the money account it paid from; a receivable credit is not money paid back.
    accounts = ",".join("?" * len(_MONEY_ACCOUNTS))
    refunded = dict(con.execute(
        f"SELECT r.sale_id, sum(jl.credit) FROM sale_returns r "
        f"JOIN journal_lines jl ON jl.entry_id = r.journal_entry_id AND jl.account_code IN ({accounts}) "
        f"WHERE r.sale_id IN {_IN_RANGE} AND r.return_date <= ? GROUP BY r.sale_id",
        (*_MONEY_ACCOUNTS, start, end, end)))
    return collected, refunded


def collect(con: sqlite3.Connection, start: str, end: str, exchange: str = "all") -> list[DealRow]:
    """One row per sale invoice dated in [start, end], as the books stood on `end`."""
    sales = con.execute(
        "SELECT s.id, s.number, s.sale_date, coalesce(c.name, ?) FROM sales s "
        "LEFT JOIN customers c ON c.id = s.customer_id WHERE s.sale_date BETWEEN ? AND ? "
        "ORDER BY s.sale_date, s.id", (profit_report.NO_CUSTOMER, start, end)).fetchall()
    # The item report's own engine keyed by invoice; no event of an invoice in range can predate `start`.
    figures = profit_report.collect(con, start, end, "invoice")
    old_figures = _old_goods_figures(con, start, end)
    collected, refunded = _cash_figures(con, start, end)
    rate_bp = tax_settings.load(con).rate_bp
    rows = []
    for sid, number, sale_date, customer in sales:
        has_trade_in = sid in old_figures
        if exchange != "all" and has_trade_in != (exchange == "with"):
            continue
        f = figures.get(sid) or profit_report.Figures()
        received, remaining, realized, remaining_qty = old_figures.get(sid, (0, 0, 0, 0))
        before_tax, with_tax = deal_breakeven(remaining, remaining_qty, f.profit, realized, rate_bp)
        rows.append(DealRow(sid, number, sale_date, customer, has_trade_in, f.net_sales, f.net_cost, received,
                            collected.get(sid, 0), refunded.get(sid, 0), remaining, realized, before_tax, with_tax))
    return rows
