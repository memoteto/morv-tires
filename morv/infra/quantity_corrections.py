"""Corrects a posted sale/purchase quantity: shortage reclass, direct issue, restore or re-split layer.

Three independent paths; see morv/infra/db/migrations/0087_quantity_corrections.sql.
"""
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import date

from morv.core import costing, inventory_nrv
from morv.core.money import fmt
from morv.infra import inventory, inventory_writedowns, ledger, posting_day, stock_asof
from morv.infra.db.connection import transaction
from morv.infra.users import audit, has_permission, is_active_manager

PERMISSION = "sales.correct_quantity"
PURCHASE_PERMISSION = "purchases.correct_quantity"
# Tires, batteries and accessories; services carry no stock cost and have no path here at all.
SUPPORTED_KINDS = ("tire", "battery", "accessory")
# What a busy or nested connection raises; the dialog shows it instead of leaving the button dead.
STORAGE_ERRORS = (sqlite3.Error, RuntimeError)
SHORTAGE_ACCOUNT = "5270"


class CorrectionError(ValueError):
    """Correction refused, with a message fit to show."""


@dataclass(frozen=True)
class Candidate:
    adjustment_id: int
    adjustment_line_id: int
    number: str
    adjust_date: str
    qty: int
    net_cost: int
    reason: str


@dataclass(frozen=True)
class Preview:
    sale_id: int
    sale_number: str
    sale_date: str
    line_no: int
    item_id: int
    item_name: str
    recorded_qty: int
    corrected_before: int
    qty: int
    line_value: int
    adjustment_id: int
    adjustment_line_id: int
    adjustment_number: str
    adjustment_date: str
    amount: int
    released: int
    cogs_account: str
    adjustment_reason: str
    posting_date: str
    item_kind: str

    @property
    def period_differs(self) -> bool:
        """The entry lands in another month than the invoice or the shortage: needs an explicit choice and OK."""
        return posting_day.period_differs(self.posting_date, self.sale_date, self.adjustment_date)

    @property
    def effective_after(self) -> int:
        return self.recorded_qty + self.corrected_before + self.qty

    @property
    def entry_lines(self) -> list:
        return [(self.cogs_account, self.amount, 0), (SHORTAGE_ACCOUNT, 0, self.amount)]


@dataclass(frozen=True)
class Posted:
    id: int
    number: str
    amount: int
    replayed: bool


def available(con: sqlite3.Connection) -> bool:
    """False on schemas older than 0087, which tests still use to seed pre-upgrade data."""
    return inventory.has_table(con, "quantity_corrections")


def _require(con, by) -> None:
    if by is None or not has_permission(con, by, PERMISSION) or not is_active_manager(con, by):
        raise CorrectionError("تصحيح كمية البيع للمدير فقط")


def _digest(*parts) -> str:
    return hashlib.sha256(json.dumps(list(parts), ensure_ascii=False).encode("utf-8")).hexdigest()


def _line(con, sale_line_id: int) -> tuple:
    row = con.execute(
        "SELECT l.id, l.sale_id, l.line_no, l.item_id, l.qty, l.net_total, s.number, s.sale_date, i.kind, "
        "coalesce(l.item_name, i.name) FROM sale_lines l JOIN sales s ON s.id = l.sale_id "
        "JOIN items i ON i.id = l.item_id WHERE l.id=?", (sale_line_id,)).fetchone()
    if not row:
        raise CorrectionError("صنف الفاتورة غير موجود")
    return row


def _adjustment_line(con, adjustment_line_id: int) -> tuple:
    row = con.execute(
        "SELECT a.id, a.adjustment_id, a.item_id, a.direction, a.qty, a.value, h.number, h.adjust_date, h.kind, "
        "h.journal_entry_id FROM stock_adjustment_lines a JOIN stock_adjustments h ON h.id = a.adjustment_id "
        "WHERE a.id=?", (adjustment_line_id,)).fetchone()
    if not row:
        raise CorrectionError("صنف تسوية الجرد غير موجود")
    return row


def _released(con, adjustment_line_id: int) -> int:
    if not inventory.has_release(con):
        return 0
    return con.execute("SELECT coalesce(sum(writedown_released), 0) FROM cost_allocations WHERE adjustment_line_id=?",
                       (adjustment_line_id,)).fetchone()[0]


def _used_qty(con, adjustment_line_id: int) -> int:
    return con.execute("SELECT coalesce(sum(qty), 0) FROM active_quantity_corrections WHERE adjustment_line_id=?",
                       (adjustment_line_id,)).fetchone()[0]


def _used_amount_for_adjustment(con, adjustment_id: int) -> int:
    return con.execute("SELECT coalesce(sum(amount), 0) FROM active_quantity_corrections WHERE adjustment_id=?",
                       (adjustment_id,)).fetchone()[0]


def _booked_on_shortage(con, entry_id: int) -> int:
    return con.execute("SELECT coalesce(sum(debit - credit), 0) FROM journal_lines WHERE entry_id=? AND account_code=?",
                       (entry_id, SHORTAGE_ACCOUNT)).fetchone()[0]


def _reversed(con, adjustment_id: int) -> bool:
    return bool(con.execute("SELECT 1 FROM stock_adjustments WHERE reverses_id=?", (adjustment_id,)).fetchone())


def _today() -> str:
    return date.today().isoformat()


def _posting_day(con, requested: str | None, *floors: str) -> str:
    return posting_day.resolve(con, requested, *floors, today=_today(), error=CorrectionError)


def _last_sale_correction_day(con, sale_line_id: int, adjustment_line_id: int | None = None) -> str:
    return con.execute("SELECT coalesce(max(posting_date), '') FROM quantity_corrections "
                       "WHERE sale_line_id=? OR adjustment_line_id=?", (sale_line_id, adjustment_line_id)).fetchone()[0]


def _last_purchase_correction_day(con, purchase_line_id: int) -> str:
    return con.execute("SELECT coalesce(max(posting_date), '') FROM quantity_corrections WHERE purchase_line_id=?",
                       (purchase_line_id,)).fetchone()[0]


def _require_purchase_untouched(con, purchase_line_id: int, layer_id: int) -> None:
    if (stock_asof.purchase_layer_touched(con, purchase_line_id, layer_id) or
            inventory_writedowns.last_valuation(con, layer_id) or
            con.execute("SELECT writedown_remaining FROM cost_layers WHERE id=?", (layer_id,)).fetchone()[0]):
        raise CorrectionError("استُهلك جزء من الدفعة أو تغيرت حركتها أو قُيّمت تكلفتها؛ لا تصحيح آمن لتكلفتها")


def _require_dated_parts(con, layer_parts, lot_parts, day: str) -> None:
    for layer_id, *_rest in layer_parts:
        try:
            inventory.require_not_valued_after(con, layer_id, day)
        except inventory.StockError as e:
            raise CorrectionError(str(e)) from e
        if (stock_asof.latest_layer_movement(con, layer_id) or "") > day:
            raise CorrectionError("توجد حركة لاحقة على طبقة التكلفة؛ اختر تاريخ ترحيل لا يسبقها")
    for lot_id, *_rest in lot_parts:
        if (stock_asof.latest_lot_movement(con, lot_id) or "") > day:
            raise CorrectionError("توجد حركة لاحقة على الدفعة؛ اختر تاريخ ترحيل لا يسبقها")


def _check_locks(con, *days: str) -> None:
    locked = ledger.locked_through(con)
    if locked and any(d <= locked for d in days):
        raise CorrectionError("تاريخ الفاتورة أو التسوية داخل فترة مقفلة؛ لا تُنقل التكلفة تلقائيًا إلى فترة أخرى، "
                              "وتلزم معالجة محاسبية معتمدة")


