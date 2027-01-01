"""Per-invoice profitability of trade-in sales: the new item's own margin beside the old item's fate."""
import sqlite3
from dataclasses import dataclass
from itertools import groupby

from morv.core import money
from morv.core.old_goods import deal_breakeven
from morv.core.sales_rules import PAYMENT_ACCOUNT
from morv.infra import inventory, quantity_corrections, tax_settings


@dataclass(frozen=True)
class DealRow:
    sale_id: int
    number: str
    sale_date: str
    customer: str
    new_revenue: int
    new_cost: int
    received_value: int
    cash_paid: int
    net_collected: int                        # cash_paid net of any refund posted against this invoice by `end`
    remaining_value: int
    realized_old_profit: int
    # Both None together: nothing left in stock to judge against, or no loss exists - never shown as zero.
    compensation_before_tax: int | None        # the breakeven sale price itself: book value plus the open loss
    compensation_with_tax: int | None          # the same price with VAT added on top, at the rate in force today

    @property
    def new_profit(self) -> int:
        return self.new_revenue - self.new_cost

    @property
    def deal_profit(self) -> int:
        return self.new_profit + self.realized_old_profit


def _new_item_figures(con: sqlite3.Connection, sale_ids: tuple[int, ...], end: str) -> dict[int, tuple[int, int]]:
    """(revenue, cost) per sale_id, net of tax and of any return or correction dated on or before `end`."""
    if not sale_ids:
        return {}
    marks = ",".join("?" * len(sale_ids))
    revenue: dict[int, int] = dict.fromkeys(sale_ids, 0)
    cost: dict[int, int] = dict.fromkeys(sale_ids, 0)
    for sid, net in con.execute(
            f"SELECT sl.sale_id, sum(sl.net_total - sl.tax_amount) FROM sale_lines sl "
            f"WHERE sl.sale_id IN ({marks}) GROUP BY sl.sale_id", sale_ids):
        revenue[sid] += net
    released = (" - coalesce((SELECT sum(a.writedown_released) FROM cost_allocations a WHERE a.issue_id = si.id), 0)"
                if inventory.has_release(con) else "")
    for sid, c in con.execute(
            f"SELECT si.source_id, sum(si.cost_total{released}) FROM stock_issues si "
            f"WHERE si.source_type='sale' AND si.source_id IN ({marks}) GROUP BY si.source_id", sale_ids):
        cost[sid] += c
    if inventory.has_column(con, "defective_disposal_lines", "sale_line_id"):
        for sid, c in con.execute(
                f"SELECT sl.sale_id, sum(dl.carried) FROM defective_disposal_lines dl "
                f"JOIN sale_lines sl ON sl.id = dl.sale_line_id WHERE sl.sale_id IN ({marks}) GROUP BY sl.sale_id",
                sale_ids):
            cost[sid] += c
    if quantity_corrections.available(con):
        # Same signed pattern as profit_report.collect: an increase correction (or a reversed decrease) adds qty
        # and cost; cut off at `end` so a later correction never changes a report already read for this date.
        for sid, c in con.execute(
                f"SELECT sl.sale_id, sum(jl.debit - jl.credit) FROM quantity_corrections c "
                "JOIN journal_lines jl ON jl.entry_id = c.journal_entry_id AND jl.account_code = c.cogs_account "
                f"JOIN sale_lines sl ON sl.id = c.sale_line_id WHERE sl.sale_id IN ({marks}) AND c.posting_date <= ? "
                "GROUP BY sl.sale_id", (*sale_ids, end)):
            cost[sid] += c
    returned_release = (" - rl.writedown_released" if inventory.has_column(con, "sale_return_lines", "writedown_released")
                        else "")
    for sid, value, c in con.execute(
            f"SELECT sl.sale_id, sum(rl.value - rl.tax_amount), sum(rl.cost{returned_release}) "
            "FROM sale_return_lines rl JOIN sale_returns r ON r.id = rl.return_id "
            f"JOIN sale_lines sl ON sl.id = rl.sale_line_id WHERE sl.sale_id IN ({marks}) AND r.return_date <= ? "
            "GROUP BY sl.sale_id", (*sale_ids, end)):
        revenue[sid] -= value
        cost[sid] -= c
    return {sid: (revenue[sid], cost[sid]) for sid in sale_ids}


