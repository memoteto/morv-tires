"""Returns of purchased stock to the supplier at book value, with a mirrored reversal document."""
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import date

from morv.core import costing, inventory_nrv, item_kinds
from morv.infra import defective_disposals, inventory, inventory_writedowns, items, ledger
from morv.infra import document_seals
from morv.infra.db.connection import transaction
from morv.infra.users import audit, has_permission

SUPPLIERS_ACCOUNT = "2110"
INVENTORY_ACCOUNT = "1410"
INPUT_VAT_ACCOUNT = "1520"
SETTLEMENT_DIFF_ACCOUNT = "5160"   # qualifying difference after book cost and deductible VAT
STOCKED = item_kinds.STOCKED


class PurchaseReturnError(Exception):
    pass


@dataclass(frozen=True)
class ReturnLine:
    purchase_line_id: int
    qty: int
    tax_amount: int | None = None  # actual credit-note VAT, when explicitly confirmed
    segment_id: int | None = None  # a defective-stock segment of this purchase line, instead of sellable stock


@dataclass(frozen=True)
class LineVat:
    purchase_line_id: int
    qty: int
    allocated: int
    tax_amount: int
    deductible_amount: int
    manual: bool
    book_value: int


@dataclass(frozen=True)
class ReturnableLot:
    purchase_line_id: int
    ref: str
    name: str
    dot: str
    available: int
    unit_cost: int
    original_tax: int
    invoice_id: int
    invoice_number: str
    supplier_invoice_no: str
    invoice_date: str
    invoice_total: int


@dataclass(frozen=True)
class ReturnQuote:
    book_total: int
    lines: tuple[LineVat, ...]
    tax_total: int
    deductible_tax_total: int
    taxable_source: bool

    @property
    def default_settlement(self) -> int:
        return self.book_total + self.deductible_tax_total


@dataclass(frozen=True)
class PostedReturn:
    id: int
    number: str
    total: int
    replayed: bool


def _digest(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode("utf-8")).hexdigest()


def _require(con, by) -> None:
    if by is None or not has_permission(con, by, "purchases.post"):
        raise PurchaseReturnError("لا تملك صلاحية مرتجعات الموردين")


def _key(request_key: str) -> str:
    key = (request_key or "").strip()
    if len(key) < 8:
        raise PurchaseReturnError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    return key


def _line_name(con, purchase_line_id: int) -> str | None:
    """Item name a new return line carries: the one its purchase line shows."""
    if not items.has_name_snapshot(con, "purchase_return_lines"):
        return None
    return items.line_name(con, "purchase_lines", purchase_line_id)


def _original_name(con, original_line_pk: int, purchase_line_id: int) -> str | None:
    """A reversal line repeats the name of the return line it undoes, else what its purchase line shows."""
    if not items.has_name_snapshot(con, "purchase_return_lines"):
        return None
    kept = con.execute("SELECT item_name FROM purchase_return_lines WHERE id=?", (original_line_pk,)).fetchone()[0]
    return kept or _line_name(con, purchase_line_id)


def _insert_line(con, extra_columns: str, values: tuple, name: str | None) -> int:
    """Insert a return line; values start with return, line number, purchase line, quantity and value."""
    columns = "return_id, line_no, purchase_line_id, qty, value, " + extra_columns
    if items.has_name_snapshot(con, "purchase_return_lines"):
        columns += ", item_name"
        values += (name,)
    return con.execute(f"INSERT INTO purchase_return_lines ({columns}) VALUES ({','.join('?' * len(values))})",
                       values).lastrowid


def _stock_row(con, purchase_line_id: int, supplier_id: int):
    """Joined purchase line, lot and cost layer: item, kind, cost, date, lot, layer, quantities, and the
    layer's own cost_total and recorded net allocations (an integrity check independent of unit cost)."""
    written = "c.writedown_remaining" if inventory.has_column(con, "cost_layers", "writedown_remaining") else "0"
    return con.execute(
        "SELECT pl.item_id, i.kind, pl.unit_cost, p.received_date, l.id, l.qty_on_hand, c.id, c.qty_remaining, "
        "c.cost_remaining, l.ref_no, c.cost_total, "
        f"(SELECT coalesce(sum(cost), 0) FROM cost_allocations WHERE layer_id = c.id), {written} "
        "FROM purchase_lines pl JOIN purchase_invoices p ON p.id = pl.invoice_id "
        "JOIN items i ON i.id = pl.item_id JOIN stock_lots l ON l.purchase_line_id = pl.id "
        "JOIN cost_layers c ON c.purchase_line_id = pl.id WHERE pl.id = ? AND p.supplier_id = ?",
        (purchase_line_id, supplier_id)).fetchone()