def candidates(con: sqlite3.Connection, sale_line_id: int) -> list[Candidate]:
    """Unused, unreversed shortage lines of the same item dated on or after the sale, linkable whole."""
    _, _, _, item_id, _, _, _, sale_date, kind, _ = _line(con, sale_line_id)
    if kind not in SUPPORTED_KINDS:
        return []
    return [Candidate(adj_id, line_id, number, day, qty, value - _released(con, line_id), reason)
            for line_id, adj_id, qty, value, number, day, reason in con.execute(
                "SELECT a.id, a.adjustment_id, a.qty, a.value, h.number, h.adjust_date, h.reason "
                "FROM stock_adjustment_lines a JOIN stock_adjustments h ON h.id = a.adjustment_id "
                "WHERE a.item_id=? AND a.direction='loss' AND h.kind='adjustment' AND h.adjust_date >= ? "
                "AND NOT EXISTS (SELECT 1 FROM stock_adjustments r WHERE r.reverses_id = h.id) "
                "AND NOT EXISTS (SELECT 1 FROM active_quantity_corrections c WHERE c.adjustment_line_id = a.id) "
                "ORDER BY h.adjust_date DESC, a.id DESC", (item_id, sale_date)).fetchall()]


def preview(con: sqlite3.Connection, sale_line_id: int, adjustment_line_id: int,
            posting_date: str | None = None) -> Preview:
    """What a post would book, read-only; refuses what the post refuses, locks included."""
    _, sale_id, line_no, item_id, recorded, net_total, number, sale_date, kind, name = _line(con, sale_line_id)
    cogs = inventory.COGS_ACCOUNTS.get(kind)
    if not cogs:
        raise CorrectionError("الصنف غير مخزّن؛ لا تكلفة لتصنيفها")
    if con.execute("SELECT 1 FROM sale_return_lines WHERE sale_line_id=?", (sale_line_id,)).fetchone():
        raise CorrectionError("الصنف عليه مرتجع؛ لا يُصحَّح بعده")
    if inventory.has_column(con, "defective_disposal_lines", "sale_line_id") and con.execute(
            "SELECT 1 FROM defective_disposal_lines WHERE sale_line_id=?", (sale_line_id,)).fetchone():
        raise CorrectionError("الصنف بيع من مخزون معيب؛ التصحيح غير مدعوم له")
    adj_line, adj_id, adj_item, direction, qty, value, adj_number, adj_date, adj_kind, entry_id = \
        _adjustment_line(con, adjustment_line_id)
    if adj_kind != "adjustment" or direction != "loss":
        raise CorrectionError("صنف التسوية ليس عجزًا مرحّلًا")
    if adj_item != item_id:
        raise CorrectionError("صنف التسوية لا يطابق صنف الفاتورة")
    if adj_date < sale_date:
        raise CorrectionError("تسوية الجرد سابقة لتاريخ البيع؛ لا تفسّر وحدة بيعت بعدها ولا تُربط دون معالجة محاسبية موثقة")
    if _reversed(con, adj_id):
        raise CorrectionError("تسوية الجرد معكوسة؛ لا تُربط بتصحيح")
    if _used_qty(con, adjustment_line_id):
        raise CorrectionError("صنف التسوية مرتبط بتصحيح فعّال؛ لا يُستعمل مرتين")
    _check_locks(con, sale_date, adj_date)
    day = _posting_day(con, posting_date, sale_date, adj_date)
    after = _last_sale_correction_day(con, sale_line_id, adjustment_line_id)
    if day < after:
        raise CorrectionError(f"تاريخ الترحيل يسبق آخر عكس أو تصحيح مرتبط بالصنف أو التسوية نفسها ({after}); اختر تاريخًا لا يسبقه")
    released = _released(con, adjustment_line_id)
    amount = value - released
    if amount <= 0:
        raise CorrectionError("لا مبلغ مرحّل إلى 5270 لهذه التسوية؛ لا شيء يُعاد تصنيفه")
    if _used_amount_for_adjustment(con, adj_id) + amount > _booked_on_shortage(con, entry_id):
        raise CorrectionError("المبلغ يتجاوز ما رُحّل فعلًا إلى 5270 في قيد التسوية")
    corrected = con.execute("SELECT added_qty FROM sale_line_quantities WHERE sale_line_id=?",
                            (sale_line_id,)).fetchone()[0]
    reason = con.execute("SELECT reason FROM stock_adjustments WHERE id=?", (adj_id,)).fetchone()[0]
    return Preview(sale_id, number, sale_date, line_no, item_id, name, recorded, corrected, qty, net_total, adj_id,
                   adjustment_line_id, adj_number, adj_date, amount, released, cogs, reason, day, kind)


def post_correction(con: sqlite3.Connection, by, *, request_key: str, sale_line_id: int, adjustment_line_id: int,
                    reason: str, expected_amount: int, expected_qty: int, expected_effective_before: int,
                    reference: str | None = None, confirmed_same_sale: bool = False,
                    posting_date: str | None = None, period_effect_confirmed: bool = False) -> Posted:
    _require(con, by)
    key = (request_key or "").strip()
    if len(key) < 8:
        raise CorrectionError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise CorrectionError("سبب التصحيح مطلوب")
    reference = (reference or "").strip() or None
    if reference and len(reference) > 200:
        raise CorrectionError("المرجع أطول من المسموح")
    if confirmed_same_sale is not True:
        raise CorrectionError("يلزم تأكيد المدير أن التسوية تخص هذا البيع نفسه")
    digest = _digest("correction", sale_line_id, adjustment_line_id, reason, reference, posting_date)
    with transaction(con):
        _require(con, by)
        old = con.execute("SELECT id, number, amount, payload_hash FROM quantity_corrections "
                          "WHERE request_key=?", (key,)).fetchone()
        if old:
            if old[3] != digest:
                raise CorrectionError("مفتاح الطلب سبق استخدامه لتصحيح بمحتوى مختلف")
            return Posted(old[0], old[1], old[2], True)
        p = preview(con, sale_line_id, adjustment_line_id, posting_date)
        if (expected_amount, expected_qty, expected_effective_before) != (
                p.amount, p.qty, p.recorded_qty + p.corrected_before):
            raise CorrectionError("تغيّرت بيانات الصنف أو التسوية أو التكلفة؛ راجع المعاينة ثم أكّد من جديد")
        day = p.posting_date
        posting_day.require_period_choice(posting_date, day, (p.sale_date, p.adjustment_date), period_effect_confirmed,
                                          CorrectionError)
        new_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM quantity_corrections").fetchone()[0]
        number = f"SQC-{new_id:06d}"
        try:
            entry_id = ledger.post_entry(con, by, day, "sale_quantity_correction", new_id,
                                         f"تصحيح كمية بيع {number} · فاتورة {p.sale_number}: {reason}", p.entry_lines)
        except ledger.LedgerError as e:
            raise CorrectionError(str(e)) from e
        con.execute(
            "INSERT INTO quantity_corrections (id, number, request_key, payload_hash, kind, doc_type, path, "
            "direction, sale_id, sale_line_id, item_id, item_kind, adjustment_id, adjustment_line_id, qty, amount, "
            "cogs_account, reason, reference, confirmed_same_doc, correction_date, posting_date, journal_entry_id, "
            "user_id) VALUES (?,?,?,?,'correction','sale','adjustment_link','increase',?,?,?,?,?,?,?,?,?,?,?,1,?,?,?,?)",
            (new_id, number, key, digest, p.sale_id, sale_line_id, p.item_id, p.item_kind, p.adjustment_id,
             adjustment_line_id, p.qty, p.amount, p.cogs_account, reason, reference, _today(), day, entry_id, by.id))
        audit(con, by, "sale.qty_correct", "sale_quantity_correction", new_id,
              f"{number} · {p.sale_number} صنف {p.line_no} · +{p.qty} · {fmt(p.amount)} · {p.adjustment_number}")
    return Posted(new_id, number, p.amount, False)


