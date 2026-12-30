"""Expense reclassification: moves a posted expense to the right expense account by its own document.

One entry, Dr new account / Cr old account, dated by a posting day inside an open period. No payment, no cash or
bank line, no change to the original movement. A fixed asset or a refundable deposit is not an expense account
here, so nothing is ever moved to one automatically: that needs an accountant's own treatment.
"""
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import date

from morv.core.money import fmt
from morv.infra import ledger, posting_day
from morv.infra.db.connection import transaction
from morv.infra.treasury import EXPENSE_ACCOUNTS
from morv.infra.users import audit, has_permission, is_active_manager

PERMISSION = "expenses.reclassify"
SOURCE_TYPE = "expense_reclassification"


# What a busy or nested connection raises; the dialog shows it instead of leaving the button dead.
STORAGE_ERRORS = (sqlite3.Error, RuntimeError)


class ReclassError(ValueError):
    pass


@dataclass(frozen=True)
class Preview:
    movement_id: int
    movement_number: str
    movement_date: str
    memo: str
    amount: int
    from_account: str
    from_name: str
    to_account: str
    to_name: str
    posting_date: str

    @property
    def period_differs(self) -> bool:
        """The entry lands in another month than the expense: a chosen day and a confirmed effect are required."""
        return posting_day.period_differs(self.posting_date, self.movement_date)

    @property
    def entry_lines(self) -> list[tuple]:
        return [(self.to_account, self.amount, 0), (self.from_account, 0, self.amount)]


@dataclass(frozen=True)
class Posted:
    id: int
    number: str
    amount: int
    replayed: bool


def available(con: sqlite3.Connection) -> bool:
    return bool(con.execute("SELECT 1 FROM sqlite_master WHERE name='expense_reclassifications'").fetchone())


def _today() -> str:
    return date.today().isoformat()


def _require(con, by) -> None:
    if by is None or not has_permission(con, by, PERMISSION) or not is_active_manager(con, by):
        raise ReclassError("إعادة تصنيف المصروف للمدير فقط وبصلاحية «إعادة تصنيف مصروف مرحّل»")


def _digest(*parts) -> str:
    return hashlib.sha256(json.dumps(list(parts), ensure_ascii=False).encode("utf-8")).hexdigest()


def _name(con, code: str) -> str:
    row = con.execute("SELECT name FROM accounts WHERE code=?", (code,)).fetchone()
    return row[0] if row else code


def _movement(con, movement_id: int) -> tuple:
    row = con.execute("SELECT id, number, kind, movement_date, amount, debit_account, memo, request_key "
                      "FROM treasury_movements WHERE id=?", (movement_id,)).fetchone()
    if row is None:
        raise ReclassError("حركة الخزينة غير موجودة")
    return row


def movement_day(con: sqlite3.Connection, movement_id: int) -> str:
    return _movement(con, movement_id)[3]


def refusal(con: sqlite3.Connection, movement_id: int) -> str | None:
    """Why a movement cannot be reclassified now (None when it can); the screen shows or hides the action."""
    if not available(con):
        return "غير متاح في هذه النسخة من قاعدة البيانات"
    _, _, kind, day, _, _, _, key = _movement(con, movement_id)
    if kind != "expense":
        return "تُعاد تصنيف حركات المصروف فقط"
    if con.execute("SELECT 1 FROM treasury_movements WHERE reverses_id=?", (movement_id,)).fetchone():
        return "المصروف معكوس؛ لا يُعاد تصنيفه"
    if con.execute("SELECT 1 FROM active_expense_reclassifications WHERE movement_id=?", (movement_id,)).fetchone():
        return "المصروف معاد تصنيفه؛ اعكس إعادة التصنيف أولًا إن لزم"
    if key.endswith("-fee") and con.execute("SELECT 1 FROM bank_reconciliations WHERE request_key||'-fee' = ?",
                                            (key,)).fetchone():
        return "رسوم مطابقة بنكية؛ تُصحَّح من المطابقة نفسها"
    locked = ledger.locked_through(con)
    if locked and day <= locked:
        return "المصروف داخل فترة مقفلة؛ لا يُنقل تلقائيًا إلى فترة أخرى وتلزم معالجة محاسبية معتمدة"
    return None


def targets(con: sqlite3.Connection, movement_id: int) -> list[tuple[str, str]]:
    """(code, name) of the expense accounts a movement can move to: every operating one but its own."""
    current = _movement(con, movement_id)[5]
    return [(c, _name(con, c)) for c in EXPENSE_ACCOUNTS if c != current]


