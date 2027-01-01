"""Financial period lock: freezes ledger dates up to a day, with immutable lock and unlock documents."""
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import date

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import bank_reconciliation, cash_closing, interest_review, inventory_writedowns, ledger, safe_count, stock_asof
from morv.infra.db.connection import transaction
from morv.infra.users import audit, has_permission, is_active_manager


class LockError(ValueError):
    pass


@dataclass(frozen=True)
class Locked:
    id: int
    number: str
    through_date: str
    replayed: bool


@dataclass(frozen=True)
class BankApproval:
    reconciliation_id: int
    difference: int
    through_date: str
    reason: str


def _require(con, by) -> None:
    if by is None or not has_permission(con, by, "period.lock"):
        raise LockError("لا تملك صلاحية قفل الفترة المالية")


def _digest(*parts) -> str:
    return hashlib.sha256(json.dumps(list(parts), ensure_ascii=False).encode("utf-8")).hexdigest()


def latest_lock(con: sqlite3.Connection) -> tuple | None:
    """(id, number, through date, actual time) of the live lock with the latest date."""
    return con.execute(
        "SELECT id, number, through_date, at FROM period_locks l WHERE kind = 'lock' "
        "AND NOT EXISTS (SELECT 1 FROM period_locks x WHERE x.cancels_id = l.id) "
        "ORDER BY through_date DESC, id DESC LIMIT 1").fetchone()


def _till_blockers(con: sqlite3.Connection, through: str) -> list[str]:
    cov = cash_closing.coverage(con, through)
    if cov.never_closed:
        return ["يوجد في الصندوق حركات ولم يُقفل الصندوق قط؛ أقفل الصندوق أولًا"]
    out = []
    if cov.missing_days:
        shown = "، ".join(cov.missing_days[:5]) + (" ..." if len(cov.missing_days) > 5 else "")
        out.append(f"{len(cov.missing_days)} يوم بحركة صندوق بلا إقفال: {shown}")
    if cov.late_lines:
        out.append(f"{cov.late_lines} حركة صندوق مؤرخة داخل الفترة رُحِّلت بعد آخر إقفال؛ "
                   "أقفل الصندوق مرة أخرى ثم أعد المحاولة")
    return out


def _interest_blockers(con: sqlite3.Connection, through: str) -> list[str]:
    items = interest_review.review(con, through)
    out = []

    def lines(found, template):
        shown = [template(i) for i in found[:5]]
        return shown + ([f"... و{len(found) - 5} غيرها"] if len(found) > 5 else [])

    ready = [i for i in items if i.status == interest_review.READY]
    if ready:
        total = sum(i.amount for i in ready)
        out.append(f"فوائد تقسيط مستحقة لم يُعترف بها: {len(ready)} شهرًا بمجموع {fmt(total)}؛ اعترف بها من شاشة التقسيط")
        out += lines(ready, lambda i: f"   • عقد {i.number} شهر {i.period}: {fmt(i.amount)}")
    blocked = [i for i in items if i.status == interest_review.BLOCKED]
    if blocked:
        out.append(f"{len(blocked)} عقد خارج نطاق الاعتراف الآلي ولا يُقفل ما دام على حاله:")
        out += lines(blocked, lambda i: f"   • عقد {i.number} شهر {i.period}"
                     + (f" ({fmt(i.amount)})" if i.amount else "") + f": {i.reason}")
    late = [i for i in items if i.status == interest_review.MISDATED]
    if late:
        out.append("فوائد مُعترف بها بتاريخ بعد نهاية الفترة، فإيرادها خارجها:")
        out += lines(late, lambda i: f"   • عقد {i.number} شهر {i.period}: {fmt(i.amount)} {i.reason}")
    return out


def additional_blockers(con: sqlite3.Connection, through: str, *, negative=None) -> list[str]:
    """The remaining period checks, shared with the notification review."""
    out = inventory_writedowns.pending_blockers(con, through)
    if negative is None:
        negative = stock_asof.negative_history(con, through)
    out += [f"صنف {i}: رصيد الكمية سالب بتاريخ {d} ({r}) داخل الفترة؛ عالج الصرف السابق للاستلام أولًا"
            for i, d, r in negative]
    opened = con.execute("SELECT count(*) FROM journal_entries WHERE status <> 'posted' AND entry_date <= ?",
                         (through,)).fetchone()[0]
    if opened:
        out.append(f"يوجد {opened} قيد غير مرحّل بتاريخ داخل الفترة")
    return out


def _other_blockers(con: sqlite3.Connection, through: str) -> list[str]:
    return _till_blockers(con, through) + _interest_blockers(con, through) + additional_blockers(con, through)


def blockers(con: sqlite3.Connection, through: str) -> list[str]:
    return _other_blockers(con, through) + bank_reconciliation.gaps(con, through)


def warnings(con: sqlite3.Connection, through: str) -> list[str]:
    safe = safe_count.gap(con, through)
    return ([safe] if safe else []) + inventory_writedowns.revaluation_warnings(con, through)


def _normalize_approvals(approvals, day):
    normalized = {}
    for approval in approvals:
        if (not isinstance(approval, BankApproval) or type(approval.reconciliation_id) is not int
                or type(approval.difference) is not int or approval.through_date != day
                or not isinstance(approval.reason, str) or not approval.reason.strip()
                or approval.reconciliation_id in normalized):
            raise LockError("بيانات اعتماد فرق المطابقة غير صالحة لهذه الفترة")
        normalized[approval.reconciliation_id] = (approval.difference, approval.reason.strip())
    return normalized