def returnable(con: sqlite3.Connection, supplier_id: int) -> list[tuple]:
    """Lots of the supplier still in stock: (line id, lot ref, item name, dot, available, unit cost)."""
    return [(r.purchase_line_id, r.ref, r.name, r.dot, r.available, r.unit_cost)
            for r in returnable_details(con, supplier_id)]


def returnable_details(con: sqlite3.Connection, supplier_id: int,
                       invoice_id: int | None = None) -> list[ReturnableLot]:
    """Original lot and invoice metadata; optionally restrict to one invoice."""
    rows = con.execute(
        f"SELECT pl.id, l.ref_no, {items.name_sql(con, 'purchase_lines', 'pl')}, coalesce(l.dot, ''), "
        "min(l.qty_on_hand, c.qty_remaining), "
        "pl.unit_cost, pl.tax_amount, p.id, p.number, p.supplier_invoice_no, p.invoice_date, p.total "
        "FROM purchase_lines pl JOIN purchase_invoices p ON p.id = pl.invoice_id JOIN items i ON i.id = pl.item_id "
        "JOIN stock_lots l ON l.purchase_line_id = pl.id JOIN cost_layers c ON c.purchase_line_id = pl.id "
        "WHERE p.supplier_id = ? AND (? IS NULL OR p.id = ?) ORDER BY l.received_date, l.id",
        (supplier_id, invoice_id, invoice_id)).fetchall()
    return [ReturnableLot(*r) for r in rows if r[4] > 0]


def _defective_value(con, no: int, ln: ReturnLine, row, day: str) -> int:
    seg = con.execute("SELECT layer_id FROM defective_stock WHERE id=?", (ln.segment_id,)).fetchone()
    if not seg or seg[0] != row[6]:
        raise PurchaseReturnError(f"الصنف {no}: قطعة المعيب لا تتبع صنف الشراء")
    try:
        value = defective_disposals.take_values(con, ln.segment_id, ln.qty, day)[0]
    except defective_disposals.DefectiveError as e:
        raise PurchaseReturnError(f"الصنف {no}: {e}") from e
    if value <= 0:
        raise PurchaseReturnError(f"الصنف {no}: قيمة المعيب الدفترية صفر؛ لا يرجع بمستند مورد قبل قرار المحاسب")
    return value


def returnable_defective(con: sqlite3.Connection, supplier_id: int) -> list[tuple]:
    """Defective segments of the supplier's lots, with quantity left and carried value."""
    return con.execute(
        f"SELECT s.id, pl.id, {items.name_sql(con, 'purchase_lines', 'pl')}, coalesce(l.dot, ''), s.qty_remaining, "
        "s.carried_remaining, s.status "
        "FROM defective_stock s JOIN cost_layers c ON c.id = s.layer_id JOIN purchase_lines pl ON pl.id = "
        "c.purchase_line_id JOIN purchase_invoices p ON p.id = pl.invoice_id JOIN items i ON i.id = pl.item_id "
        "LEFT JOIN stock_lots l ON l.id = s.lot_id WHERE p.supplier_id = ? AND s.qty_remaining > 0 ORDER BY s.id",
        (supplier_id,)).fetchall()