@dataclass(frozen=True)
class ReversalPreview:
    correction_id: int
    number: str
    sale_number: str
    line_no: int
    qty: int
    amount: int
    recorded_qty: int
    effective_now: int
    original_posting_date: str
    posting_date: str
    sale_date: str
    adjustment_date: str

    @property
    def effective_after(self) -> int:
        return self.effective_now - self.qty

    @property
    def period_differs(self) -> bool:
        return posting_day.period_differs(self.posting_date, self.original_posting_date)


def reversal_preview(con: sqlite3.Connection, correction_id: int, posting_date: str | None = None) -> ReversalPreview:
    """What a reversal leaves on the line and the day it posts; refuses what the reversal refuses."""
    src = con.execute(
        "SELECT c.number, c.kind, c.sale_id, c.sale_line_id, c.adjustment_id, c.qty, c.amount, c.posting_date, "
        "l.line_no, q.recorded_qty, q.effective_qty, s.number, s.sale_date, h.adjust_date "
        "FROM quantity_corrections c JOIN sale_lines l ON l.id = c.sale_line_id "
        "JOIN sale_line_quantities q ON q.sale_line_id = c.sale_line_id JOIN sales s ON s.id = c.sale_id "
        "JOIN stock_adjustments h ON h.id = c.adjustment_id WHERE c.id=?", (correction_id,)).fetchone()
    if not src or src[1] != "correction":
        raise CorrectionError("تصحيح الكمية غير موجود")
    if con.execute("SELECT 1 FROM quantity_corrections WHERE reverses_id=?", (correction_id,)).fetchone():
        raise CorrectionError("التصحيح معكوس سابقًا")
    if con.execute("SELECT 1 FROM sale_return_lines WHERE sale_line_id=?", (src[3],)).fetchone():
        raise CorrectionError("الصنف المباع عليه مرتجع؛ لا يُعكس التصحيح")
    # adjustment_link corrections are always 'increase'; reversing removes units, same guard as a direct decrease,
    # against the actual open warranty count, never net_qty.
    if src[10] - src[5] < 1:
        raise CorrectionError("الكمية بعد العكس يجب ألا تقل عن وحدة واحدة")
    item_kind = con.execute("SELECT i.kind FROM sale_lines l JOIN items i ON i.id=l.item_id WHERE l.id=?",
                            (src[3],)).fetchone()[0]
    if item_kind == "battery" and _open_warranties(con, src[3]) > src[10] - src[5]:
        raise CorrectionError("عكس الزيادة يتعارض مع ضمان مسجّل على وحدات هذا الصنف؛ أغلق الضمان الزائد أولًا")
    # The sale's or the shortage's month may be closed by now: the mirror entry posts on an open day after the
    # correction, never inside a closed period, so a wrong link is never trapped by a later lock.
    day = _posting_day(con, posting_date, src[12], src[13], src[7], _last_sale_correction_day(con, src[3]))
    return ReversalPreview(correction_id, src[0], src[11], src[8], src[5], src[6], src[9], src[10], src[7], day,
                           src[12], src[13])


def reverse_correction(con: sqlite3.Connection, by, *, request_key: str, correction_id: int, reason: str,
                       expected_effective_after: int, confirmed_wrong_link: bool = False,
                       posting_date: str | None = None, period_effect_confirmed: bool = False) -> Posted:
    """Undoes a proven wrong link by a mirror entry on a posting day; refused once the line has a return.

    The manager confirms the quantity the line is left with; if it changed since, the reversal is refused.
    """
    _require(con, by)
    key = (request_key or "").strip()
    if len(key) < 8:
        raise CorrectionError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise CorrectionError("سبب العكس مطلوب")
    if confirmed_wrong_link is not True:
        raise CorrectionError("يلزم تأكيد أن الارتباط خاطئ وأن الكمية الفعلية تساوي المتبقية بعد العكس")
    digest = _digest("reversal", correction_id, reason, posting_date)
    with transaction(con):
        _require(con, by)
        old = con.execute("SELECT id, number, amount, payload_hash FROM quantity_corrections "
                          "WHERE request_key=?", (key,)).fetchone()
        if old:
            if old[3] != digest:
                raise CorrectionError("مفتاح الطلب سبق استخدامه لعكس بمحتوى مختلف")
            return Posted(old[0], old[1], old[2], True)
        p = reversal_preview(con, correction_id, posting_date)
        if p.effective_after != expected_effective_after:
            raise CorrectionError(f"الكمية المتبقية بعد العكس {p.effective_after} وليست {expected_effective_after}؛ "
                                  "تغيّرت بيانات الصنف، راجع ثم أكّد من جديد")
        posting_day.require_period_choice(posting_date, p.posting_date, (p.original_posting_date,),
                                          period_effect_confirmed, CorrectionError)
        src = con.execute(
            "SELECT id, number, kind, sale_id, sale_line_id, item_id, adjustment_id, adjustment_line_id, qty, amount, "
            "cogs_account, item_kind FROM quantity_corrections WHERE id=?", (correction_id,)).fetchone()
        day = p.posting_date
        new_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM quantity_corrections").fetchone()[0]
        number = f"SQR-{new_id:06d}"
        try:
            entry_id = ledger.post_entry(con, by, day, "sale_quantity_correction", new_id,
                                         f"عكس تصحيح كمية بيع {src[1]}: {reason}",
                                         [(SHORTAGE_ACCOUNT, src[9], 0), (src[10], 0, src[9])])
        except ledger.LedgerError as e:
            raise CorrectionError(str(e)) from e
        con.execute(
            "INSERT INTO quantity_corrections (id, number, request_key, payload_hash, kind, doc_type, path, "
            "direction, sale_id, sale_line_id, item_id, item_kind, adjustment_id, adjustment_line_id, qty, amount, "
            "cogs_account, reason, confirmed_same_doc, confirmed_wrong_link, correction_date, posting_date, "
            "reverses_id, journal_entry_id, user_id) "
            "VALUES (?,?,?,?,'reversal','sale','adjustment_link','increase',?,?,?,?,?,?,?,?,?,?,1,1,?,?,?,?,?)",
            (new_id, number, key, digest, src[3], src[4], src[5], src[11], src[6], src[7], src[8], src[9], src[10],
             reason, _today(), day, correction_id, entry_id, by.id))
        audit(con, by, "sale.qty_correct.reverse", "sale_quantity_correction", new_id, f"{number} عكس {src[1]}")
    return Posted(new_id, number, src[9], False)


def sale_line_item(con: sqlite3.Connection, sale_line_id: int) -> int | None:
    """The line's item_id, for a UI that needs it (a DOT pick) without its own SQL."""
    row = con.execute("SELECT item_id FROM sale_lines WHERE id=?", (sale_line_id,)).fetchone()
    return row[0] if row else None


def effective_sale_qty(con: sqlite3.Connection, sale_line_id: int) -> int:
    """A fresh read of the line's current effective quantity, for a UI to show without caching it itself."""
    row = con.execute("SELECT effective_qty FROM sale_line_quantities WHERE sale_line_id=?",
                      (sale_line_id,)).fetchone()
    return row[0] if row else 0


def sale_line_kinds(con: sqlite3.Connection, sale_id: int) -> dict[int, str]:
    """Maps each of a sale's line ids to its item's kind, so a UI can filter without its own SQL."""
    return dict(con.execute(
        "SELECT l.id, i.kind FROM sale_lines l JOIN items i ON i.id = l.item_id WHERE l.sale_id=?", (sale_id,)))


