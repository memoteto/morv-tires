"""Corrects an understated sale quantity by moving a posted count shortage from 5270 to cost of sales."""
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import date

from morv.core.money import fmt
from morv.infra import inventory, ledger
from morv.infra.db.connection import transaction
from morv.infra.users import audit, has_permission, is_active_manager

PERMISSION = "sales.correct_quantity"
SUPPORTED_KINDS = ("tire",)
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
    return inventory.has_table(con, "sale_quantity_corrections")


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
        raise CorrectionError("سطر الفاتورة غير موجود")
    return row


def _adjustment_line(con, adjustment_line_id: int) -> tuple:
    row = con.execute(
        "SELECT a.id, a.adjustment_id, a.item_id, a.direction, a.qty, a.value, h.number, h.adjust_date, h.kind, "
        "h.journal_entry_id FROM stock_adjustment_lines a JOIN stock_adjustments h ON h.id = a.adjustment_id "
        "WHERE a.id=?", (adjustment_line_id,)).fetchone()
    if not row:
        raise CorrectionError("سطر تسوية الجرد غير موجود")
    return row


def _released(con, adjustment_line_id: int) -> int:
    if not inventory.has_release(con):
        return 0
    return con.execute("SELECT coalesce(sum(writedown_released), 0) FROM cost_allocations WHERE adjustment_line_id=?",
                       (adjustment_line_id,)).fetchone()[0]


def _used_qty(con, adjustment_line_id: int) -> int:
    return con.execute("SELECT coalesce(sum(qty), 0) FROM active_sale_quantity_corrections WHERE adjustment_line_id=?",
                       (adjustment_line_id,)).fetchone()[0]


def _used_amount_for_adjustment(con, adjustment_id: int) -> int:
    return con.execute("SELECT coalesce(sum(amount), 0) FROM active_sale_quantity_corrections WHERE adjustment_id=?",
                       (adjustment_id,)).fetchone()[0]


def _booked_on_shortage(con, entry_id: int) -> int:
    return con.execute("SELECT coalesce(sum(debit - credit), 0) FROM journal_lines WHERE entry_id=? AND account_code=?",
                       (entry_id, SHORTAGE_ACCOUNT)).fetchone()[0]


def _reversed(con, adjustment_id: int) -> bool:
    return bool(con.execute("SELECT 1 FROM stock_adjustments WHERE reverses_id=?", (adjustment_id,)).fetchone())


def _today() -> str:
    return date.today().isoformat()


def _posting_day(con, requested: str | None, *floors: str) -> str:
    """The ledger date of the entry: today unless a manager picks an earlier day inside an open period.

    The clock is never changed. The day cannot be future, cannot precede the invoice, the shortage or (for a
    reversal) the correction it undoes, and must lie after the last locked day, so cost is never moved into
    a closed period or silently into another one.
    """
    today = _today()
    day = (requested or "").strip() or today
    try:
        date.fromisoformat(day)
    except ValueError:
        raise CorrectionError("تاريخ الترحيل غير صالح") from None
    if day > today:
        raise CorrectionError("تاريخ الترحيل لا يكون في المستقبل")
    if day < max(floors):
        raise CorrectionError("تاريخ الترحيل لا يسبق تاريخ الفاتورة أو التسوية أو التصحيح الأصلي")
    locked = ledger.locked_through(con)
    if locked and day <= locked:
        raise CorrectionError("تاريخ الترحيل داخل فترة مقفلة؛ اختر يومًا في فترة مفتوحة")
    return day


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
                "AND NOT EXISTS (SELECT 1 FROM active_sale_quantity_corrections c WHERE c.adjustment_line_id = a.id) "
                "ORDER BY h.adjust_date DESC, a.id DESC", (item_id, sale_date)).fetchall()]