def _shape_return_lines(con, supplier_id: int, lines: list[ReturnLine], day: str) -> list:
    if not lines:
        raise PurchaseReturnError("المرتجع بلا أصناف")
    if len({ln.purchase_line_id for ln in lines}) != len(lines):
        raise PurchaseReturnError("صنف الشراء مكرر في المرتجع؛ اجمعه في صنف واحد")
    if not con.execute("SELECT 1 FROM suppliers WHERE id=?", (supplier_id,)).fetchone():
        raise PurchaseReturnError("المورد غير موجود")
    shaped = []
    for no, ln in enumerate(lines, start=1):
        if type(ln.qty) is not int or ln.qty <= 0:
            raise PurchaseReturnError(f"الصنف {no}: الكمية عدد صحيح موجب")
        row = _stock_row(con, ln.purchase_line_id, supplier_id)
        if row is None or row[1] not in STOCKED:
            raise PurchaseReturnError(f"الصنف {no}: صنف شراء غير موجود لهذا المورد أو صنف غير مخزّن")
        if day < row[3]:
            raise PurchaseReturnError(f"الصنف {no}: تاريخ المرتجع قبل تاريخ استلام الدفعة")
        if ln.segment_id:
            shaped.append((no, ln, row, _defective_value(con, no, ln, row, day)))
            continue
        if ln.qty > min(row[5], row[7]):
            raise PurchaseReturnError(f"الصنف {no}: الكمية أكبر من المتاح في الدفعة {row[9]} ({min(row[5], row[7])})")
        if row[10] - row[11] != row[8]:
            raise PurchaseReturnError(f"الصنف {no}: تكلفة الطبقة لا تطابق صافي تخصيصاتها المسجلة؛ راجع المخزون")
        try:
            inventory.require_layer_free(con, row[0], row[6], row[4], ln.qty, day)
        except inventory.StockError as e:
            raise PurchaseReturnError(f"الصنف {no}: {e}") from e
        value = costing.slice_cost(row[8], row[7], ln.qty)
        shaped.append((no, ln, row, value))
    return shaped


def _quote(con, shaped) -> ReturnQuote:
    """Reserve original VAT shares, separately from VAT actually credited by the supplier.

    Active returns consume their saved allocation, not their actual VAT. A reversal releases
    exactly that allocation. Sold units do not reduce the original quantity denominator.
    Using the remaining original pool and quantity handles out-of-order reversals without
    negative tax or reallocating VAT explicitly not credited by the supplier.
    """
    taxes = []
    taxable = False
    for no, ln, _row, value in shaped:
        # A quantity correction on this line changes the true count the tax should prorate over; this math
        # still reads the line's original recorded qty, so block rather than risk a wrong VAT split until a
        # corrected-qty tax path is built and proven. Older (pre-0087) schemas have no such table at all.
        if inventory.has_table(con, "quantity_corrections") and con.execute(
                "SELECT added_qty FROM purchase_line_quantities WHERE purchase_line_id=?",
                (ln.purchase_line_id,)).fetchone()[0]:
            raise PurchaseReturnError(f"الصنف {no}: عليه تصحيح كمية شراء فعّال؛ لا يُدعم مرتجعه الضريبي بعد")
        original_qty, original_tax, deductible = con.execute(
            "SELECT qty, tax_amount, deductible_tax_amount FROM purchase_lines WHERE id=?",
            (ln.purchase_line_id,)).fetchone()
        taxable = taxable or original_tax > 0
        prior = con.execute(
            "SELECT coalesce(sum(l.qty),0), coalesce(sum(l.tax_allocated),0), "
            "coalesce(sum(CASE WHEN l.tax_mode='legacy' THEN 1 ELSE 0 END),0) "
            "FROM purchase_return_lines l JOIN purchase_returns r ON r.id=l.return_id "
            "WHERE l.purchase_line_id=? AND r.kind='return' AND NOT EXISTS "
            "(SELECT 1 FROM purchase_returns x WHERE x.reverses_id=r.id)",
            (ln.purchase_line_id,)).fetchone()
        done, used, legacy = prior
        if original_tax and legacy:
            raise PurchaseReturnError(f"الصنف {no}: مرتجع ضريبي قديم بلا تفاصيل؛ راجع المستند واعكسه قبل إعادة الإرجاع")
        if not (0 <= done < original_qty and 0 <= used <= original_tax
                and ln.qty <= original_qty - done and deductible in (0, original_tax)):
            raise PurchaseReturnError(f"الصنف {no}: بيانات الضريبة أو الكمية الأصلية غير متطابقة")
        allocated = (original_tax - used) * ln.qty // (original_qty - done)
        manual = ln.tax_amount is not None
        amount = allocated if not manual else ln.tax_amount
        if type(amount) is not int or not 0 <= amount <= allocated:
            raise PurchaseReturnError(f"الصنف {no}: ضريبة مستند المورد يجب أن تكون بين صفر و{allocated} قرش")
        if manual and not original_tax:
            raise PurchaseReturnError(f"الصنف {no}: لا ضريبة أصلية لتحديدها يدويًا")
        taxes.append(LineVat(ln.purchase_line_id, ln.qty, allocated, amount,
                             amount if deductible else 0, manual, value))
    return ReturnQuote(sum(x[3] for x in shaped), tuple(taxes), sum(x.tax_amount for x in taxes),
                       sum(x.deductible_amount for x in taxes), taxable)