def purchase_quantity_cost(con, purchase_line_id: int) -> tuple[int, int]:
    qty, cost = con.execute(
        "SELECT q.effective_qty, k.cost_total FROM purchase_line_quantities q "
        "JOIN cost_layers k ON k.purchase_line_id=q.purchase_line_id WHERE q.purchase_line_id=?",
        (purchase_line_id,)).fetchone()
    return qty, costing.slice_cost(cost, qty, 1)


def history_delta(row) -> int:
    return row[4] if (row[2] == "correction") == (row[11] == "increase") else -row[4]


def purchase_line_kinds(con: sqlite3.Connection, invoice_id: int) -> dict[int, str]:
    """Maps each of an invoice's line ids to its item's kind, so a UI can filter without its own SQL."""
    return dict(con.execute(
        "SELECT l.id, i.kind FROM purchase_lines l JOIN items i ON i.id = l.item_id WHERE l.invoice_id=?",
        (invoice_id,)))


def history(con: sqlite3.Connection, sale_id: int) -> list[tuple]:
    """History ending with the reversed flag and original direction; the invoice itself is unchanged."""
    if not available(con):
        return []
    return con.execute(
        "SELECT c.id, c.number, c.kind, l.line_no, c.qty, c.amount, c.path, h.number, c.posting_date, c.reason, "
        "EXISTS(SELECT 1 FROM quantity_corrections r WHERE r.reverses_id = c.id), c.direction FROM quantity_corrections c "
        "JOIN sale_lines l ON l.id = c.sale_line_id LEFT JOIN stock_adjustments h ON h.id = c.adjustment_id "
        "WHERE c.sale_id=? ORDER BY c.id", (sale_id,)).fetchall()


# ---------------------------------------------------------------------------------------------------------------
# direct: a sale increase (a fresh stock issue, no prior shortage document) or a sale decrease (units returned to
# the original issue's own allocations and lots, at their original cost, writedown included). Never mixed with
# adjustment_link; a reversal always restores what its own stock_issues row moved, by reading that row's own
# cost_allocations/stock_movements back, the same idiom stock_adjustments.reverse_adjustment already uses.
# ---------------------------------------------------------------------------------------------------------------

def _require_purchase(con, by) -> None:
    if by is None or not has_permission(con, by, PURCHASE_PERMISSION) or not is_active_manager(con, by):
        raise CorrectionError("تصحيح كمية الشراء للمدير فقط")


@dataclass(frozen=True)
class DirectPreview:
    sale_id: int
    sale_number: str
    sale_date: str
    line_no: int
    item_id: int
    item_name: str
    item_kind: str
    cogs_account: str
    recorded_qty: int
    corrected_before: int
    direction: str
    qty: int
    amount: int
    released: int
    issue_id: int
    posting_date: str
    entry_lines: tuple

    @property
    def net_cogs(self) -> int:
        return sum(d - c for account, d, c in self.entry_lines if account == self.cogs_account)

    @property
    def effective_before(self) -> int:
        return self.recorded_qty + self.corrected_before

    @property
    def effective_after(self) -> int:
        return self.effective_before + (self.qty if self.direction == "increase" else -self.qty)

    @property
    def period_differs(self) -> bool:
        return posting_day.period_differs(self.posting_date, self.sale_date)


def _issue_slices(con, issue_id: int) -> tuple:
    """(layers, lots) of one stock_issues row, in consumption order; the one place both paths read it."""
    released = "writedown_released" if inventory.has_release(con) else "0"
    layers = [(r[0], r[1], r[2], r[3]) for r in con.execute(
        f"SELECT layer_id, qty, cost, {released} FROM cost_allocations WHERE issue_id=? ORDER BY id", (issue_id,))]
    lots = [(r[0], -r[1], 0) for r in con.execute(
        "SELECT lot_id, qty FROM stock_movements WHERE issue_id=? ORDER BY id", (issue_id,))]
    return layers, lots


def _already_direct_decreased(con, sale_line_id: int) -> int:
    return con.execute("SELECT coalesce(sum(qty), 0) FROM active_quantity_corrections WHERE doc_type='sale' "
                       "AND path='direct' AND direction='decrease' AND sale_line_id=?", (sale_line_id,)).fetchone()[0]


def _open_warranties(con, sale_line_id: int) -> int:
    """Actual open (not closed by a return) serial warranties on this line — never a stand-in for net_qty."""
    return con.execute("SELECT count(*) FROM battery_warranties WHERE sale_line_id=? AND closed_return_id IS NULL",
                       (sale_line_id,)).fetchone()[0]


def _original_issue(con, sale_id: int, sale_line_id: int) -> int:
    row = con.execute("SELECT id FROM stock_issues WHERE source_type='sale' AND source_id=? AND source_line_id=?",
                      (sale_id, sale_line_id)).fetchone()
    if not row:
        raise CorrectionError("لا يوجد صرف مخزون أصلي لهذا الصنف")
    return row[0]


def _decrease_plan(con, cogs_account, issue_id, done, qty, day):
    layers, lots = _issue_slices(con, issue_id)
    layer_take = inventory_nrv.return_parts(layers, done, qty)
    lot_take = costing.take_units(lots, done, qty) if lots else []
    _require_dated_parts(con, layer_take, lot_take, day)
    amount = sum(c for _, _, c, _ in layer_take)
    released = sum(r for _, _, _, r in layer_take)
    restores = []
    for layer_id, q, c, r in layer_take:
        valuation = inventory_writedowns.latest_valuation(con, layer_id, day) if inventory.has_release(con) else None
        restores.append((layer_id, q, c, r, inventory_nrv.restore_on_return(c, q, r, valuation)))
    restored = sum(rs.restored for *_x, rs in restores)
    entry = [(inventory.INVENTORY_ACCOUNT, amount, 0)]
    if amount - released:
        entry.append((cogs_account, 0, amount - released))
    if restored:
        entry.append((inventory_writedowns.ALLOWANCE, 0, restored))
    pnl = released - restored
    if pnl:
        entry.append((inventory_writedowns.LOSS, 0, pnl) if pnl > 0 else (inventory_writedowns.LOSS, -pnl, 0))
    return amount, released, tuple(entry), lot_take, restores