def _old_goods_figures(con: sqlite3.Connection, sale_ids: tuple[int, ...],
                       end: str) -> dict[int, tuple[int, int, int, int]]:
    """(received value, remaining book value, realized profit, remaining qty) per sale_id, as of `end`."""
    if not sale_ids:
        return {}
    marks = ",".join("?" * len(sale_ids))
    received: dict[int, int] = dict.fromkeys(sale_ids, 0)
    remaining: dict[int, int] = dict.fromkeys(sale_ids, 0)
    remaining_qty: dict[int, int] = dict.fromkeys(sale_ids, 0)
    realized: dict[int, int] = dict.fromkeys(sale_ids, 0)
    trade_ins = con.execute(
        f"SELECT id, sale_id, qty, value FROM sale_trade_ins WHERE sale_id IN ({marks})", sale_ids).fetchall()
    for _tid, sid, _qty, value in trade_ins:
        received[sid] += value
    # A physical hand-back (handling='item') empties the row from the shelf entirely as of its own return date;
    # it never partially applies, and sale_returns.py refuses it once any unit of the row was already sold.
    given_back = {tid for tid, in con.execute(
        f"SELECT t.id FROM sale_trade_ins t JOIN sale_return_trade_ins r ON r.sale_id = t.sale_id "
        f"JOIN sale_returns sr ON sr.id = r.return_id WHERE t.sale_id IN ({marks}) AND r.handling='item' "
        "AND sr.return_date <= ?", (*sale_ids, end))}
    tid_sale = {tid: sid for tid, sid, _qty, _value in trade_ins}
    sold_cost: dict[int, int] = {}
    sold_qty: dict[int, int] = {}
    # Resale documents touching at least one of our invoices' trade-ins, not reversed as of `end`.
    doc_ids = [r[0] for r in con.execute(
        f"SELECT DISTINCT g.id FROM old_goods_sale_lines l JOIN old_goods_sales g ON g.id = l.sale_id "
        "JOIN sale_trade_ins t ON t.id = l.trade_in_id "
        f"WHERE t.sale_id IN ({marks}) AND g.sale_date <= ? AND NOT EXISTS ("
        "SELECT 1 FROM old_goods_sale_reversals v WHERE v.sale_id = g.id AND v.reversal_date <= ?)",
        (*sale_ids, end, end))]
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
                if tid not in tid_sale:            # belongs to an invoice outside this report's own set
                    continue
                sold_cost[tid] = sold_cost.get(tid, 0) + cost
                sold_qty[tid] = sold_qty.get(tid, 0) + qty
                realized[tid_sale[tid]] += net - cost
    for tid, sid, qty, value in trade_ins:
        if tid in given_back:
            continue
        remaining[sid] += value - sold_cost.get(tid, 0)
        remaining_qty[sid] += qty - sold_qty.get(tid, 0)
    return {sid: (received[sid], remaining[sid], realized[sid], remaining_qty[sid]) for sid in sale_ids}


def _cash_figures(con: sqlite3.Connection, sale_ids: tuple[int, ...], end: str) -> dict[int, tuple[int, int]]:
    """(paid at the sale, paid net of any refund posted against it by `end`, whichever channel it used)."""
    if not sale_ids:
        return {}
    marks = ",".join("?" * len(sale_ids))
    paid: dict[int, int] = dict.fromkeys(sale_ids, 0)
    for sid, amount in con.execute(
            f"SELECT sale_id, sum(amount) FROM sale_payments WHERE sale_id IN ({marks}) GROUP BY sale_id",
            sale_ids):
        paid[sid] = amount
    net: dict[int, int] = dict(paid)
    # A return's own journal entry credits whichever payment/receivable account the refund or settlement reduced;
    # summing those credits on the same codes sale_payments itself uses keeps this consistent with `paid` above.
    codes = tuple(set(PAYMENT_ACCOUNT.values()))
    code_marks = ",".join("?" * len(codes))
    for sid, amount in con.execute(
            f"SELECT r.sale_id, sum(jl.credit) FROM sale_returns r "
            f"JOIN journal_lines jl ON jl.entry_id = r.journal_entry_id AND jl.account_code IN ({code_marks}) "
            f"WHERE r.sale_id IN ({marks}) AND r.return_date <= ? GROUP BY r.sale_id",
            (*codes, *sale_ids, end)):
        net[sid] -= amount
    return {sid: (paid[sid], net[sid]) for sid in sale_ids}


def collect(con: sqlite3.Connection, start: str, end: str) -> list[DealRow]:
    """One row per trade-in invoice in [start, end], as the books stood on `end`."""
    sales = con.execute(
        "SELECT DISTINCT s.id, s.number, s.sale_date, coalesce(c.name, 'بيع بلا عميل') FROM sales s "
        "JOIN sale_trade_ins t ON t.sale_id = s.id LEFT JOIN customers c ON c.id = s.customer_id "
        "WHERE s.sale_date BETWEEN ? AND ? ORDER BY s.sale_date, s.id", (start, end)).fetchall()
    sale_ids = tuple(s[0] for s in sales)
    new_figures = _new_item_figures(con, sale_ids, end)
    old_figures = _old_goods_figures(con, sale_ids, end)
    cash_figures = _cash_figures(con, sale_ids, end)
    rate_bp = tax_settings.load(con).rate_bp
    rows = []
    for sid, number, sale_date, customer in sales:
        revenue, new_cost = new_figures[sid]
        received, remaining, realized, remaining_qty = old_figures[sid]
        paid, net_collected = cash_figures[sid]
        new_profit = revenue - new_cost
        before_tax, with_tax = deal_breakeven(remaining, remaining_qty, new_profit, realized, rate_bp)
        rows.append(DealRow(sid, number, sale_date, customer, revenue, new_cost, received, paid,
                            net_collected, remaining, realized, before_tax, with_tax))
    return rows
