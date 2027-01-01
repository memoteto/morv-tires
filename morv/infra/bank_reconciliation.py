"""Bank and wallet reconciliation records: statement vs program balance at a date; no journal entry."""
import hashlib
import json
import sqlite3
from dataclasses import dataclass

from morv.core.money import fmt
from morv.infra import ledger, treasury
from morv.infra.db.connection import transaction
from morv.infra.users import audit, has_permission

ACCOUNTS = ("1210", "1220", "1230")
_LOCK_EVIDENCE_PREFIX = "BANK_LOCK_V1:"


class ReconciliationError(Exception):
    pass


@dataclass(frozen=True)
class Reconciled:
    id: int
    number: str
    difference: int
    replayed: bool


@dataclass(frozen=True)
class LockCheck:
    account: str
    record: tuple | None
    problem: str | None
    approvable: bool = False
    issue: str = ""


def _require(con, by) -> None:
    if by is None or not has_permission(con, by, "treasury.close"):
        raise ReconciliationError("لا تملك صلاحية مطابقة الحسابات البنكية")


def _digest(*parts) -> str:
    return hashlib.sha256(json.dumps(list(parts), ensure_ascii=False).encode("utf-8")).hexdigest()


def _key(request_key: str) -> str:
    key = (request_key or "").strip()
    if len(key) < 8:
        raise ReconciliationError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    return key


def program_balance(con: sqlite3.Connection, account: str, day: str) -> int:
    """Posted ledger balance of the account up to and including the day, debit-positive."""
    if account not in ACCOUNTS:
        raise ReconciliationError("الحساب غير صالح للمطابقة")
    return con.execute(
        "SELECT coalesce(sum(l.debit) - sum(l.credit), 0) FROM journal_lines l JOIN journal_entries e "
        "ON e.id = l.entry_id WHERE e.status = 'posted' AND l.account_code = ? AND e.entry_date <= ?",
        (account, day)).fetchone()[0]


def latest(con: sqlite3.Connection, account: str, *, through: str = "9999-12-31") -> tuple | None:
    """Newest live record at or before the requested statement date."""
    return con.execute(
        "SELECT id, number, statement_date, statement_balance, program_balance, difference, at "
        "FROM bank_reconciliations r WHERE kind = 'reconciliation' AND account_code = ? AND statement_date <= ? "
        "AND NOT EXISTS (SELECT 1 FROM bank_reconciliations x WHERE x.cancels_id = r.id) "
        "ORDER BY statement_date DESC, id DESC LIMIT 1", (account, through)).fetchone()


def drifted(con: sqlite3.Connection, account: str) -> bool:
    """True when the program balance at the newest record's date differs from the frozen one."""
    last = latest(con, account)
    return last is not None and program_balance(con, account, last[2]) != last[4]


def _legacy_fee_amount(con, key, account, day, reference) -> int | None:
    """Recognize the exact historical fee movement, not merely its request-key suffix."""
    row = con.execute(
        "SELECT amount FROM treasury_movements WHERE request_key=? AND kind='expense' "
        "AND debit_account='5260' AND credit_account=? AND movement_date=? "
        "AND reference IS ? AND memo=? AND amount>0",
        (f"{key}-fee", account, day, reference, "رسوم بنكية حسب كشف الحساب"),
    ).fetchone()
    return row[0] if row else None


def _existing(con, key, h, *, fee, legacy=None, expected_program=None) -> Reconciled | None:
    """Replays a same-payload, same-operation record; any other use of the key is a conflict."""
    old = con.execute(
        "SELECT id, number, difference, payload_hash, account_code, statement_date, "
        "statement_balance, program_balance, reference, memo, kind FROM bank_reconciliations "
        "WHERE request_key=?", (key,)
    ).fetchone()
    if old is None:
        return None
    # The old fee digest stored the balance AFTER the fee. Recover the original
    # preview from the matching immutable expense amount; never use today's balance.
    amount = None
    if old[10] == "reconciliation" and old[6] == old[7] and old[9] is None:
        amount = _legacy_fee_amount(con, key, old[4], old[5], old[8])
    if fee:
        same = old[3] == h or (
            legacy is not None and old[3] == legacy and amount is not None
            and expected_program == old[6] + amount
        )
    else:
        same = old[3] == h and amount is None
    if not same:
        raise ReconciliationError("مفتاح الطلب سبق استخدامه لمحضر بمحتوى مختلف")
    return Reconciled(old[0], old[1], old[2], True)


def _record(con, by, key, h, account, day, statement_balance, expected_program, reference, memo) -> Reconciled:
    """Saves the record inside the caller's open transaction."""
    book = program_balance(con, account, day)
    if book != expected_program:
        raise ReconciliationError("تغيّر رصيد البرنامج في هذا التاريخ؛ أعد فتح المحضر")
    difference = statement_balance - book
    if difference and not memo:
        raise ReconciliationError("سبب الفرق مطلوب")
    new_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM bank_reconciliations").fetchone()[0]
    number = f"BR-{day[:4]}-{new_id:06d}"
    try:
        con.execute(
            "INSERT INTO bank_reconciliations (id, number, request_key, payload_hash, kind, account_code, "
            "statement_date, statement_balance, program_balance, difference, reference, memo, user_id) "
            "VALUES (?,?,?,?,'reconciliation',?,?,?,?,?,?,?,?)",
            (new_id, number, key, h, account, day, statement_balance, book, difference, reference, memo, by.id))
    except sqlite3.IntegrityError as e:
        raise ReconciliationError("هذا الحساب مطابَق في هذا التاريخ بالفعل") from e
    audit(con, by, "bank.reconcile", "bank_reconciliation", new_id, f"{number} · فرق {difference}")
    return Reconciled(new_id, number, difference, False)