def preview_direct(con: sqlite3.Connection, sale_line_id: int, target_qty: int,
                   posting_date: str | None = None, picks: dict | None = None) -> DirectPreview:
    """What a direct correction would book, read-only; refuses what the post refuses, locks included.

    target_qty is the manager's whole corrected quantity for the line, never a delta: direction and the
    delta are always derived here from a fresh read of the line's current effective quantity, the same
    pattern preview_purchase already uses, so a concurrent change never silently compounds onto a delta
    computed earlier from stale data — the line always ends at exactly target_qty, or the call is refused.

    picks chooses a non-oldest DOT lot for an increase, through the same mechanism and permission an
    ordinary sale issue uses; the cost itself still follows the usual FIFO cost-layer order, unaffected by
    which physical lot is picked.
    """
    if type(target_qty) is not int or target_qty < 1:
        raise CorrectionError("الكمية الصحيحة يجب ألا تقل عن وحدة واحدة")
    _, sale_id, line_no, item_id, recorded, _net_total, number, sale_date, kind, name = _line(con, sale_line_id)
    cogs = inventory.COGS_ACCOUNTS.get(kind)
    if not cogs:
        raise CorrectionError("الصنف غير مخزّن؛ لا تكلفة لتصنيفها")
    if con.execute("SELECT 1 FROM sale_return_lines WHERE sale_line_id=?", (sale_line_id,)).fetchone():
        raise CorrectionError("الصنف عليه مرتجع؛ لا يُصحَّح بعده")
    if inventory.has_column(con, "defective_disposal_lines", "sale_line_id") and con.execute(
            "SELECT 1 FROM defective_disposal_lines WHERE sale_line_id=?", (sale_line_id,)).fetchone():
        raise CorrectionError("الصنف بيع من مخزون معيب؛ التصحيح غير مدعوم له")
    corrected = con.execute("SELECT added_qty FROM sale_line_quantities WHERE sale_line_id=?",
                            (sale_line_id,)).fetchone()[0]
    effective_before = recorded + corrected
    if target_qty == effective_before:
        raise CorrectionError("لا تغيير في الكمية؛ لا داعي للتصحيح")
    direction = "increase" if target_qty > effective_before else "decrease"
    qty = abs(target_qty - effective_before)
    _check_locks(con, sale_date)
    day = _posting_day(con, posting_date, sale_date, _last_sale_correction_day(con, sale_line_id))
    issue_id = _original_issue(con, sale_id, sale_line_id)
    if direction == "increase":
        try:
            inventory.require_history(con, item_id, day, qty)
            inventory.suggest_lots(con, item_id, qty, day)
            if picks:
                inventory.check_picks(con, item_id, qty, picks, day)
            layers, alloc = inventory.dated_fifo(con, item_id, qty, day)
            amount = sum(c for _, _, c in alloc)
            released = sum(inventory.plan_release(layers, alloc))
            entry = tuple(inventory.consumption_lines(cogs, amount, released))
        except inventory.StockError as e:
            raise CorrectionError(str(e)) from e
        return DirectPreview(sale_id, number, sale_date, line_no, item_id, name, kind, cogs, recorded, corrected,
                             direction, qty, amount, released, issue_id, day, entry)
    done = _already_direct_decreased(con, sale_line_id)
    if done + qty > recorded:
        raise CorrectionError(f"المتاح للنقص من هذا الصرف {recorded - done} فقط")
    amount, released, entry, _lots, _restores = _decrease_plan(con, cogs, issue_id, done, qty, day)
    # The actual open warranty count, never net_qty (units still with the customer): a customer who never
    # registered a warranty on units they still hold must not be blocked as if one existed.
    if kind == "battery" and _open_warranties(con, sale_line_id) > target_qty:
        raise CorrectionError("نقص الكمية يتعارض مع ضمان مسجّل على وحدات هذا الصنف؛ أغلق الضمان الزائد أولًا")
    return DirectPreview(sale_id, number, sale_date, line_no, item_id, name, kind, cogs, recorded, corrected,
                         direction, qty, amount, released, issue_id, day, entry)


def post_direct_correction(con: sqlite3.Connection, by, *, request_key: str, sale_line_id: int, target_qty: int,
                           reason: str, expected_amount: int, expected_direction: str,
                           expected_effective_before: int, expected_entry_lines: tuple,
                           reference: str | None = None, posting_date: str | None = None,
                           period_effect_confirmed: bool = False, picks: dict | None = None,
                           pick_reason: str | None = None) -> Posted:
    """target_qty is the manager's whole corrected quantity, resolved against the line's live state inside
    this one transaction, so a concurrent change is always reflected exactly once, never compounded; see
    preview_direct. expected_direction and expected_amount still guard against posting a materially
    different movement (a flipped direction, or a different FIFO cost) than what the manager last saw."""
    _require(con, by)
    key = (request_key or "").strip()
    if len(key) < 8:
        raise CorrectionError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise CorrectionError("سبب التصحيح مطلوب")
    reference = (reference or "").strip() or None
    if reference and len(reference) > 200:
        raise CorrectionError("المرجع أطول من المسموح")
    digest = _digest("direct", sale_line_id, target_qty, reason, reference, posting_date,
                     tuple(sorted((picks or {}).items())), (pick_reason or "").strip())
    with transaction(con):
        _require(con, by)
        old = con.execute("SELECT id, number, amount, payload_hash FROM quantity_corrections WHERE request_key=?",
                          (key,)).fetchone()
        if old:
            if old[3] != digest:
                raise CorrectionError("مفتاح الطلب سبق استخدامه لتصحيح بمحتوى مختلف")
            return Posted(old[0], old[1], old[2], True)
        p = preview_direct(con, sale_line_id, target_qty, posting_date, picks)
        if (expected_amount, expected_direction, expected_effective_before, expected_entry_lines) != (
                p.amount, p.direction, p.effective_before, p.entry_lines):
            raise CorrectionError("تغيّرت بيانات الصنف أو التكلفة؛ راجع المعاينة ثم أكّد من جديد")
        day = p.posting_date
        posting_day.require_period_choice(posting_date, day, (p.sale_date,), period_effect_confirmed, CorrectionError)
        new_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM quantity_corrections").fetchone()[0]
        number = f"SQC-{new_id:06d}"
        direction, qty = p.direction, p.qty
        if direction == "increase":
            try:
                result = inventory.issue_in_tx(con, by, p.item_id, qty, source_type="quantity_correction",
                                               source_id=new_id, source_line_id=sale_line_id, issue_date=day,
                                               picks=picks, reason=pick_reason)
            except inventory.StockError as e:
                raise CorrectionError(str(e)) from e
            entry_id = con.execute("SELECT journal_entry_id FROM stock_issues WHERE id=?",
                                   (result.issue_id,)).fetchone()[0]
            amount, stock_issue_id = result.cost_total, result.issue_id
        else:
            done = _already_direct_decreased(con, sale_line_id)
            amount, _released, entry, lot_take, restores = _decrease_plan(
                con, p.cogs_account, p.issue_id, done, qty, day)
            try:
                entry_id = ledger.post_entry(con, by, day, "quantity_correction", new_id,
                                             f"تصحيح كمية بيع {number} (نقص) · فاتورة {p.sale_number}: {reason}", entry)
            except ledger.LedgerError as e:
                raise CorrectionError(str(e)) from e
            stock_issue_id = p.issue_id
        # The row must exist before any cost_allocations/stock_movements row below can reference it as correction_id.
        con.execute(
            "INSERT INTO quantity_corrections (id, number, request_key, payload_hash, kind, doc_type, path, "
            "direction, sale_id, sale_line_id, item_id, item_kind, stock_issue_id, qty, amount, cogs_account, "
            "reason, reference, confirmed_same_doc, correction_date, posting_date, journal_entry_id, user_id) "
            "VALUES (?,?,?,?,'correction','sale','direct',?,?,?,?,?,?,?,?,?,?,?,1,?,?,?,?)",
            (new_id, number, key, digest, direction, p.sale_id, sale_line_id, p.item_id, p.item_kind, stock_issue_id,
             qty, amount, p.cogs_account, reason, reference, _today(), day, entry_id, by.id))
        if direction == "decrease":
            for lot_id, q, _ in lot_take:
                con.execute("UPDATE stock_lots SET qty_on_hand = qty_on_hand + ? WHERE id=?", (q, lot_id))
                con.execute("INSERT INTO stock_movements (item_id, lot_id, kind, qty, correction_id, user_id) "
                            "VALUES (?,?,'correction_in',?,?,?)", (p.item_id, lot_id, q, new_id, by.id))
            for layer_id, q, c, _r, restore in restores:
                inventory.consume_layer(con, layer_id, -q, -c, -restore.restored, "correction_id", new_id)
        audit(con, by, "sale.qty_correct.direct", "sale_quantity_correction", new_id,
              f"{number} · {p.sale_number} صنف {p.line_no} · {direction} {qty} · {fmt(amount)}")
    return Posted(new_id, number, amount, False)


@dataclass(frozen=True)
class DirectReversalPreview:
    correction_id: int
    number: str
    sale_number: str
    line_no: int
    direction: str
    qty: int
    amount: int
    recorded_qty: int
    effective_now: int
    original_posting_date: str
    posting_date: str
    sale_date: str

    @property
    def effective_after(self) -> int:
        return self.effective_now - self.qty if self.direction == "increase" else self.effective_now + self.qty

    @property
    def period_differs(self) -> bool:
        return posting_day.period_differs(self.posting_date, self.original_posting_date)