def preview_return(con: sqlite3.Connection, supplier_id: int, lines: list[ReturnLine],
                   return_date: str | None = None) -> ReturnQuote:
    """Read-only VAT and cost snapshot; pass it back at posting to reject stale previews."""
    try:
        day = ledger.valid_date(return_date or date.today().isoformat(), "تاريخ المرتجع")
    except ledger.LedgerError as e:
        raise PurchaseReturnError(str(e)) from e
    return _quote(con, _shape_return_lines(con, supplier_id, lines, day))


def preview_book_total(con: sqlite3.Connection, supplier_id: int, lines: list[ReturnLine],
                       return_date: str | None = None) -> int:
    """Read-only preview using the same lot, layer and rounding rules as posting."""
    try:
        day = ledger.valid_date(return_date or date.today().isoformat(), "تاريخ المرتجع")
    except ledger.LedgerError as e:
        raise PurchaseReturnError(str(e)) from e
    return sum(x[3] for x in _shape_return_lines(con, supplier_id, lines, day))


def post_return(con: sqlite3.Connection, by, *, request_key: str, supplier_id: int, lines: list[ReturnLine],
                reason: str, return_date: str | None = None, settlement_amount: int | None = None,
                settlement_reason: str | None = None, expected_book_total: int | None = None,
                credit_note_ref: str | None = None, expected_quote: ReturnQuote | None = None) -> PostedReturn:
    """Return at book cost; default settlement includes the deductible VAT actually reversed.

    Exceptional VAT settlements require explicit per-line VAT from the supplier credit note,
    a reference and reason. Inventory cost and allocations never depend on settlement.
    """
    _require(con, by)
    key = _key(request_key)
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise PurchaseReturnError("سبب المرتجع مطلوب (3 أحرف على الأقل)")
    if not lines:
        raise PurchaseReturnError("المرتجع بلا أصناف")
    if len({ln.purchase_line_id for ln in lines}) != len(lines):
        raise PurchaseReturnError("صنف الشراء مكرر في المرتجع؛ اجمعه في صنف واحد")
    if settlement_amount is not None and (type(settlement_amount) is not int or settlement_amount < 0):
        raise PurchaseReturnError("مبلغ التسوية عدد صحيح غير سالب")
    settlement_reason = (settlement_reason or "").strip()
    credit_note_ref = (credit_note_ref or "").strip()
    if any(x.tax_amount is not None and (type(x.tax_amount) is not int or x.tax_amount < 0) for x in lines):
        raise PurchaseReturnError("ضريبة المرتجع عدد صحيح غير سالب بالقرش")
    try:
        day = ledger.valid_date(return_date or date.today().isoformat(), "تاريخ المرتجع")
    except ledger.LedgerError as e:
        raise PurchaseReturnError(str(e)) from e
    if any(x.segment_id for x in lines):
        try:
            defective_disposals.authorize(con, by)
        except defective_disposals.DefectiveError as e:
            raise PurchaseReturnError(str(e)) from e
    with transaction(con):
        digest = _digest("return", supplier_id, day, reason, settlement_amount, settlement_reason,
                         [[x.purchase_line_id, x.qty, *([x.segment_id] if x.segment_id else [])] for x in lines])
        # Keep all historical payload hashes; only new explicit VAT inputs extend the signature.
        if credit_note_ref or any(x.tax_amount is not None for x in lines):
            digest = _digest("return-vat", digest, credit_note_ref, [x.tax_amount for x in lines])
        old = con.execute("SELECT id, number, total, payload_hash FROM purchase_returns WHERE request_key=?",
                          (key,)).fetchone()
        if old:
            if old[3] != digest:
                raise PurchaseReturnError("مفتاح الطلب سبق استخدامه لمرتجع بمحتوى مختلف")
            return PostedReturn(old[0], old[1], old[2], True)
        shaped = _shape_return_lines(con, supplier_id, lines, day)
        quote = _quote(con, shaped)
        total = quote.book_total
        if expected_book_total is not None and expected_book_total != total:
            raise PurchaseReturnError("تغيّرت القيمة الدفترية للمرتجع؛ راجع المعاينة قبل الترحيل")
        if expected_quote is not None and expected_quote != quote:
            raise PurchaseReturnError("تغيّرت معاينة المرتجع أو الضريبة؛ راجع المبالغ قبل الترحيل")
        # The pre-4D.3.2 dialog supplies only a book-cost preview and cannot confirm VAT.
        if quote.taxable_source and expected_book_total is not None and expected_quote is None:
            raise PurchaseReturnError("هذه النافذة لا تعرض الضريبة؛ يلزم معاينة مرتجع ضريبي كاملة")
        settle = quote.default_settlement if settlement_amount is None else settlement_amount
        diff = settle - quote.default_settlement
        manual = any(x.manual for x in quote.lines)
        if manual and (not credit_note_ref or len(settlement_reason) < 3):
            raise PurchaseReturnError("مرجع مستند المورد وسبب المعالجة الضريبية اليدوية مطلوبان")
        if quote.taxable_source and (diff or manual):
            for x in quote.lines:
                if not x.manual and con.execute(
                        "SELECT tax_amount FROM purchase_lines WHERE id=?", (x.purchase_line_id,)).fetchone()[0]:
                    raise PurchaseReturnError("حدد ضريبة كل صنف خاضع صراحةً وفق مستند المورد عند التسوية المختلفة")
            if not credit_note_ref or len(settlement_reason) < 3:
                raise PurchaseReturnError("مرجع مستند المورد وسبب التسوية الضريبية مطلوبان")
        if quote.tax_total > settle:
            raise PurchaseReturnError("ضريبة المرتجع أكبر من إجمالي تسوية المورد")
        if diff and len(settlement_reason) < 3:
            raise PurchaseReturnError("سبب اختلاف مبلغ التسوية عن القيمة الدفترية والضريبة مطلوب (3 أحرف على الأقل)")
        return_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM purchase_returns").fetchone()[0]
        number = f"PRT-{day[:4]}-{return_id:06d}"
        memo = f"مرتجع مورد {number}: {reason}"
        # A zero settlement means the supplier credited nothing; a (debit, credit) = (0, 0) line
        # would violate journal_lines' "exactly one side positive" check, so it is omitted rather
        # than posted. The diff branch below still balances the entry on its own in that case.
        defect_total = sum(value for _no, ln, _row, value in shaped if ln.segment_id)
        je_lines = [(INVENTORY_ACCOUNT, 0, total - defect_total)] if total - defect_total else []
        if defect_total:                                 # defective units leave 1430 at their carried value
            je_lines.append(("1430", 0, defect_total))
        refunds = [inventory_nrv.writedown_part(row[12], row[8], 0, value) if row[12] and not ln.segment_id else 0
                   for _no, ln, row, value in shaped]
        if sum(refunds):                                 # the layer's writedown leaves with its units, back to 5150
            je_lines += [(inventory.ALLOWANCE_ACCOUNT, sum(refunds), 0), (inventory_writedowns.LOSS, 0, sum(refunds))]
        if quote.deductible_tax_total:
            je_lines.append((INPUT_VAT_ACCOUNT, 0, quote.deductible_tax_total))
        if settle > 0:
            je_lines.append((SUPPLIERS_ACCOUNT, settle, 0))
        if diff < 0:
            je_lines.append((SETTLEMENT_DIFF_ACCOUNT, -diff, 0))
            memo += f" · فرق تسوية مدين {-diff} قرش: {settlement_reason}"
        elif diff > 0:
            je_lines.append((SETTLEMENT_DIFF_ACCOUNT, 0, diff))
            memo += f" · فرق تسوية دائن {diff} قرش: {settlement_reason}"
        try:
            entry_id = ledger.post_entry(con, by, day, "purchase_return", return_id, memo, je_lines)
        except ledger.LedgerError as e:
            raise PurchaseReturnError(str(e)) from e
        document_seals.prepare(con, "purchase_return", return_id, len(shaped))
        con.execute("INSERT INTO purchase_returns (id, number, request_key, payload_hash, supplier_id, kind, "
                    "return_date, total, settlement_amount, reason, journal_entry_id, user_id, "
                    "tax_total, deductible_tax_total, credit_note_ref, settlement_reason) "
                    "VALUES (?,?,?,?,?,'return',?,?,?,?,?,?,?,?,?,?)",
                    (return_id, number, key, digest, supplier_id, day, total, settle, reason, entry_id, by.id,
                     quote.tax_total, quote.deductible_tax_total, credit_note_ref, settlement_reason))
        moved = []
        for (no, ln, row, value), vat, refund in zip(shaped, quote.lines, refunds, strict=True):
            if ln.segment_id:
                carried, hist, first = defective_disposals.take_values(con, ln.segment_id, ln.qty, day)
                line_pk = _insert_line(
                    con, "tax_allocated, tax_amount, deductible_tax_amount, tax_mode, segment_id",
                    (return_id, no, ln.purchase_line_id, ln.qty, value, vat.allocated, vat.tax_amount,
                     vat.deductible_amount, "manual" if vat.manual else "auto", ln.segment_id),
                    _line_name(con, ln.purchase_line_id))
                moved.append((ln.segment_id, first, ln.qty, carried, hist, line_pk))
                continue
            issue_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM stock_issues").fetchone()[0]
            con.execute("INSERT INTO stock_issues (id, item_id, qty, cost_total, source_type, source_id, source_line_id, "
                        "journal_entry_id, user_id) VALUES (?,?,?,?,'purchase_return',?,?,?,?)",
                        (issue_id, row[0], ln.qty, value, return_id, no, entry_id, by.id))
            _insert_line(con, "issue_id, tax_allocated, tax_amount, deductible_tax_amount, tax_mode",
                         (return_id, no, ln.purchase_line_id, ln.qty, value, issue_id, vat.allocated, vat.tax_amount,
                          vat.deductible_amount, "manual" if vat.manual else "auto"),
                         _line_name(con, ln.purchase_line_id))
            con.execute("UPDATE stock_lots SET qty_on_hand = qty_on_hand - ? WHERE id=?", (ln.qty, row[4]))
            con.execute("INSERT INTO stock_movements (item_id, lot_id, kind, qty, issue_id, user_id) "
                        "VALUES (?,?,'issue',?,?,?)", (row[0], row[4], -ln.qty, issue_id, by.id))
            inventory.consume_layer(con, row[6], ln.qty, value, refund, "issue_id", issue_id)
            try:
                inventory.require_history(con, row[0], day)
            except inventory.StockError as e:
                raise PurchaseReturnError(f"الصنف {no}: {e}") from e
        if moved:
            defective_disposals.record_move(con, by, kind="supplier_return", key=key, h=digest, day=day, reason=reason,
                                            reference=number, entry_id=entry_id, purchase_return_id=return_id,
                                            reverses_id=None, rows=moved, restore=False)
        audit(con, by, "purchase.return", "purchase_return", return_id, f"{number} · {total} · {reason}")
        document_seals.seal(con, "purchase_return", return_id)
    return PostedReturn(return_id, number, total, False)