def reconcile(con: sqlite3.Connection, by, *, request_key: str, account: str, statement_date: str,
              statement_balance: int, expected_program: int, reference: str | None = None,
              memo: str | None = None) -> Reconciled:
    """Saves the record; expected_program is what the user saw, so a later entry forces a re-check."""
    _require(con, by)
    key = _key(request_key)
    if account not in ACCOUNTS:
        raise ReconciliationError("الحساب غير صالح للمطابقة")
    if type(statement_balance) is not int:
        raise ReconciliationError("رصيد الكشف عدد صحيح بالقرش")
    try:
        day = ledger.valid_date(statement_date, "تاريخ الرصيد")
    except ledger.LedgerError as e:
        raise ReconciliationError(str(e)) from e
    reference = (reference or "").strip() or None
    memo = (memo or "").strip() or None
    h = _digest("reconcile", account, day, statement_balance, expected_program, reference, memo)
    with transaction(con):
        replay = _existing(con, key, h, fee=False)
        if replay:
            return replay
        return _record(con, by, key, h, account, day, statement_balance, expected_program, reference, memo)


def reconcile_fee(con: sqlite3.Connection, by, *, request_key: str, account: str, statement_date: str,
                  statement_balance: int, expected_program: int, reference: str | None = None) -> Reconciled:
    """Books the shortfall the user saw as a bank fee and saves the record in one transaction."""
    _require(con, by)
    key = _key(request_key)
    try:
        day = ledger.valid_date(statement_date, "تاريخ الرصيد")
    except ledger.LedgerError as e:
        raise ReconciliationError(str(e)) from e
    if account not in ACCOUNTS or type(statement_balance) is not int or type(expected_program) is not int:
        raise ReconciliationError("بيانات المطابقة غير صالحة")
    reference = (reference or "").strip() or None
    h = _digest("reconcile_fee", account, day, statement_balance, expected_program, reference)
    # Pre-fix fee records stored the plain reconcile digest with the post-fee balance and no memo.
    legacy = _digest("reconcile", account, day, statement_balance, statement_balance, reference, None)
    with transaction(con):
        replay = _existing(con, key, h, fee=True, legacy=legacy, expected_program=expected_program)
        if replay:
            return replay
        if program_balance(con, account, day) != expected_program:
            raise ReconciliationError("تغيّر رصيد البرنامج في هذا التاريخ؛ أعد فتح المحضر")
        shortfall = expected_program - statement_balance
        if shortfall <= 0:
            raise ReconciliationError("الكشف ليس أقل من البرنامج؛ لا يوجد مصروف يُسجَّل")
        try:
            treasury.post_movement_in_transaction(
                con, by, request_key=f"{key}-fee", kind="expense", amount=shortfall,
                memo="رسوم بنكية حسب كشف الحساب", money_account=account, other_account="5260",
                movement_date=day, reference=reference, confirmed=True)
        except (treasury.TreasuryError, ledger.LedgerError) as e:
            raise ReconciliationError(str(e)) from e
        return _record(con, by, key, h, account, day, statement_balance, statement_balance, reference, None)


def cancel(con: sqlite3.Connection, by, *, request_key: str, reconciliation_id: int, memo: str) -> Reconciled:
    """Voids the newest live record of its account with a second row; the original stays in the log."""
    _require(con, by)
    key = _key(request_key)
    memo = (memo or "").strip()
    if not memo:
        raise ReconciliationError("سبب الإلغاء مطلوب")
    with transaction(con):
        h = _digest("cancel", reconciliation_id, memo)
        old = con.execute("SELECT id, number, difference, payload_hash FROM bank_reconciliations "
                          "WHERE request_key=?", (key,)).fetchone()
        if old:
            if old[3] != h:
                raise ReconciliationError("مفتاح الطلب سبق استخدامه لإلغاء بمحتوى مختلف")
            return Reconciled(old[0], old[1], old[2], True)
        src = con.execute("SELECT number, account_code, statement_date, statement_balance, program_balance, "
                          "difference FROM bank_reconciliations WHERE id=? AND kind='reconciliation'",
                          (reconciliation_id,)).fetchone()
        last = latest(con, src[1]) if src else None
        if last is None or last[0] != reconciliation_id:
            raise ReconciliationError("يُلغى آخر محضر ساري للحساب فقط")
        protected = _supporting_lock(con, reconciliation_id)
        if protected:
            raise ReconciliationError(f"هذا المحضر يستند إليه قفل الفترة {protected}؛ افتح الفترة أولًا")
        new_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM bank_reconciliations").fetchone()[0]
        number = f"BR-{src[2][:4]}-{new_id:06d}"
        con.execute(
            "INSERT INTO bank_reconciliations (id, number, request_key, payload_hash, kind, account_code, "
            "statement_date, statement_balance, program_balance, difference, memo, cancels_id, user_id) "
            "VALUES (?,?,?,?,'cancel',?,?,?,?,?,?,?,?)",
            (new_id, number, key, h, src[1], src[2], src[3], src[4], src[5], memo, reconciliation_id, by.id))
        audit(con, by, "bank.reconcile.cancel", "bank_reconciliation", new_id, f"{number} إلغاء {src[0]}")
    return Reconciled(new_id, number, src[5], False)