def direct_reversal_preview(con: sqlite3.Connection, correction_id: int,
                           posting_date: str | None = None) -> DirectReversalPreview:
    src = con.execute(
        "SELECT c.number, c.kind, c.sale_id, c.sale_line_id, c.direction, c.qty, c.amount, c.posting_date, "
        "l.line_no, q.recorded_qty, q.effective_qty, s.number, s.sale_date "
        "FROM quantity_corrections c JOIN sale_lines l ON l.id = c.sale_line_id "
        "JOIN sale_line_quantities q ON q.sale_line_id = c.sale_line_id JOIN sales s ON s.id = c.sale_id "
        "WHERE c.id=? AND c.path='direct'", (correction_id,)).fetchone()
    if not src or src[1] != "correction":
        raise CorrectionError("تصحيح الكمية غير موجود")
    if con.execute("SELECT 1 FROM quantity_corrections WHERE reverses_id=?", (correction_id,)).fetchone():
        raise CorrectionError("التصحيح معكوس سابقًا")
    if con.execute("SELECT 1 FROM sale_return_lines WHERE sale_line_id=?", (src[3],)).fetchone():
        raise CorrectionError("الصنف المباع عليه مرتجع؛ لا يُعكس التصحيح")
    # Reversing an increase removes units from the line the same way a decrease does; guard it the same way,
    # against the actual open warranty count, never net_qty.
    if src[4] == "increase":
        if src[10] - src[5] < 1:
            raise CorrectionError("الكمية بعد العكس يجب ألا تقل عن وحدة واحدة")
        item_kind = con.execute("SELECT i.kind FROM sale_lines l JOIN items i ON i.id=l.item_id WHERE l.id=?",
                                (src[3],)).fetchone()[0]
        if item_kind == "battery" and _open_warranties(con, src[3]) > src[10] - src[5]:
            raise CorrectionError("عكس الزيادة يتعارض مع ضمان مسجّل على وحدات هذا الصنف؛ أغلق الضمان الزائد أولًا")
    day = _posting_day(con, posting_date, src[12], src[7], _last_sale_correction_day(con, src[3]))
    if src[4] == "decrease" and con.execute(
            "SELECT 1 FROM active_quantity_corrections WHERE sale_line_id=? AND path='direct' "
            "AND direction='decrease' AND id>? LIMIT 1", (src[3], correction_id)).fetchone():
        raise CorrectionError("اعكس أولًا تصحيح النقص اللاحق المرتبط بهذا الصنف")
    _direct_reversal_parts(con, correction_id, day)
    return DirectReversalPreview(correction_id, src[0], src[11], src[8], src[4], src[5], src[6], src[9], src[10],
                                 src[7], day, src[12])


def _direct_reversal_parts(con, correction_id, day):
    direction, issue_id, item_id, entry_id = con.execute(
        "SELECT direction, stock_issue_id, item_id, journal_entry_id FROM quantity_corrections WHERE id=?",
        (correction_id,)).fetchone()
    ref_column = "issue_id" if direction == "increase" else "correction_id"
    ref_id = issue_id if direction == "increase" else correction_id
    rows = con.execute(f"SELECT layer_id, qty, cost, writedown_released, id FROM cost_allocations "
                       f"WHERE {ref_column}=?", (ref_id,)).fetchall()
    lots = con.execute(f"SELECT lot_id, qty FROM stock_movements WHERE {ref_column}=?", (ref_id,)).fetchall()
    _require_dated_parts(con, rows, lots, day)
    for layer_id, q, c, w, allocation_id in rows:
        if con.execute("SELECT 1 FROM inventory_writedown_lines l JOIN inventory_writedowns n ON n.id=l.writedown_id "
                       "WHERE l.layer_id=? AND n.status='posted' AND l.movement_mark>=? LIMIT 1",
                       (layer_id, allocation_id)).fetchone():
            raise CorrectionError("أعيد تقييم طبقة التكلفة بعد التصحيح؛ لا يمكن عكسها بالقيد السابق بأمان")
        if direction == "decrease":
            available, cost, written = con.execute(
                "SELECT qty_remaining, cost_remaining, writedown_remaining FROM cost_layers WHERE id=?",
                (layer_id,)).fetchone()
            free = stock_asof.free_on(con, item_id, day).get(layer_id, 0)
            if (-q > min(available, free) or -c > cost or -w > written or
                    not 0 <= written + w <= cost + c or (available + q == 0) != (cost + c == 0)):
                raise CorrectionError("لم تعد تكلفة الوحدات المستعادة أو رصيدها متاحًا لعكس النقص")
    if direction == "decrease":
        free_lots = stock_asof.free_on(con, item_id, day, lots=True)
        if any(q > free_lots.get(lot_id, 0) for lot_id, q in lots):
            raise CorrectionError("لم تعد الدفعة المستعادة متاحة لعكس النقص")
        try:
            inventory.require_history(con, item_id, day, sum(q for _, q in lots))
        except inventory.StockError as e:
            raise CorrectionError(str(e)) from e
    entry = con.execute("SELECT account_code, credit, debit FROM journal_lines WHERE entry_id=? ORDER BY line_no",
                        (entry_id,)).fetchall()
    return rows, lots, entry


def reverse_direct_correction(con: sqlite3.Connection, by, *, request_key: str, correction_id: int, reason: str,
                              expected_effective_after: int, posting_date: str | None = None,
                              period_effect_confirmed: bool = False) -> Posted:
    """Reads the correction's own stock_issues/cost_allocations rows back and inverts them exactly."""
    _require(con, by)
    key = (request_key or "").strip()
    if len(key) < 8:
        raise CorrectionError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise CorrectionError("سبب العكس مطلوب")
    digest = _digest("direct_reversal", correction_id, reason, posting_date)
    with transaction(con):
        _require(con, by)
        old = con.execute("SELECT id, number, amount, payload_hash FROM quantity_corrections WHERE request_key=?",
                          (key,)).fetchone()
        if old:
            if old[3] != digest:
                raise CorrectionError("مفتاح الطلب سبق استخدامه لعكس بمحتوى مختلف")
            return Posted(old[0], old[1], old[2], True)
        p = direct_reversal_preview(con, correction_id, posting_date)
        if p.effective_after != expected_effective_after:
            raise CorrectionError(f"الكمية المتبقية بعد العكس {p.effective_after} وليست {expected_effective_after}؛ "
                                  "تغيّرت بيانات الصنف، راجع ثم أكّد من جديد")
        posting_day.require_period_choice(posting_date, p.posting_date, (p.original_posting_date,),
                                          period_effect_confirmed, CorrectionError)
        src = con.execute("SELECT id, number, direction, sale_id, sale_line_id, item_id, item_kind, stock_issue_id, "
                          "qty, amount, cogs_account FROM quantity_corrections WHERE id=?",
                          (correction_id,)).fetchone()
        day = p.posting_date
        new_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM quantity_corrections").fetchone()[0]
        number = f"SQR-{new_id:06d}"
        item_id, cogs_account = src[5], src[10]
        rows, lot_rows, entry = _direct_reversal_parts(con, correction_id, day)
        try:
            entry_id = ledger.post_entry(con, by, day, "quantity_correction", new_id,
                                         f"عكس تصحيح كمية بيع {src[1]}: {reason}", entry)
        except ledger.LedgerError as e:
            raise CorrectionError(str(e)) from e
        # The row must exist before any cost_allocations/stock_movements row below can reference it as correction_id.
        con.execute(
            "INSERT INTO quantity_corrections (id, number, request_key, payload_hash, kind, doc_type, path, "
            "direction, sale_id, sale_line_id, item_id, item_kind, stock_issue_id, qty, amount, cogs_account, "
            "reason, confirmed_same_doc, confirmed_wrong_link, correction_date, posting_date, reverses_id, "
            "journal_entry_id, user_id) VALUES (?,?,?,?,'reversal','sale','direct',?,?,?,?,?,?,?,?,?,?,1,1,?,?,?,?,?)",
            (new_id, number, key, digest, src[2], src[3], src[4], src[5], src[6], src[7], src[8], src[9], cogs_account,
             reason, _today(), day, correction_id, entry_id, by.id))
        for lot_id, q in lot_rows:
            delta = -q
            kind = "correction_in" if delta > 0 else "correction_out"
            con.execute("UPDATE stock_lots SET qty_on_hand = qty_on_hand + ? WHERE id=?", (delta, lot_id))
            con.execute("INSERT INTO stock_movements (item_id, lot_id, kind, qty, correction_id, user_id) "
                        "VALUES (?,?,?,?,?,?)", (item_id, lot_id, kind, delta, new_id, by.id))
        for layer_id, q, c, wd, _allocation_id in rows:
            inventory.consume_layer(con, layer_id, -q, -c, -wd, "correction_id", new_id)
        audit(con, by, "sale.qty_correct.direct.reverse", "sale_quantity_correction", new_id, f"{number} عكس {src[1]}")
    return Posted(new_id, number, src[9], False)