def last_reversal_day(con: sqlite3.Connection, movement_id: int) -> str:
    """Posting day of the latest reversal on this expense ('' when none): a new move never precedes it."""
    return con.execute("SELECT coalesce(max(posting_date), '') FROM expense_reclassifications "
                       "WHERE kind='reversal' AND movement_id=?", (movement_id,)).fetchone()[0]


def preview(con: sqlite3.Connection, movement_id: int, to_account: str, posting_date: str | None = None) -> Preview:
    """What a post would book, read-only; refuses what the post refuses, period checks included."""
    why = refusal(con, movement_id)
    if why:
        raise ReclassError(why)
    _, number, _, day, amount, current, memo, _ = _movement(con, movement_id)
    if to_account not in EXPENSE_ACCOUNTS:
        raise ReclassError("حساب المصروف الجديد غير مسموح؛ لا يُنقل مصروف إلى أصل أو تأمين مسترد دون معالجة متخصصة")
    if to_account == current:
        raise ReclassError("الحساب الجديد هو الحساب الحالي نفسه")
    posted_on = posting_day.resolve(con, posting_date, day, today=_today(), error=ReclassError)
    if posted_on < last_reversal_day(con, movement_id):
        raise ReclassError("تاريخ الترحيل يسبق آخر عكس لإعادة تصنيف المصروف نفسه؛ اختر يومًا بعده أو في يوم العكس")
    return Preview(movement_id, number, day, memo, amount, current, _name(con, current), to_account,
                   _name(con, to_account), posted_on)


def post_reclassification(con: sqlite3.Connection, by, *, request_key: str, movement_id: int, to_account: str,
                          reason: str, expected_from: str, expected_amount: int, confirmed: bool = False,
                          posting_date: str | None = None, period_effect_confirmed: bool = False) -> Posted:
    _require(con, by)
    key = (request_key or "").strip()
    if len(key) < 8:
        raise ReclassError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise ReclassError("سبب إعادة التصنيف مطلوب")
    if confirmed is not True:
        raise ReclassError("يلزم تأكيد المدير على الحساب والمبلغ قبل وبعد")
    digest = _digest("reclassify", movement_id, to_account, reason, posting_date)
    with transaction(con):
        _require(con, by)
        old = con.execute("SELECT id, number, amount, payload_hash FROM expense_reclassifications WHERE request_key=?",
                          (key,)).fetchone()
        if old:
            if old[3] != digest:
                raise ReclassError("مفتاح الطلب سبق استخدامه بمحتوى مختلف")
            return Posted(old[0], old[1], old[2], True)
        p = preview(con, movement_id, to_account, posting_date)
        if (expected_from, expected_amount) != (p.from_account, p.amount):
            raise ReclassError("تغيّر الحساب الحالي أو المبلغ؛ راجع المعاينة ثم أكّد من جديد")
        posting_day.require_period_choice(posting_date, p.posting_date, (p.movement_date,), period_effect_confirmed,
                                          ReclassError)
        new_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM expense_reclassifications").fetchone()[0]
        number = f"ERC-{new_id:06d}"
        try:
            entry_id = ledger.post_entry(con, by, p.posting_date, SOURCE_TYPE, new_id,
                                         f"إعادة تصنيف مصروف {number} · {p.movement_number}: {reason}", p.entry_lines)
        except ledger.LedgerError as e:
            raise ReclassError(str(e)) from e
        con.execute(
            "INSERT INTO expense_reclassifications (id, number, request_key, payload_hash, kind, movement_id, "
            "from_account, to_account, amount, reason, confirmed, correction_date, posting_date, journal_entry_id, "
            "user_id) VALUES (?,?,?,?,'reclassification',?,?,?,?,?,1,?,?,?,?)",
            (new_id, number, key, digest, movement_id, p.from_account, p.to_account, p.amount, reason, _today(),
             p.posting_date, entry_id, by.id))
        audit(con, by, "expense.reclassify", "expense_reclassification", new_id,
              f"{number} · {p.movement_number} · {p.from_account} ← {p.to_account} · {fmt(p.amount)}")
    return Posted(new_id, number, p.amount, False)