def history(con: sqlite3.Connection, account: str) -> list[tuple]:
    """Every record and cancel of the account, newest first."""
    return con.execute(
        "SELECT id, number, kind, statement_date, statement_balance, program_balance, difference, memo "
        "FROM bank_reconciliations WHERE account_code = ? ORDER BY id DESC", (account,)).fetchall()




def lock_checks(con: sqlite3.Connection, through: str) -> list[LockCheck]:
    names = dict(con.execute("SELECT code, name FROM accounts WHERE code IN (?,?,?)", ACCOUNTS).fetchall())
    out = []
    for code in ACCOUNTS:
        last_move = con.execute(
            "SELECT max(e.entry_date) FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id "
            "WHERE e.status = 'posted' AND l.account_code = ? AND e.entry_date <= ?", (code, through)).fetchone()[0]
        if last_move is None:
            continue
        last = latest(con, code, through=through)
        problem = None
        approvable = False
        issue = ""
        if last is None:
            issue = "missing"
            problem = f"{names[code]}: لم تُطابَق قط حتى {through} وآخر حركة {last_move}"
        elif last[2] < last_move:
            issue = "stale"
            problem = f"{names[code]}: آخر مطابقة {last[2]} تسبق آخر حركة {last_move}"
        elif program_balance(con, code, last[2]) != last[4]:
            issue = "drift"
            problem = f"{names[code]}: تغيّر رصيد البرنامج بعد مطابقة {last[2]}"
        elif last[5]:
            issue = "difference"
            problem = f"{names[code]}: مطابقة {last[2]} بها فرق غير مسوّى {fmt(last[5])}"
            approvable = True
        out.append(LockCheck(code, last, problem, approvable, issue))
    return out


def gaps(con: sqlite3.Connection, through: str) -> list[str]:
    return [check.problem for check in lock_checks(con, through) if check.problem]


def lock_evidence_memo(memo, checks, reasons):
    """Freeze exact reconciliation evidence in the existing immutable lock document."""
    if not checks and not (memo or "").startswith(_LOCK_EVIDENCE_PREFIX):
        return memo
    records = []
    for check in checks:
        record = check.record
        records.append({"account": check.account, "id": record[0], "number": record[1],
                        "date": record[2], "statement": record[3], "book": record[4],
                        "difference": record[5], "approval_reason": reasons.get(record[0])})
    return _LOCK_EVIDENCE_PREFIX + json.dumps({"note": memo, "records": records}, ensure_ascii=False)


def _live_lock_evidence(con):
    for number, memo in con.execute(
        "SELECT l.number, l.memo FROM period_locks l WHERE l.kind='lock' "
        "AND substr(l.memo,1,?)=? "
        "AND NOT EXISTS (SELECT 1 FROM period_locks x WHERE x.cancels_id=l.id) "
        "ORDER BY l.through_date DESC, l.id DESC",
        (len(_LOCK_EVIDENCE_PREFIX), _LOCK_EVIDENCE_PREFIX),
    ):
        try:
            records = json.loads(memo[len(_LOCK_EVIDENCE_PREFIX):])["records"]
            if isinstance(records, list):
                yield number, records
        except (ValueError, TypeError, KeyError):
            continue


def _supporting_lock(con, reconciliation_id: int) -> str | None:
    for number, records in _live_lock_evidence(con):
        if any(isinstance(record, dict) and record.get("id") == reconciliation_id for record in records):
            return number
    return None


def difference_approved(con, check: LockCheck) -> bool:
    """Notification-only evidence of an exact previously accepted difference."""
    if not check.approvable or check.record is None:
        return False
    identity, number, day, statement, book, difference, _at = check.record
    expected = dict(account=check.account, id=identity, number=number, date=day,
                    statement=statement, book=book, difference=difference)
    return any(isinstance(record, dict) and all(record.get(k) == v for k, v in expected.items())
               and isinstance(record.get("approval_reason"), str) and record["approval_reason"].strip()
               for _number, records in _live_lock_evidence(con) for record in records)


def review_checks(con, through: str, *, checks=None) -> list[LockCheck]:
    """Pending reconciliation issues for an unlocked period, excluding exact approvals."""
    locked = ledger.locked_through(con)
    if locked and through <= locked:
        return []
    if checks is None:
        checks = lock_checks(con, through)
    return [check for check in checks if check.problem and not difference_approved(con, check)]