# ---------------------------------------------------------------------------------------------------------------
# purchase_layer: re-divides one untouched purchase line's own acquisition cost over a corrected quantity, keeping
# the invoice's recorded total value. No journal entry (nothing has moved value yet); blocked once any part of the
# layer has been consumed, returned, adjusted or written down, since then "untouched" no longer holds.
# ---------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class PurchasePreview:
    invoice_id: int
    invoice_number: str
    received_date: str
    line_no: int
    item_id: int
    item_name: str
    item_kind: str
    cost_layer_id: int
    recorded_qty: int
    new_qty: int
    direction: str
    qty: int
    cost_total: int
    old_unit_cost: int
    new_unit_cost: int
    posting_date: str

    @property
    def period_differs(self) -> bool:
        return posting_day.period_differs(self.posting_date, self.received_date)


def _purchase_line(con, purchase_line_id: int):
    row = con.execute(
        "SELECT l.id, l.invoice_id, l.line_no, l.item_id, l.qty, l.unit_cost, i.kind, inv.number, "
        "inv.received_date, coalesce(l.item_name, i.name) FROM purchase_lines l "
        "JOIN purchase_invoices inv ON inv.id = l.invoice_id JOIN items i ON i.id = l.item_id WHERE l.id=?",
        (purchase_line_id,)).fetchone()
    if not row:
        raise CorrectionError("صنف فاتورة الشراء غير موجود")
    return row


def preview_purchase(con: sqlite3.Connection, purchase_line_id: int, new_qty: int,
                     posting_date: str | None = None) -> PurchasePreview:
    """What a purchase-layer correction would set, read-only; refuses what the post refuses."""
    _pid, invoice_id, line_no, item_id, recorded, _unit_cost, kind, inv_number, received_date, name = \
        _purchase_line(con, purchase_line_id)
    if kind not in SUPPORTED_KINDS:
        raise CorrectionError("الصنف غير مخزّن؛ لا تصحيح كمية له")
    if type(new_qty) is not int or new_qty <= 0:
        raise CorrectionError("الكمية بعد التصحيح عدد صحيح موجب")
    if new_qty == recorded:
        raise CorrectionError("لا تغيير في الكمية؛ لا داعي للتصحيح")
    layer = con.execute("SELECT id, cost_total, writedown_remaining FROM cost_layers WHERE purchase_line_id=?",
                        (purchase_line_id,)).fetchone()
    if not layer:
        raise CorrectionError("لا طبقة تكلفة لهذا الصنف")
    layer_id, cost_total, _writedown_remaining = layer
    # An issue must leave at least one piastre per remaining unit, even after rounding.
    if new_qty > cost_total:
        raise CorrectionError("لا يمكن توزيع التكلفة على الكمية الجديدة بأقل من قرش لكل وحدة")
    if con.execute("SELECT 1 FROM active_quantity_corrections WHERE doc_type='purchase' AND cost_layer_id=?",
                   (layer_id,)).fetchone():
        raise CorrectionError("صنف الشراء مرتبط بتصحيح فعّال آخر")
    _check_locks(con, received_date)
    day = _posting_day(con, posting_date, received_date, _last_purchase_correction_day(con, purchase_line_id))
    _require_purchase_untouched(con, purchase_line_id, layer_id)
    direction = "increase" if new_qty > recorded else "decrease"
    new_unit_cost = costing.slice_cost(cost_total, new_qty, 1)
    return PurchasePreview(invoice_id, inv_number, received_date, line_no, item_id, name, kind, layer_id, recorded,
                           new_qty, direction, abs(new_qty - recorded), cost_total, costing.slice_cost(cost_total, recorded, 1),
                           new_unit_cost, day)


def _purchase_balances(con, layer_id, purchase_line_id, delta):
    con.execute("UPDATE cost_layers SET qty_remaining=qty_remaining+? WHERE id=?", (delta, layer_id))
    con.execute("UPDATE stock_lots SET qty_on_hand=qty_on_hand+? WHERE purchase_line_id=?", (delta, purchase_line_id))


def post_purchase_correction(con: sqlite3.Connection, by, *, request_key: str, purchase_line_id: int, new_qty: int,
                             reason: str, expected_cost_total: int, expected_recorded_qty: int,
                             reference: str | None = None, posting_date: str | None = None,
                             period_effect_confirmed: bool = False) -> Posted:
    _require_purchase(con, by)
    key = (request_key or "").strip()
    if len(key) < 8:
        raise CorrectionError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise CorrectionError("سبب التصحيح مطلوب")
    reference = (reference or "").strip() or None
    if reference and len(reference) > 200:
        raise CorrectionError("المرجع أطول من المسموح")
    digest = _digest("purchase_layer", purchase_line_id, new_qty, reason, reference, posting_date)
    with transaction(con):
        _require_purchase(con, by)
        old = con.execute("SELECT id, number, amount, payload_hash FROM quantity_corrections WHERE request_key=?",
                          (key,)).fetchone()
        if old:
            if old[3] != digest:
                raise CorrectionError("مفتاح الطلب سبق استخدامه لتصحيح بمحتوى مختلف")
            return Posted(old[0], old[1], old[2], True)
        p = preview_purchase(con, purchase_line_id, new_qty, posting_date)
        if (expected_cost_total, expected_recorded_qty) != (p.cost_total, p.recorded_qty):
            raise CorrectionError("تغيّرت بيانات صنف الشراء؛ راجع المعاينة ثم أكّد من جديد")
        day = p.posting_date
        posting_day.require_period_choice(posting_date, day, (p.received_date,), period_effect_confirmed,
                                          CorrectionError)
        new_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM quantity_corrections").fetchone()[0]
        number = f"PQC-{new_id:06d}"
        delta = p.qty if p.direction == "increase" else -p.qty
        if delta < 0:
            _purchase_balances(con, p.cost_layer_id, purchase_line_id, delta)
        con.execute(
            "INSERT INTO quantity_corrections (id, number, request_key, payload_hash, kind, doc_type, path, "
            "direction, purchase_invoice_id, purchase_line_id, item_id, item_kind, cost_layer_id, qty, amount, "
            "reason, reference, confirmed_same_doc, correction_date, posting_date, user_id) "
            "VALUES (?,?,?,?,'correction','purchase','purchase_layer',?,?,?,?,?,?,?,?,?,?,1,?,?,?)",
            (new_id, number, key, digest, p.direction, p.invoice_id, purchase_line_id, p.item_id, p.item_kind,
             p.cost_layer_id, p.qty, p.cost_total, reason, reference, _today(), day, by.id))
        if delta > 0:
            _purchase_balances(con, p.cost_layer_id, purchase_line_id, delta)
        con.execute("INSERT INTO cost_allocations (correction_id, layer_id, qty, cost) VALUES (?,?,?,0)",
                    (new_id, p.cost_layer_id, -delta))
        lot_id = con.execute("SELECT id FROM stock_lots WHERE purchase_line_id=?", (purchase_line_id,)).fetchone()[0]
        con.execute("INSERT INTO stock_movements (item_id, lot_id, kind, qty, correction_id, user_id) "
                    "VALUES (?,?,?,?,?,?)",
                    (p.item_id, lot_id, "correction_in" if delta > 0 else "correction_out", delta, new_id, by.id))
        audit(con, by, "purchase.qty_correct.direct", "purchase_quantity_correction", new_id,
              f"{number} · {p.invoice_number} صنف {p.line_no} · {p.direction} {p.qty} · {fmt(p.cost_total)}")
    return Posted(new_id, number, p.cost_total, False)