@dataclass(frozen=True)
class ReversalPreview:
    reclassification_id: int
    number: str
    movement_date: str
    original_posting_date: str
    posting_date: str

    @property
    def period_differs(self) -> bool:
        return posting_day.period_differs(self.posting_date, self.movement_date, self.original_posting_date)


def reversal_preview(con: sqlite3.Connection, reclassification_id: int, posting_date: str | None = None) -> ReversalPreview:
    """The day a reversal would post and whether its period effect needs confirming."""
    src = con.execute("SELECT id, number, kind, movement_id, posting_date FROM expense_reclassifications WHERE id=?",
                      (reclassification_id,)).fetchone()
    if not src or src[2] != "reclassification":
        raise ReclassError("إعادة التصنيف غير موجودة")
    if con.execute("SELECT 1 FROM expense_reclassifications WHERE reverses_id=?", (reclassification_id,)).fetchone():
        raise ReclassError("إعادة التصنيف معكوسة سابقًا")
    movement_day = _movement(con, src[3])[3]
    locked = ledger.locked_through(con)
    if locked and movement_day <= locked:
        raise ReclassError("المصروف داخل فترة مقفلة؛ لا يُنقل تلقائيًا إلى فترة أخرى وتلزم معالجة محاسبية معتمدة")
    day = posting_day.resolve(con, posting_date, movement_day, src[4], today=_today(), error=ReclassError)
    return ReversalPreview(src[0], src[1], movement_day, src[4], day)


def reverse_reclassification(con: sqlite3.Connection, by, *, request_key: str, reclassification_id: int,
                             reason: str, posting_date: str | None = None,
                             period_effect_confirmed: bool = False) -> Posted:
    """Undoes a live reclassification by a mirror entry; same period rules as the original."""
    _require(con, by)
    key = (request_key or "").strip()
    if len(key) < 8:
        raise ReclassError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise ReclassError("سبب العكس مطلوب")
    digest = _digest("reverse", reclassification_id, reason, posting_date)
    with transaction(con):
        _require(con, by)
        old = con.execute("SELECT id, number, amount, payload_hash FROM expense_reclassifications WHERE request_key=?",
                          (key,)).fetchone()
        if old:
            if old[3] != digest:
                raise ReclassError("مفتاح الطلب سبق استخدامه بمحتوى مختلف")
            return Posted(old[0], old[1], old[2], True)
        p = reversal_preview(con, reclassification_id, posting_date)
        posting_day.require_period_choice(posting_date, p.posting_date, (p.movement_date, p.original_posting_date),
                                          period_effect_confirmed, ReclassError)
        src = con.execute("SELECT id, number, kind, movement_id, from_account, to_account, amount "
                          "FROM expense_reclassifications WHERE id=?", (reclassification_id,)).fetchone()
        day = p.posting_date
        new_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM expense_reclassifications").fetchone()[0]
        number = f"ERR-{new_id:06d}"
        try:
            entry_id = ledger.post_entry(con, by, day, SOURCE_TYPE, new_id, f"عكس إعادة تصنيف مصروف {src[1]}: {reason}",
                                         [(src[4], src[6], 0), (src[5], 0, src[6])])
        except ledger.LedgerError as e:
            raise ReclassError(str(e)) from e
        con.execute(
            "INSERT INTO expense_reclassifications (id, number, request_key, payload_hash, kind, movement_id, "
            "from_account, to_account, amount, reason, confirmed, correction_date, posting_date, reverses_id, "
            "journal_entry_id, user_id) VALUES (?,?,?,?,'reversal',?,?,?,?,?,1,?,?,?,?,?)",
            (new_id, number, key, digest, src[3], src[4], src[5], src[6], reason, _today(), day, reclassification_id,
             entry_id, by.id))
        audit(con, by, "expense.reclassify.reverse", "expense_reclassification", new_id, f"{number} عكس {src[1]}")
    return Posted(new_id, number, src[6], False)


def history(con: sqlite3.Connection, movement_id: int) -> list[tuple]:
    """(id, number, kind, from, to, amount, posting date, reason, reversed) for one movement."""
    if not available(con):
        return []
    return con.execute(
        "SELECT r.id, r.number, r.kind, r.from_account, r.to_account, r.amount, r.posting_date, r.reason, "
        "EXISTS(SELECT 1 FROM expense_reclassifications x WHERE x.reverses_id = r.id) "
        "FROM expense_reclassifications r WHERE r.movement_id=? ORDER BY r.id", (movement_id,)).fetchall()