def _refunded(con, return_id: int, line_no: int) -> int:
    """Writedown the original return line took back to 5150, read from its recorded allocations."""
    if not inventory.has_release(con):
        return 0
    return con.execute("SELECT coalesce(sum(a.writedown_released), 0) FROM cost_allocations a JOIN purchase_return_lines l "
                       "ON l.issue_id = a.issue_id WHERE l.return_id=? AND l.line_no=?", (return_id, line_no)).fetchone()[0]


def reverse_return(con: sqlite3.Connection, by, *, request_key: str, return_id: int, reason: str) -> PostedReturn:
    """Puts a returned document's stock back into its lots and layers with an entry dated today."""
    _require(con, by)
    key = _key(request_key)
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise PurchaseReturnError("سبب العكس مطلوب (3 أحرف على الأقل)")
    with transaction(con):
        digest = _digest("reversal", return_id, reason)
        old = con.execute("SELECT id, number, total, payload_hash FROM purchase_returns WHERE request_key=?",
                          (key,)).fetchone()
        if old:
            if old[3] != digest:
                raise PurchaseReturnError("مفتاح الطلب سبق استخدامه لعكس بمحتوى مختلف")
            return PostedReturn(old[0], old[1], old[2], True)
        src = con.execute("SELECT number, supplier_id, total, kind, settlement_amount, tax_total, "
                          "deductible_tax_total, credit_note_ref, settlement_reason, journal_entry_id FROM purchase_returns "
                          "WHERE id=?", (return_id,)).fetchone()
        if not src or src[3] != "return":
            raise PurchaseReturnError("مرتجع المورد غير موجود")
        if con.execute("SELECT 1 FROM purchase_returns WHERE reverses_id=?", (return_id,)).fetchone():
            raise PurchaseReturnError("مرتجع المورد معكوس سابقًا")
        today = date.today().isoformat()
        new_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM purchase_returns").fetchone()[0]
        number = f"PRT-{today[:4]}-{new_id:06d}"
        total, settle, tax_total, deductible_total = src[2], src[4], src[5], src[6]
        originals = con.execute(
            "SELECT purchase_line_id, qty, value, tax_allocated, tax_amount, deductible_tax_amount, tax_mode, segment_id, id "
            "FROM purchase_return_lines WHERE return_id=? ORDER BY line_no", (return_id,)).fetchall()
        if any(x[7] for x in originals):
            try:
                defective_disposals.authorize(con, by)
            except defective_disposals.DefectiveError as e:
                raise PurchaseReturnError(str(e)) from e
        posted_tax = con.execute(
            "SELECT coalesce(sum(credit-debit),0) FROM journal_lines WHERE entry_id=? AND account_code=?",
            (src[9], INPUT_VAT_ACCOUNT)).fetchone()[0]
        if (sum(x[2] for x in originals), sum(x[4] for x in originals), sum(x[5] for x in originals),
                posted_tax) != (total, tax_total, deductible_total, deductible_total):
            raise PurchaseReturnError("ضريبة المرتجع الأصلية لا تطابق الأصناف والقيد؛ راجع الدفتر")
        diff = settle - total - deductible_total
        defect_total = sum(x[2] for x in originals if x[7])
        je_lines = [(INVENTORY_ACCOUNT, total - defect_total, 0)] if total - defect_total else []
        if defect_total:
            je_lines.append(("1430", defect_total, 0))      # see post_return: a zero settlement omits the supplier line
        refunded = [_refunded(con, return_id, no) for no in range(1, len(originals) + 1)]
        if sum(refunded):
            je_lines += [(inventory_writedowns.LOSS, sum(refunded), 0), (inventory.ALLOWANCE_ACCOUNT, 0, sum(refunded))]
        if deductible_total:
            je_lines.append((INPUT_VAT_ACCOUNT, deductible_total, 0))
        if settle > 0:
            je_lines.append((SUPPLIERS_ACCOUNT, 0, settle))
        if diff < 0:
            je_lines.append((SETTLEMENT_DIFF_ACCOUNT, 0, -diff))
        elif diff > 0:
            je_lines.append((SETTLEMENT_DIFF_ACCOUNT, diff, 0))
        try:
            entry_id = ledger.post_entry(con, by, today, "purchase_return", new_id,
                                         f"عكس مرتجع مورد {src[0]} {number}: {reason}", je_lines)
        except ledger.LedgerError as e:
            raise PurchaseReturnError(str(e)) from e
        document_seals.prepare(con, "purchase_return", new_id, len(originals))
        con.execute("INSERT INTO purchase_returns (id, number, request_key, payload_hash, supplier_id, kind, "
                    "return_date, total, settlement_amount, reason, reverses_id, journal_entry_id, user_id, "
                    "tax_total, deductible_tax_total, credit_note_ref, settlement_reason) "
                    "VALUES (?,?,?,?,?,'reversal',?,?,?,?,?,?,?,?,?,?,?)",
                    (new_id, number, key, digest, src[1], today, total, settle, reason, return_id, entry_id, by.id,
                     tax_total, deductible_total, src[7], src[8]))
        restored = []
        for no, (line_id, qty, value, allocated, tax, deductible, mode, segment_id, original_pk) in enumerate(
                originals, start=1):
            row = _stock_row(con, line_id, src[1])
            refund = refunded[no - 1]
            if segment_id:
                taken = con.execute("SELECT id, unit_from, carried, hist FROM defective_disposal_lines "
                                    "WHERE purchase_return_line_id=?", (original_pk,)).fetchone()
                if defective_disposals.has_later(con, segment_id, taken[0]):
                    raise PurchaseReturnError(f"قطعة المعيب {segment_id}: جرى عليها تصرف بعد المرتجع؛ اعكسه أولًا")
                line_pk = _insert_line(con, "tax_allocated, tax_amount, deductible_tax_amount, tax_mode, segment_id",
                                       (new_id, no, line_id, qty, value, allocated, tax, deductible, mode, segment_id),
                                       _original_name(con, original_pk, line_id))
                restored.append((segment_id, taken[1], qty, taken[2], taken[3], line_pk))
                continue
            line_pk = _insert_line(con, "tax_allocated, tax_amount, deductible_tax_amount, tax_mode",
                                   (new_id, no, line_id, qty, value, allocated, tax, deductible, mode),
                                   _original_name(con, original_pk, line_id))
            con.execute("UPDATE stock_lots SET qty_on_hand = qty_on_hand + ? WHERE id=?", (qty, row[4]))
            con.execute("INSERT INTO stock_movements (item_id, lot_id, kind, qty, purchase_return_line_id, user_id) "
                        "VALUES (?,?,'restock',?,?,?)", (row[0], row[4], qty, line_pk, by.id))
            inventory.consume_layer(con, row[6], -qty, -value, -refund, "purchase_return_line_id", line_pk)
        if restored:
            original = con.execute("SELECT id FROM defective_disposals WHERE purchase_return_id=? AND reverses_id IS NULL",
                                   (return_id,)).fetchone()[0]
            defective_disposals.record_move(con, by, kind="supplier_return", key=key, h=digest, day=today,
                                            reason=reason, reference=number, entry_id=entry_id,
                                            purchase_return_id=new_id, reverses_id=original, rows=restored,
                                            restore=True)
        audit(con, by, "purchase.return.reverse", "purchase_return", new_id, f"{number} عكس {src[0]}")
        document_seals.seal(con, "purchase_return", new_id)
    return PostedReturn(new_id, number, src[2], False)


def history(con: sqlite3.Connection, supplier_id: int | None = None, *,
            invoice_id: int | None = None, return_id: int | None = None) -> list[tuple]:
    """Returns and reversals, newest first; invoice filtering retains the full document."""
    filters, args = [], []
    if supplier_id:
        filters.append("r.supplier_id=?")
        args.append(supplier_id)
    if invoice_id is not None:
        filters.append("EXISTS(SELECT 1 FROM purchase_return_lines rl JOIN purchase_lines pl "
                       "ON pl.id=rl.purchase_line_id WHERE rl.return_id=r.id AND pl.invoice_id=?)")
        args.append(invoice_id)
    if return_id is not None:
        filters.append("r.id=?")
        args.append(return_id)
    where = "WHERE " + " AND ".join(filters) if filters else ""
    return con.execute(
        "SELECT r.id, r.number, r.kind, r.return_date, s.name, r.total, r.reason, "
        "EXISTS (SELECT 1 FROM purchase_returns x WHERE x.reverses_id = r.id) FROM purchase_returns r "
        f"JOIN suppliers s ON s.id = r.supplier_id {where} ORDER BY r.id DESC", args).fetchall()
