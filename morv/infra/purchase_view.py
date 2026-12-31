"""Read-only views of posted purchase invoices."""
from dataclasses import dataclass, replace

from morv.core.text import norm_ar
from morv.infra import items, quantity_corrections


@dataclass(frozen=True)
class InvoiceLine:
    line_no: int
    item_name: str
    item_code: str
    dot: str | None
    qty: int
    unit_cost: int
    line_total: int
    line_discount: int
    invoice_share: int
    freight_share: int
    net_total: int
    tax_amount: int = 0
    purchase_line_id: int = 0
    corrected_qty: int | None = None
    corrected_unit_cost: int | None = None


@dataclass(frozen=True)
class InvoiceView:
    id: int
    number: str
    supplier_id: int
    supplier_name: str
    supplier_invoice_no: str
    invoice_date: str
    received_date: str
    total: int
    notes: str
    returned: int
    freight_amount: int
    freight_basis: str
    invoice_discount: int
    lines: list
    tax_total: int = 0
    prices_tax_inclusive: bool = False
    returned_book: int = 0       # value of the returned lines plus their deductible VAT share, reversals netted
    unallocated_difference: int = 0   # settlement gap of returns that span several invoices; never split
    corrections: tuple = ()

    @property
    def settlement_difference(self) -> int:
        """What the supplier actually credited minus the book value of the returned lines."""
        return self.returned - self.returned_book


def returned_amounts(con, invoice_ids) -> dict[int, tuple[int, int, int]]:
    """Invoice -> (supplier credit, book value plus deductible VAT, unallocated gap) of its returns.

    A return on one invoice is exact: its settlement gap (credit minus book value and VAT) belongs to that
    invoice. A return over several invoices is never split by an estimate: its lines count at book value
    and its whole gap is reported as unallocated. A reversal subtracts what its original added.
    """
    wanted = set(invoice_ids)
    out = {i: (0, 0, 0) for i in wanted}
    if not wanted:
        return out
    marks = ",".join("?" * len(wanted))
    rows = con.execute(
        "SELECT r.id, r.kind, r.settlement_amount - r.total - r.deductible_tax_total, pl.invoice_id, "
        "rl.value + rl.deductible_tax_amount FROM purchase_return_lines rl "
        "JOIN purchase_returns r ON r.id = rl.return_id JOIN purchase_lines pl ON pl.id = rl.purchase_line_id "
        "WHERE r.id IN (SELECT x.return_id FROM purchase_return_lines x JOIN purchase_lines y "
        f"ON y.id = x.purchase_line_id WHERE y.invoice_id IN ({marks})) ORDER BY r.id, rl.line_no",
        tuple(wanted)).fetchall()
    by_return: dict[int, list] = {}
    for return_id, kind, gap, invoice_id, credit in rows:
        by_return.setdefault(return_id, [kind, gap, []])[2].append((invoice_id, credit))
    for kind, gap, lines in by_return.values():
        sign = 1 if kind == "return" else -1
        invoices = {invoice_id for invoice_id, _c in lines}
        for invoice_id, credit in lines:
            if invoice_id in out:
                actual, book, open_gap = out[invoice_id]
                out[invoice_id] = (actual + sign * credit, book + sign * credit, open_gap)
        # the document's gap is counted once: against its only invoice, or as unallocated on each invoice shown
        for invoice_id in invoices & wanted:
            actual, book, open_gap = out[invoice_id]
            out[invoice_id] = ((actual + sign * gap, book, open_gap) if len(invoices) == 1
                               else (actual, book, open_gap + sign * gap))
    return out


def list_invoices(con, query: str = "", limit: int = 300, offset: int = 0) -> list[tuple]:
    q = (query or "").strip()
    where, params = "", []
    if q:
        where = " WHERE (p.number LIKE ? OR s.name_norm LIKE ? OR p.supplier_invoice_no LIKE ?)"
        params = [f"%{q}%", f"%{norm_ar(q)}%", f"%{q}%"]
    rows = con.execute(
        "SELECT p.id, p.number, s.name, p.supplier_invoice_no, p.invoice_date, p.total "
        "FROM purchase_invoices p JOIN suppliers s ON s.id = p.supplier_id" + where +
        " ORDER BY p.id DESC LIMIT ? OFFSET ?", (*params, limit, offset)).fetchall()
    amounts = returned_amounts(con, [r[0] for r in rows])
    return [(*r, *amounts[r[0]]) for r in rows]   # ..., returned, returned_book, unallocated_difference


def count(con) -> int:
    return con.execute("SELECT count(*) FROM purchase_invoices").fetchone()[0]


def number_for_request_key(con, request_key: str) -> str | None:
    """Number of the posted purchase invoice that this request key already created, if any."""
    row = con.execute("SELECT number FROM purchase_invoices WHERE request_key=?",
                      ((request_key or "").strip(),)).fetchone()
    return row[0] if row else None