def _bank_blockers(checks, approvals):
    eligible = {check.record[0]: check.record[5] for check in checks if check.approvable}
    for record_id, (difference, _reason) in approvals.items():
        if record_id not in eligible or eligible[record_id] != difference:
            raise LockError("تغيّر محضر المطابقة أو لم يعد صالحًا للاستثناء؛ راجع المطابقة مرة أخرى")
    return [check.problem for check in checks if check.problem
            and not (check.approvable and check.record[0] in approvals)]


def lock_period(con: sqlite3.Connection, by, *, request_key: str, through_date: str,
                memo: str | None = None, bank_approvals: tuple[BankApproval, ...] = ()) -> Locked:
    _require(con, by)
    key = (request_key or "").strip()
    if len(key) < 8:
        raise LockError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    try:
        day = ledger.valid_date(through_date, "تاريخ القفل")
    except ledger.LedgerError as e:
        raise LockError(str(e)) from e
    if day >= date.today().isoformat():
        raise LockError("لا تُقفل الفترة إلا حتى يوم سابق لليوم")
    memo = (memo or "").strip() or None
    with transaction(con):
        _require(con, by)
        approvals = _normalize_approvals(bank_approvals, day)
        if approvals and not is_active_manager(con, by):
            raise LockError("المدير النشط وحده يمكنه اعتماد فرق المطابقة")
        h = (_digest("lock", day, memo, sorted(approvals.items())) if approvals else _digest("lock", day, memo))
        old = con.execute("SELECT id, number, through_date, payload_hash FROM period_locks WHERE request_key=?",
                          (key,)).fetchone()
        if old:
            if old[3] != h:
                raise LockError("مفتاح الطلب سبق استخدامه لقفل بمحتوى مختلف")
            return Locked(old[0], old[1], old[2], True)
        current = ledger.locked_through(con)
        if current and day <= current:
            raise LockError(f"الفترة مقفلة بالفعل حتى {current}")
        checks = bank_reconciliation.lock_checks(con, day)
        found = _other_blockers(con, day) + _bank_blockers(checks, approvals)
        if found:
            raise LockError("لا يمكن القفل: " + "؛ ".join(found))
        reasons = {record_id: reason for record_id, (_difference, reason) in approvals.items()}
        evidence = bank_reconciliation.lock_evidence_memo(memo, checks, reasons)
        new_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM period_locks").fetchone()[0]
        number = f"PL-{day[:4]}-{new_id:06d}"
        con.execute("INSERT INTO period_locks (id, number, request_key, payload_hash, kind, through_date, memo, "
                    "user_id) VALUES (?,?,?,?,'lock',?,?,?)", (new_id, number, key, h, day, evidence, by.id))
        detail = f"{number} · حتى {day}"
        for check in checks:
            record = check.record
            detail += f" · {record[1]}: {fmt(record[5])}"
            if record[0] in reasons:
                detail += f" · استثناء معتمد: {reasons[record[0]]}"
        audit(con, by, "period.lock", "period_lock", new_id, detail)
    return Locked(new_id, number, day, False)


def unlock_period(con: sqlite3.Connection, by, *, request_key: str, lock_id: int, memo: str) -> Locked:
    """Voids the newest live lock only, with a reason; refused while a live distribution rests on it."""
    _require(con, by)
    key = (request_key or "").strip()
    if len(key) < 8:
        raise LockError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    memo = (memo or "").strip()
    if not memo:
        raise LockError("سبب فتح الفترة مطلوب")
    with transaction(con):
        h = _digest("unlock", lock_id, memo)
        old = con.execute("SELECT id, number, through_date, payload_hash FROM period_locks WHERE request_key=?",
                          (key,)).fetchone()
        if old:
            if old[3] != h:
                raise LockError("مفتاح الطلب سبق استخدامه لفتح بمحتوى مختلف")
            return Locked(old[0], old[1], old[2], True)
        latest = latest_lock(con)
        if latest is None or latest[0] != lock_id:
            raise LockError("يُفتح آخر قفل ساري فقط")
        # A live distribution must stay inside a locked period (decisions 23 and 24), so its lock cannot open.
        # Plain SQL because profit imports this module.
        held = con.execute(
            "SELECT max(d.through_date) FROM profit_distributions d WHERE d.kind = 'distribution' "
            "AND NOT EXISTS (SELECT 1 FROM profit_distributions r WHERE r.reverses_id = d.id) "
            "AND d.through_date > coalesce((SELECT max(l.through_date) FROM period_locks l WHERE l.kind = 'lock' "
            "AND l.id <> ? AND NOT EXISTS (SELECT 1 FROM period_locks x WHERE x.cancels_id = l.id)), '')",
            (lock_id,)).fetchone()[0]
        if held:
            raise LockError(f"لا يُفتح قفل فترة وُزّعت أرباحها (آخر توزيع حتى {ltr(held)})؛ اعكس التوزيع أولًا")
        new_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM period_locks").fetchone()[0]
        number = f"PL-{latest[2][:4]}-{new_id:06d}"
        con.execute("INSERT INTO period_locks (id, number, request_key, payload_hash, kind, through_date, "
                    "cancels_id, memo, user_id) VALUES (?,?,?,?,'unlock',?,?,?,?)",
                    (new_id, number, key, h, latest[2], lock_id, memo, by.id))
        audit(con, by, "period.unlock", "period_lock", new_id, f"{number} فتح {latest[1]}")
    return Locked(new_id, number, latest[2], False)