@dataclass(frozen=True)
class PurchaseReversalPreview:
    correction_id: int
    number: str
    invoice_number: str
    line_no: int
    direction: str
    qty: int
    cost_layer_id: int
    original_posting_date: str
    posting_date: str
    received_date: str
    current_unit_cost: int           # the layer's unit cost as the correction left it, before this reversal
    restored_unit_cost: int          # what reversing restores it to (over the purchase line's own recorded qty)

    @property
    def period_differs(self) -> bool:
        return posting_day.period_differs(self.posting_date, self.original_posting_date)


def purchase_reversal_preview(con: sqlite3.Connection, correction_id: int,
                              posting_date: str | None = None) -> PurchaseReversalPreview:
    src = con.execute(
        "SELECT c.number, c.kind, c.direction, c.qty, c.cost_layer_id, c.purchase_line_id, c.posting_date, "
        "inv.number, inv.received_date, l.line_no, k.cost_total, k.qty_remaining, l.qty FROM quantity_corrections c "
        "JOIN purchase_lines l ON l.id = c.purchase_line_id JOIN purchase_invoices inv ON inv.id = l.invoice_id "
        "JOIN cost_layers k ON k.id = c.cost_layer_id "
        "WHERE c.id=? AND c.path='purchase_layer'", (correction_id,)).fetchone()
    if not src or src[1] != "correction":
        raise CorrectionError("تصحيح كمية الشراء غير موجود")
    if con.execute("SELECT 1 FROM quantity_corrections WHERE reverses_id=?", (correction_id,)).fetchone():
        raise CorrectionError("التصحيح معكوس سابقًا")
    day = _posting_day(con, posting_date, src[8], src[6], _last_purchase_correction_day(con, src[5]))
    _require_purchase_untouched(con, src[5], src[4])
    cost_total, current_qty, recorded_qty = src[10], src[11], src[12]
    current_unit_cost = costing.slice_cost(cost_total, current_qty, 1)
    restored_unit_cost = costing.slice_cost(cost_total, recorded_qty, 1)
    return PurchaseReversalPreview(correction_id, src[0], src[7], src[9], src[2], src[3], src[4], src[6], day, src[8],
                                   current_unit_cost, restored_unit_cost)


def reverse_purchase_correction(con: sqlite3.Connection, by, *, request_key: str, correction_id: int, reason: str,
                                posting_date: str | None = None, period_effect_confirmed: bool = False) -> Posted:
    """Restores the layer and lot from the purchase line's own immutable recorded qty and unit cost."""
    _require_purchase(con, by)
    key = (request_key or "").strip()
    if len(key) < 8:
        raise CorrectionError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise CorrectionError("سبب العكس مطلوب")
    digest = _digest("purchase_layer_reversal", correction_id, reason, posting_date)
    with transaction(con):
        _require_purchase(con, by)
        old = con.execute("SELECT id, number, amount, payload_hash FROM quantity_corrections WHERE request_key=?",
                          (key,)).fetchone()
        if old:
            if old[3] != digest:
                raise CorrectionError("مفتاح الطلب سبق استخدامه لعكس بمحتوى مختلف")
            return Posted(old[0], old[1], old[2], True)
        p = purchase_reversal_preview(con, correction_id, posting_date)
        posting_day.require_period_choice(posting_date, p.posting_date, (p.original_posting_date,),
                                          period_effect_confirmed, CorrectionError)
        src = con.execute("SELECT purchase_invoice_id, purchase_line_id, item_id, item_kind, cost_layer_id, qty, "
                          "amount, direction FROM quantity_corrections WHERE id=?", (correction_id,)).fetchone()
        invoice_id, purchase_line_id, item_id, item_kind, layer_id, qty, amount, direction = src
        day = p.posting_date
        new_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM quantity_corrections").fetchone()[0]
        number = f"PQR-{new_id:06d}"
        delta = -qty if direction == "increase" else qty
        if delta < 0:
            _purchase_balances(con, layer_id, purchase_line_id, delta)
        con.execute(
            "INSERT INTO quantity_corrections (id, number, request_key, payload_hash, kind, doc_type, path, "
            "direction, purchase_invoice_id, purchase_line_id, item_id, item_kind, cost_layer_id, qty, amount, "
            "reason, confirmed_same_doc, confirmed_wrong_link, correction_date, posting_date, reverses_id, user_id) "
            "VALUES (?,?,?,?,'reversal','purchase','purchase_layer',?,?,?,?,?,?,?,?,?,1,1,?,?,?,?)",
            (new_id, number, key, digest, direction, invoice_id, purchase_line_id, item_id, item_kind, layer_id,
             qty, amount, reason, _today(), day, correction_id, by.id))
        if delta > 0:
            _purchase_balances(con, layer_id, purchase_line_id, delta)
        for alloc_layer_id, alloc_qty, alloc_cost in con.execute(
                "SELECT layer_id, qty, cost FROM cost_allocations WHERE correction_id=?", (correction_id,)):
            con.execute("INSERT INTO cost_allocations (correction_id, layer_id, qty, cost) VALUES (?,?,?,?)",
                       (new_id, alloc_layer_id, -alloc_qty, -alloc_cost))
        for move_lot_id, move_qty in con.execute(
                "SELECT lot_id, qty FROM stock_movements WHERE correction_id=?", (correction_id,)):
            con.execute("INSERT INTO stock_movements (item_id, lot_id, kind, qty, correction_id, user_id) "
                       "VALUES (?,?,?,?,?,?)",
                       (item_id, move_lot_id, "correction_in" if -move_qty > 0 else "correction_out",
                        -move_qty, new_id, by.id))
        audit(con, by, "purchase.qty_correct.direct.reverse", "purchase_quantity_correction", new_id,
              f"{number} عكس {p.number}")
    return Posted(new_id, number, amount, False)


def purchase_history(con: sqlite3.Connection, invoice_id: int) -> list[tuple]:
    """Same row shape as history(); adjustment number is always None for a purchase correction."""
    if not available(con):
        return []
    return con.execute(
        "SELECT c.id, c.number, c.kind, l.line_no, c.qty, c.amount, c.path, NULL, c.posting_date, c.reason, "
        "EXISTS(SELECT 1 FROM quantity_corrections r WHERE r.reverses_id = c.id), c.direction FROM quantity_corrections c "
        "JOIN purchase_lines l ON l.id = c.purchase_line_id WHERE c.purchase_invoice_id=? ORDER BY c.id",
        (invoice_id,)).fetchall()