def get_invoice(con, invoice_id: int) -> InvoiceView:
    h = con.execute(
        "SELECT p.id, p.number, p.supplier_id, s.name, p.supplier_invoice_no, p.invoice_date, p.received_date, "
        "p.total, p.notes, p.freight_amount, p.freight_basis, p.invoice_discount, p.tax_total, "
        "p.prices_tax_inclusive FROM purchase_invoices p JOIN suppliers s ON s.id = p.supplier_id "
        "WHERE p.id = ?", (invoice_id,)).fetchone()
    if not h:
        raise KeyError(invoice_id)
    lines = [InvoiceLine(*r) for r in con.execute(
        f"SELECT l.line_no, {items.name_sql(con, 'purchase_lines', 'l')}, i.code, l.dot, l.qty, l.unit_cost, l.line_total, "
        "l.line_discount, l.invoice_share, l.freight_share, l.net_total, l.tax_amount, l.id "
        "FROM purchase_lines l JOIN items i ON i.id = l.item_id WHERE l.invoice_id = ? ORDER BY l.line_no",
        (invoice_id,))]
    if quantity_corrections.available(con):
        adjusted = dict(con.execute("SELECT q.purchase_line_id, q.effective_qty FROM purchase_line_quantities q "
                                    "JOIN purchase_lines l ON l.id=q.purchase_line_id "
                                    "WHERE l.invoice_id=? AND q.added_qty<>0", (invoice_id,)))
        lines = [replace(ln, corrected_qty=adjusted[ln.purchase_line_id],
                         corrected_unit_cost=quantity_corrections.purchase_quantity_cost(con, ln.purchase_line_id)[1])
                 if ln.purchase_line_id in adjusted else ln for ln in lines]
    returned, book, unallocated = returned_amounts(con, [invoice_id])[invoice_id]
    return InvoiceView(h[0], h[1], h[2], h[3], h[4], h[5], h[6], h[7], h[8] or "",
                       returned, h[9], h[10], h[11], lines, h[12], bool(h[13]), book, unallocated,
                       corrections=tuple(quantity_corrections.purchase_history(con, invoice_id)))


def supplier_totals(con, supplier_id: int) -> tuple[int, int]:
    return tuple(con.execute("SELECT count(*), coalesce(sum(total), 0) FROM purchase_invoices WHERE supplier_id = ?",
                             (supplier_id,)).fetchone())


def invoice_document(con, identity, *, include_returns=False):
    from morv.infra import reports

    inv = get_invoice(con, identity)
    if (inv.returned or inv.returned_book) and not include_returns:
        raise ValueError("للفاتورة مرتجعات؛ اختر بيان المرتجع أو كشف حساب المورد")
    # No FIFO, allocated economic cost, deductible VAT or internal notes.
    payable, = con.execute("SELECT coalesce(sum(l.credit-l.debit),0) FROM purchase_invoices p "
                    "JOIN journal_entries e ON e.id=p.journal_entry_id AND e.status='posted' "
                    "JOIN journal_lines l ON l.entry_id=e.id AND l.account_code='2110' WHERE p.id=?", (identity,)).fetchone()
    if payable != inv.total or not inv.lines:
        raise ValueError("قيمة الفاتورة لا تطابق القيد المرحّل")
    rows = [("line", (ln.item_name, ln.dot or "", str(ln.qty), ln.unit_cost, ln.line_discount or None, ln.line_total))
            for ln in inv.lines]
    rows.append(("total", ("إجمالي الأصناف قبل الخصم", "", "", None, None, sum(ln.line_total for ln in inv.lines))))
    # Optional rows print only when they carry a value; the document total always prints.
    for label, amount in (("خصم الأصناف", sum(ln.line_discount for ln in inv.lines)),
                          ("خصم الفاتورة", inv.invoice_discount), ("الشحن المثبت", inv.freight_amount),
                          ("ضريبة الفاتورة", inv.tax_total)):
        if amount:
            rows.append(("total", (label, "", "", None, None, amount)))
    rows.append(("grand", ("إجمالي المستند المرحّل", "", "", None, None, payable)))
    if inv.returned or inv.returned_book:
        rows.append(("total", ("إجمالي المرتجعات المثبتة", "", "", None, None, inv.returned_book)))
        if inv.settlement_difference:
            rows += [("total", ("فرق التسوية عن القيمة الدفترية", "", "", None, None, inv.settlement_difference)),
                     ("total", ("اعتماد المورد الفعلي", "", "", None, None, inv.returned))]
        if inv.unallocated_difference:
            rows.append(("total", ("فرق تسوية مرتجع يشمل فواتير أخرى غير موزع على الفواتير", "", "", None, None,
                                   inv.unallocated_difference)))
        rows.append(("grand", ("الصافي بعد المرتجعات", "", "", None, None, inv.total - inv.returned)))
    table = reports.Table("email_purchase", f"بيان فاتورة شراء {inv.number}",
                   f"{inv.supplier_name} · مرجع المورد {inv.supplier_invoice_no} · {inv.invoice_date}"
                   f" · الاستلام {inv.received_date} · "
                   + ("الأسعار شاملة الضريبة" if inv.prices_tax_inclusive else "الأسعار غير شاملة الضريبة")
                   + " · ليس فاتورة ضريبية صادرة من المحل",
                   ("الصنف / البيان", "DOT", "الكمية", "سعر الوحدة", "الخصم", "المبلغ"),
                   (reports.TEXT, reports.CODE, reports.CODE, reports.MONEY, reports.MONEY, reports.MONEY),
                   tuple(rows), centered=(1, 2, 3))
    return inv.supplier_id, inv.number, table