def preview(con: sqlite3.Connection, sale_line_id: int, adjustment_line_id: int,
            posting_date: str | None = None) -> Preview:
    """What a post would book, read-only; refuses what the post refuses, locks included."""
    _, sale_id, line_no, item_id, recorded, net_total, number, sale_date, kind, name = _line(con, sale_line_id)
    cogs = inventory.COGS_ACCOUNTS.get(kind)
    if not cogs:
        raise CorrectionError("الصنف غير مخزّن؛ لا تكلفة لتصنيفها")
    if kind not in SUPPORTED_KINDS:
        raise CorrectionError("تصحيح الكمية متاح للإطارات فقط في هذه النسخة")
    if con.execute("SELECT 1 FROM sale_return_lines WHERE sale_line_id=?", (sale_line_id,)).fetchone():
        raise CorrectionError("سطر الفاتورة عليه مرتجع؛ لا يُصحَّح بعده")
    if inventory.has_column(con, "defective_disposal_lines", "sale_line_id") and con.execute(
            "SELECT 1 FROM defective_disposal_lines WHERE sale_line_id=?", (sale_line_id,)).fetchone():
        raise CorrectionError("السطر بيع من مخزون معيب؛ التصحيح غير مدعوم له")
    adj_line, adj_id, adj_item, direction, qty, value, adj_number, adj_date, adj_kind, entry_id = \
        _adjustment_line(con, adjustment_line_id)
    if adj_kind != "adjustment" or direction != "loss":
        raise CorrectionError("سطر التسوية ليس عجزًا مرحّلًا")
    if adj_item != item_id:
        raise CorrectionError("صنف التسوية لا يطابق صنف الفاتورة")
    if adj_date < sale_date:
        raise CorrectionError("تسوية الجرد سابقة لتاريخ البيع؛ لا تفسّر وحدة بيعت بعدها ولا تُربط دون معالجة محاسبية موثقة")
    if _reversed(con, adj_id):
        raise CorrectionError("تسوية الجرد معكوسة؛ لا تُربط بتصحيح")
    if _used_qty(con, adjustment_line_id):
        raise CorrectionError("سطر التسوية مرتبط بتصحيح فعّال؛ لا يُستعمل مرتين")
    _check_locks(con, sale_date, adj_date)
    day = _posting_day(con, posting_date, sale_date, adj_date)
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
                   adjustment_line_id, adj_number, adj_date, amount, released, cogs, reason, day)


def post_correction(con: sqlite3.Connection, by, *, request_key: str, sale_line_id: int, adjustment_line_id: int,
                    reason: str, expected_amount: int, expected_qty: int, expected_effective_before: int,
                    reference: str | None = None, confirmed_same_sale: bool = False,
                    posting_date: str | None = None) -> Posted:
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
        old = con.execute("SELECT id, number, amount, payload_hash FROM sale_quantity_corrections "
                          "WHERE request_key=?", (key,)).fetchone()
        if old:
            if old[3] != digest:
                raise CorrectionError("مفتاح الطلب سبق استخدامه لتصحيح بمحتوى مختلف")
            return Posted(old[0], old[1], old[2], True)
        p = preview(con, sale_line_id, adjustment_line_id, posting_date)
        if (expected_amount, expected_qty, expected_effective_before) != (
                p.amount, p.qty, p.recorded_qty + p.corrected_before):
            raise CorrectionError("تغيّرت بيانات السطر أو التسوية أو التكلفة؛ راجع المعاينة ثم أكّد من جديد")
        day = p.posting_date
        new_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM sale_quantity_corrections").fetchone()[0]
        number = f"SQC-{new_id:06d}"
        try:
            entry_id = ledger.post_entry(con, by, day, "sale_quantity_correction", new_id,
                                         f"تصحيح كمية بيع {number} · فاتورة {p.sale_number}: {reason}", p.entry_lines)
        except ledger.LedgerError as e:
            raise CorrectionError(str(e)) from e
        con.execute(
            "INSERT INTO sale_quantity_corrections (id, number, request_key, payload_hash, kind, sale_id, sale_line_id, "
            "item_id, adjustment_id, adjustment_line_id, qty, amount, cogs_account, reason, reference, "
            "confirmed_same_sale, correction_date, posting_date, journal_entry_id, user_id) "
            "VALUES (?,?,?,?,'correction',?,?,?,?,?,?,?,?,?,?,1,?,?,?,?)",
            (new_id, number, key, digest, p.sale_id, sale_line_id, p.item_id, p.adjustment_id, adjustment_line_id, p.qty,
             p.amount, p.cogs_account, reason, reference, _today(), day, entry_id, by.id))
        audit(con, by, "sale.qty_correct", "sale_quantity_correction", new_id,
              f"{number} · {p.sale_number} سطر {p.line_no} · +{p.qty} · {fmt(p.amount)} · {p.adjustment_number}")
    return Posted(new_id, number, p.amount, False)


