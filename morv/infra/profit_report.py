"""Sales profit per item, brand, kind, size or customer from sales, returns and FIFO issues."""
import sqlite3
from collections import Counter

from morv.core import item_kinds
from morv.infra import inventory, quantity_corrections

CHOICES = (("item", "حسب الصنف"), ("brand", "حسب الماركة"), ("kind", "حسب النوع"), ("size", "حسب المقاس"),
           ("customer", "حسب العميل"))
LEAD = {"item": ("الكود", "الصنف"), "brand": ("الماركة",), "kind": ("النوع",), "size": ("المقاس",), "customer": ("العميل",)}
KIND_TEXT = item_kinds.PLURALS
NO_CUSTOMER = "بيع بلا عميل"
# Brand and size are read from the item card today, so they describe the item now, not at the time of sale.
CURRENT_CARD = frozenset({"brand", "size"})


class Figures:
    """qty, sales, returns, cost and returned cost without VAT, plus the discounts given on sold lines."""
    __slots__ = ("qty", "sales", "returns", "cost", "returned_cost", "discount")

    def __init__(self) -> None:
        self.qty = self.sales = self.returns = self.cost = self.returned_cost = self.discount = 0

    @property
    def net_sales(self) -> int:
        return self.sales - self.returns

    @property
    def net_cost(self) -> int:
        return self.cost - self.returned_cost

    @property
    def profit(self) -> int:
        return self.net_sales - self.net_cost


def display_labeler(con: sqlite3.Connection, group: str):
    if group != "customer":
        return lambda key: key
    rows = con.execute("SELECT id, name, mobile FROM customers ORDER BY id").fetchall()
    taken = Counter(name for _i, name, _m in rows)
    names = {i: name if taken[name] == 1 else f"{name} · {mobile or f'#{i}'}" for i, name, mobile in rows}
    counts = Counter(names.values())
    used = set(names.values()) | {NO_CUSTOMER}
    for i, name in names.items():
        if counts[name] > 1 or name == NO_CUSTOMER:
            label = f"{name} · #{i}"
            while label in used:
                label += f" · #{i}"
            names[i] = label
            used.add(label)
    return lambda raw: (NO_CUSTOMER if raw is None else names.get(raw, f"#{raw}"),)


def _labeler(con: sqlite3.Connection, group: str):
    info = {i: (code, name, brand, kind) for i, code, name, brand, kind in con.execute(
        "SELECT id, code, name, brand, kind FROM items")}
    sizes = dict(con.execute("SELECT item_id, value FROM item_attrs WHERE field_key = 'size'")) if group == "size" else {}
    if group == "item":
        return lambda raw: info[raw][:2]
    if group == "brand":
        return lambda raw: ((info[raw][2] or "").strip() or "بلا ماركة",)
    if group == "kind":
        return lambda raw: (KIND_TEXT[info[raw][3]],)
    return lambda raw: ((sizes.get(raw) or "").strip() or "بلا مقاس",)


def collect(con: sqlite3.Connection, start: str, end: str, group: str) -> dict[tuple | int | None, Figures]:
    """Figures by stable customer ID, invoice ID or group label, with returns in their own period."""
    by_id = group in ("customer", "invoice")
    key_sale = {"customer": "s.customer_id", "invoice": "s.id"}.get(group, "sl.item_id")
    key_issue = {"customer": "s.customer_id", "invoice": "s.id"}.get(group, "si.item_id")
    label = None if by_id else _labeler(con, group)
    out: dict = {}

    def slot(raw) -> Figures:
        # Customers are keyed by id because names are not unique; other groups merge by label.
        return out.setdefault(raw if by_id else label(raw), Figures())

    # Discounts come only from the sold lines: the invoice discount is already split into each line's share.
    for raw, qty, net, discount in con.execute(
            f"SELECT {key_sale}, sum(sl.qty), sum(sl.net_total - sl.tax_amount), sum(sl.line_discount + sl.invoice_share) "
            "FROM sale_lines sl JOIN sales s ON s.id = sl.sale_id WHERE s.sale_date BETWEEN ? AND ? "
            f"GROUP BY {key_sale}", (start, end)):
        f = slot(raw)
        f.qty += qty
        f.sales += net
        f.discount += discount
    if quantity_corrections.available(con):
        # Added units and their cost both carry the correction's own date (a reversal subtracts on its date), so a
        # later correction never changes a report for a period that was already read.
        for raw, qty in con.execute(
                f"SELECT {key_sale}, sum(CASE WHEN (c.kind = 'correction') = (c.direction = 'increase') "
                f"THEN c.qty ELSE -c.qty END) FROM quantity_corrections c JOIN sale_lines sl ON sl.id = c.sale_line_id "
                f"JOIN sales s ON s.id = sl.sale_id WHERE c.posting_date BETWEEN ? AND ? GROUP BY {key_sale}",
                (start, end)):
            slot(raw).qty += qty
        # c.amount is the gross layer cost, before any writedown-allowance release; the actual P&L effect is the
        # entry's own COGS-account line (debit minus credit), already net of that release and already signed.
        for raw, cost in con.execute(
                f"SELECT {key_sale}, sum(jl.debit - jl.credit) FROM quantity_corrections c "
                "JOIN journal_lines jl ON jl.entry_id = c.journal_entry_id AND jl.account_code = c.cogs_account "
                "JOIN sale_lines sl ON sl.id = c.sale_line_id JOIN sales s ON s.id = sl.sale_id "
                f"WHERE c.posting_date BETWEEN ? AND ? GROUP BY {key_sale}",
                (start, end)):
            slot(raw).cost += cost
    released = (" - coalesce((SELECT sum(a.writedown_released) FROM cost_allocations a WHERE a.issue_id = si.id), 0)"
                if inventory.has_release(con) else "")
    for raw, cost in con.execute(
            f"SELECT {key_issue}, sum(si.cost_total{released}) FROM stock_issues si JOIN sales s ON s.id = si.source_id "
            f"WHERE si.source_type = 'sale' AND s.sale_date BETWEEN ? AND ? GROUP BY {key_issue}", (start, end)):
        slot(raw).cost += cost
    if inventory.has_column(con, "defective_disposal_lines", "sale_line_id"):
        # Defective units leave 1430 with no stock issue; their carried cost is what the ledger charged.
        for raw, cost in con.execute(
                f"SELECT {key_sale}, sum(dl.carried) FROM defective_disposal_lines dl "
                "JOIN sale_lines sl ON sl.id = dl.sale_line_id JOIN sales s ON s.id = sl.sale_id "
                f"WHERE s.sale_date BETWEEN ? AND ? GROUP BY {key_sale}", (start, end)):
            slot(raw).cost += cost
    returned_release = " - rl.writedown_released" if inventory.has_column(con, "sale_return_lines",
                                                                          "writedown_released") else ""
    for raw, qty, value, cost in con.execute(
            f"SELECT {key_sale}, sum(rl.qty), sum(rl.value - rl.tax_amount), sum(rl.cost{returned_release}) "
            "FROM sale_return_lines rl JOIN sale_returns r ON r.id = rl.return_id "
            "JOIN sale_lines sl ON sl.id = rl.sale_line_id JOIN sales s ON s.id = sl.sale_id "
            f"WHERE r.return_date BETWEEN ? AND ? GROUP BY {key_sale}", (start, end)):
        f = slot(raw)
        f.qty -= qty
        f.returns += value
        f.returned_cost += cost
    return out