def reverse_correction(con: sqlite3.Connection, by, *, request_key: str, correction_id: int, reason: str,
                       confirmed_wrong_link: bool = False, posting_date: str | None = None) -> Posted:
    """Undoes a proven wrong link by a mirror entry on a posting day; refused once the line has a return."""
    _require(con, by)
    key = (request_key or "").strip()
    if len(key) < 8:
        raise CorrectionError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise CorrectionError("سبب العكس مطلوب")
    if confirmed_wrong_link is not True:
        raise CorrectionError("يلزم تأكيد أن الارتباط خاطئ وأن الكمية الفعلية تساوي المسجلة")
    digest = _digest("reversal", correction_id, reason, posting_date)
    with transaction(con):
        _require(con, by)
        old = con.execute("SELECT id, number, amount, payload_hash FROM sale_quantity_corrections "
                          "WHERE request_key=?", (key,)).fetchone()
        if old:
            if old[3] != digest:
                raise CorrectionError("مفتاح الطلب سبق استخدامه لعكس بمحتوى مختلف")
            return Posted(old[0], old[1], old[2], True)
        src = con.execute(
            "SELECT id, number, kind, sale_id, sale_line_id, item_id, adjustment_id, adjustment_line_id, qty, amount, "
            "cogs_account, posting_date FROM sale_quantity_corrections WHERE id=?", (correction_id,)).fetchone()
        if not src or src[2] != "correction":
            raise CorrectionError("تصحيح الكمية غير موجود")
        if con.execute("SELECT 1 FROM sale_quantity_corrections WHERE reverses_id=?", (correction_id,)).fetchone():
            raise CorrectionError("التصحيح معكوس سابقًا")
        if con.execute("SELECT 1 FROM sale_return_lines WHERE sale_line_id=?", (src[4],)).fetchone():
            raise CorrectionError("سطر البيع عليه مرتجع؛ لا يُعكس التصحيح")
        new_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM sale_quantity_corrections").fetchone()[0]
        number = f"SQR-{new_id:06d}"
        sale_date, adj_date = con.execute(
            "SELECT (SELECT sale_date FROM sales WHERE id=?), (SELECT adjust_date FROM stock_adjustments WHERE id=?)",
            (src[3], src[6])).fetchone()
        _check_locks(con, sale_date, adj_date)
        day = _posting_day(con, posting_date, sale_date, adj_date, src[11])
        try:
            entry_id = ledger.post_entry(con, by, day, "sale_quantity_correction", new_id,
                                         f"عكس تصحيح كمية بيع {src[1]}: {reason}",
                                         [(SHORTAGE_ACCOUNT, src[9], 0), (src[10], 0, src[9])])
        except ledger.LedgerError as e:
            raise CorrectionError(str(e)) from e
        con.execute(
            "INSERT INTO sale_quantity_corrections (id, number, request_key, payload_hash, kind, sale_id, sale_line_id, "
            "item_id, adjustment_id, adjustment_line_id, qty, amount, cogs_account, reason, confirmed_same_sale, "
            "confirmed_wrong_link, correction_date, posting_date, reverses_id, journal_entry_id, user_id) "
            "VALUES (?,?,?,?,'reversal',?,?,?,?,?,?,?,?,?,1,1,?,?,?,?,?)",
            (new_id, number, key, digest, src[3], src[4], src[5], src[6], src[7], src[8], src[9], src[10], reason, _today(),
             day, correction_id, entry_id, by.id))
        audit(con, by, "sale.qty_correct.reverse", "sale_quantity_correction", new_id, f"{number} عكس {src[1]}")
    return Posted(new_id, number, src[9], False)


def history(con: sqlite3.Connection, sale_id: int) -> list[tuple]:
    """(number, kind, line_no, qty, amount, adjustment number, date, reason, reversed) for one sale."""
    if not available(con):
        return []
    return con.execute(
        "SELECT c.id, c.number, c.kind, l.line_no, c.qty, c.amount, h.number, c.posting_date, c.reason, "
        "EXISTS(SELECT 1 FROM sale_quantity_corrections r WHERE r.reverses_id = c.id) FROM sale_quantity_corrections c "
        "JOIN sale_lines l ON l.id = c.sale_line_id JOIN stock_adjustments h ON h.id = c.adjustment_id "
        "WHERE c.sale_id=? ORDER BY c.id", (sale_id,)).fetchall()
