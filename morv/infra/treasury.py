"""Manual treasury movements and partners: validated, idempotent, always a balanced two-line entry."""
import hashlib
import json
import sqlite3
from dataclasses import dataclass, replace
from datetime import date

from morv.core.guidance import Fact, Guidance
from morv.core.money import MAX_MINOR, fmt
from morv.infra import cash_closing, ledger
from morv.infra.db.connection import transaction
from morv.infra.treasury_view import ACCOUNTS as MONEY_ACCOUNTS
from morv.infra.users import audit, has_permission

SUPPLIERS_ACCOUNT = "2110"
PROTECTED_MONEY_ACCOUNTS = ("1110", "1130", "1230")
EXPENSE_ACCOUNTS = ("5210", "5220", "5230", "5240", "5250", "5260", "5290")
KINDS = ("transfer", "expense", "partner_withdrawal", "partner_deposit", "partner_capital", "supplier_payment")
LABELS = {"transfer": "تحويل داخلي", "expense": "مصروف", "partner_withdrawal": "سحب شريك",
          "partner_deposit": "إيداع تمويل من شريك", "partner_capital": "زيادة رأس مال شريك",
          "supplier_payment": "سداد مورد", "reversal": "عكس حركة"}
VAT_KINDS = ("vat_settlement", "vat_payment")
LABELS.update(vat_settlement="تسوية ضريبة القيمة المضافة", vat_payment="سداد ضريبة القيمة المضافة")
VAT_INPUT, VAT_OUTPUT = "1520", "2350"
PARTNER_KINDS = ("partner_withdrawal", "partner_deposit", "partner_capital")
MAX_PARTNERS = 99


class TreasuryError(ValueError):
    pass


class FundingRequired(TreasuryError):
    """A protected account cannot fund the outflow; confirmation never overrides this refusal."""

    def __init__(self, message: str, guidance: Guidance, *, account=None, day=None, shortfall=None, exclude=None):
        super().__init__(message)
        self.guidance = guidance
        self.account, self.day, self.shortfall, self.exclude = account, day, shortfall, exclude


class NeedsConfirmation(TreasuryError):
    """The movement is valid but looks unusual; repeat the call with confirmed=True to post it."""

    def __init__(self, warnings: list[str], guidances: tuple[Guidance, ...] = ()):
        super().__init__("؛ ".join(warnings))
        self.warnings = warnings
        self.guidances = guidances


@dataclass(frozen=True)
class PostedMovement:
    id: int
    number: str
    amount: int
    replayed: bool
    funding_id: int | None = None
    personal_funding_id: int | None = None


@dataclass(frozen=True)
class SupplementalFunding:
    amount: int
    partner_id: int | None = None
    source_account: str | None = None
    creditor_id: int | None = None


@dataclass(frozen=True)
class VatPosition:
    period_end: str
    movement_date: str
    input_balance: int
    output_balance: int
    current_input: int
    current_output: int

    @property
    def offset(self) -> int:
        return max(0, min(self.input_balance, self.output_balance))

    @property
    def payable(self) -> int:
        return max(0, self.output_balance - self.input_balance)


@dataclass(frozen=True)
class Partner:
    id: int
    name: str
    account: str
    capital_account: str
    active: bool


def _require_manage(con, by) -> None:
    if by is None or not has_permission(con, by, "treasury.manage"):
        raise TreasuryError("لا تملك صلاحية تسجيل حركات الخزينة")


def _key(request_key) -> str:
    key = (request_key or "").strip()
    if len(key) < 8:
        raise TreasuryError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    return key


def _digest(*parts) -> str:
    return hashlib.sha256(json.dumps(list(parts), ensure_ascii=False).encode("utf-8")).hexdigest()



# ---------- Personal funding obligations ----------

PERSONAL_ACCOUNT = "2360"


@dataclass(frozen=True)
class PostedPersonalFunding:
    id: int
    number: str
    amount: int
    replayed: bool


def _require_personal(con, by) -> None:
    _require_manage(con, by)
    if not has_permission(con, by, "treasury.view"):
        raise TreasuryError("تحتاج صلاحية عرض الخزينة لإدارة مستحقات المسؤولين")


def add_personal_creditor(con, by, name: str) -> int:
    name = (name or "").strip()
    if not 1 <= len(name) <= 150:
        raise TreasuryError("اسم المسؤول مطلوب (حتى 150 حرفًا)")
    with transaction(con):
        _require_personal(con, by)
        if con.execute("SELECT 1 FROM personal_creditors WHERE name=? COLLATE NOCASE", (name,)).fetchone():
            raise TreasuryError("يوجد مسؤول بهذا الاسم")
        creditor_id = con.execute("INSERT INTO personal_creditors (name,user_id) VALUES (?,?)",
                                  (name, by.id)).lastrowid
        audit(con, by, "personal.creditor_add", "personal_creditor", creditor_id, name)
    return creditor_id


def personal_claims(con, by) -> list[tuple]:
    """Return named creditor balances and refuse access without treasury view."""
    if not has_permission(con, by, "treasury.view"):
        raise TreasuryError("لا تملك صلاحية عرض المستحقات")
    return con.execute(
        "SELECT c.id,c.name,coalesce(sum(d.effect),0) FROM personal_creditors c "
        "LEFT JOIN personal_funding_documents d ON d.creditor_id=c.id GROUP BY c.id ORDER BY c.id").fetchall()


def personal_history(con, by, creditor_id: int) -> list[tuple]:
    if not has_permission(con, by, "treasury.view"):
        raise TreasuryError("لا تملك صلاحية عرض المستحقات")
    return con.execute(
        "SELECT id,number,kind,movement_date,amount,effect,"
        "coalesce(money_account,(SELECT name FROM suppliers WHERE id=d.supplier_id)),memo,reverses_id,"
        "(SELECT r.id FROM personal_funding_documents r WHERE r.reverses_id=d.id) "
        "FROM personal_funding_documents d WHERE creditor_id=? ORDER BY movement_date DESC,id DESC",
        (creditor_id,)).fetchall()


def _personal_floor(con, creditor_id, day) -> int:
    balance = con.execute(
        "SELECT coalesce(sum(effect),0) FROM personal_funding_documents WHERE creditor_id=? AND movement_date<=?",
        (creditor_id, day)).fetchone()[0]
    floor = balance
    for (effect,) in con.execute(
        "SELECT effect FROM personal_funding_documents WHERE creditor_id=? AND movement_date>? "
        "ORDER BY movement_date,id", (creditor_id, day)):
        balance += effect
        floor = min(floor, balance)
    return floor


def _personal_replay(con, key, digest):
    old = con.execute("SELECT id,number,amount,payload_hash FROM personal_funding_documents WHERE request_key=?",
                      (key,)).fetchone()
    if old:
        if old[3] != digest:
            raise TreasuryError("مفتاح الطلب مستخدم لمستند مستحقات مختلف")
        return PostedPersonalFunding(old[0], old[1], old[2], True)
    return None


def _personal_post_locked(con, by, key, digest, creditor_id, kind, day, amount, effect, account, memo,
                          reverses=None, *, supplier_id=None) -> PostedPersonalFunding:
    _require_personal(con, by)
    if not con.in_transaction:
        raise TreasuryError("مستند المستحقات يحتاج معاملة مفتوحة")
    old = _personal_replay(con, key, digest)
    if old is not None:
        return old
    if type(creditor_id) is not int or not con.execute("SELECT 1 FROM personal_creditors WHERE id=?",
                                                       (creditor_id,)).fetchone():
        raise TreasuryError("المسؤول غير موجود")
    if type(amount) is not int or not 0 < amount <= MAX_MINOR or not memo:
        raise TreasuryError("بيانات مستحقات المسؤول غير صالحة")
    if supplier_id is None:
        if account not in MONEY_ACCOUNTS or kind == "supplier_direct":
            raise TreasuryError("حساب الخزينة غير صالح")
        counterpart = account
    else:
        if account is not None or kind not in ("supplier_direct", "reversal"):
            raise TreasuryError("السداد المباشر لا يتضمن حساب خزينة")
        if type(supplier_id) is not int or not con.execute(
                "SELECT 1 FROM suppliers WHERE id=? AND (active=1 OR ?='reversal')",
                (supplier_id, kind)).fetchone():
            raise TreasuryError("المورد غير موجود أو موقوف")
        counterpart = SUPPLIERS_ACCOUNT
    _account_ok(con, counterpart, "الحساب المقابل")
    _account_ok(con, PERSONAL_ACCOUNT, "حساب المستحقات")
    try:
        day = ledger.valid_date(day)
    except ledger.LedgerError as error:
        raise TreasuryError(str(error)) from error
    total = con.execute("SELECT coalesce(sum(effect),0) FROM personal_funding_documents").fetchone()[0]
    if total != -ledger.account_balance(con, PERSONAL_ACCOUNT):
        raise TreasuryError("مستحقات المسؤولين لا تطابق دفتر الأستاذ؛ راجع الحساب")
    if effect < 0:
        if _personal_floor(con, creditor_id, day) < amount:
            raise TreasuryError("المبلغ يتجاوز مستحقات هذا المسؤول")
        if supplier_id is None:
            _require_funded(con, by, account, day, amount, protect_bank=True)
    new_id = con.execute("SELECT coalesce(max(id),0)+1 FROM personal_funding_documents").fetchone()[0]
    number = f"PF-{day[:4]}-{new_id:06d}"
    lines = [(counterpart, amount, 0), (PERSONAL_ACCOUNT, 0, amount)] if effect > 0 else [
        (PERSONAL_ACCOUNT, amount, 0), (counterpart, 0, amount)]
    entry = ledger.post_entry(con, by, day, "personal_funding", new_id, f"{number}: {memo}", lines)
    con.execute("INSERT INTO personal_funding_documents (id,number,request_key,payload_hash,creditor_id,kind,"
                "movement_date,amount,effect,money_account,supplier_id,memo,reverses_id,journal_entry_id,user_id) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (new_id, number, key, digest, creditor_id, kind, day, amount, effect, account,
                 supplier_id, memo, reverses, entry, by.id))
    audit(con, by, "personal.funding_document", "personal_funding", new_id, f"{number} · {memo}")
    return PostedPersonalFunding(new_id, number, amount, False)


def pay_supplier_personal(con, by, *, request_key: str, creditor_id: int, supplier_id: int,
                          amount: int, memo: str, confirmed: bool = False) -> PostedPersonalFunding:
    """Record an actual third-party supplier payment without any cash movement."""
    key, memo = _key(request_key), (memo or "").strip()
    with transaction(con):
        _require_personal(con, by)
        if type(amount) is not int or not 0 < amount <= MAX_MINOR or not memo:
            raise TreasuryError("بيانات السداد المباشر غير صالحة")
        if type(creditor_id) is not int or type(supplier_id) is not int:
            raise TreasuryError("اختر المسؤول والمورد")
        digest = _digest("supplier_direct", creditor_id, supplier_id, amount, memo)
        old = _personal_replay(con, key, digest)
        if old is not None:
            return old
        if not con.execute("SELECT 1 FROM personal_creditors WHERE id=?", (creditor_id,)).fetchone():
            raise TreasuryError("المسؤول غير موجود")
        if not con.execute("SELECT 1 FROM suppliers WHERE id=? AND active=1", (supplier_id,)).fetchone():
            raise TreasuryError("المورد غير موجود أو موقوف")
        day = date.today().isoformat()
        warnings, guidances = _warnings(con, by, "supplier_payment", day, amount,
                                        SUPPLIERS_ACCOUNT, PERSONAL_ACCOUNT, None, supplier_id)
        if con.execute(
                "SELECT 1 FROM personal_funding_documents d WHERE d.kind='supplier_direct' "
                "AND d.creditor_id=? AND d.supplier_id=? AND d.amount=? AND d.movement_date=? "
                "AND NOT EXISTS (SELECT 1 FROM personal_funding_documents r WHERE r.reverses_id=d.id)",
                (creditor_id, supplier_id, amount, day)).fetchone():
            warnings.append("سُجّل سداد مباشر مماثل من قبل")
        if warnings and not confirmed:
            raise NeedsConfirmation(warnings, guidances)
        return _personal_post_locked(con, by, key, digest, creditor_id, "supplier_direct", day,
                                     amount, amount, None, memo, supplier_id=supplier_id)


def repay_personal(con, by, *, request_key: str, creditor_id: int, amount: int, money_account: str,
                   memo: str) -> PostedPersonalFunding:
    key, memo = _key(request_key), (memo or "").strip()
    with transaction(con):
        digest = _digest("repayment", creditor_id, amount, money_account, memo)
        return _personal_post_locked(con, by, key, digest, creditor_id, "repayment", date.today().isoformat(),
                                     amount, -amount if type(amount) is int else 0, money_account, memo)


def reverse_personal(con, by, *, request_key: str, document_id: int, memo: str) -> PostedPersonalFunding:
    key, memo = _key(request_key), (memo or "").strip()
    with transaction(con):
        _require_personal(con, by)
        digest = _digest("reversal", document_id, memo)
        old = _personal_replay(con, key, digest)
        if old is not None:
            return old
        src = con.execute("SELECT creditor_id,kind,amount,effect,money_account,supplier_id FROM personal_funding_documents "
                          "WHERE id=?", (document_id,)).fetchone()
        if not src or src[1] == "reversal":
            raise TreasuryError("المستند الأصلي غير موجود أو عكسي")
        if con.execute("SELECT 1 FROM personal_funding_documents WHERE reverses_id=?", (document_id,)).fetchone():
            raise TreasuryError("المستند معكوس من قبل")
        if con.execute("SELECT 1 FROM personal_funding_links f WHERE f.funding_id=? AND NOT EXISTS "
                       "(SELECT 1 FROM treasury_movements r WHERE r.reverses_id=f.movement_id)",
                       (document_id,)).fetchone():
            raise TreasuryError("اعكس حركة الصرف المرتبطة أولًا أو سجّل سدادًا فعليًا للمسؤول")
        return _personal_post_locked(con, by, key, digest, src[0], "reversal", date.today().isoformat(),
                                     src[2], -src[3], src[4], memo, reverses=document_id, supplier_id=src[5])


# ---------- Partners ----------

def add_partner(con: sqlite3.Connection, by, name: str) -> Partner:
    _require_manage(con, by)
    name = (name or "").strip()
    if not name:
        raise TreasuryError("اسم الشريك مطلوب")
    with transaction(con):
        if con.execute("SELECT 1 FROM partners WHERE name = ? COLLATE NOCASE", (name,)).fetchone():
            raise TreasuryError("يوجد شريك بهذا الاسم")
        used = {int(r[0]) - 3300 for r in con.execute("SELECT current_account FROM partners")}
        n = next((i for i in range(1, MAX_PARTNERS + 1) if i not in used), None)
        if n is None:
            raise TreasuryError("استُنفدت حسابات الشركاء")
        capital, current = str(3100 + n), str(3300 + n)
        for code, title in ((capital, f"رأس مال {name}"), (current, f"جاري {name}")):
            con.execute("INSERT INTO accounts (code, name, parent_code, kind, normal_side, postable, system, active) "
                        "VALUES (?, ?, '3', 'equity', 'credit', 1, 0, 1)", (code, title))
        pid = con.execute("INSERT INTO partners (name, current_account, capital_account) VALUES (?, ?, ?)",
                          (name, current, capital)).lastrowid
        audit(con, by, "partner.add", "partner", pid, f"{name} · {capital} · {current}")
    return Partner(pid, name, current, capital, True)


def set_partner_active(con: sqlite3.Connection, by, partner_id: int, active: bool) -> None:
    _require_manage(con, by)
    with transaction(con):
        row = con.execute("SELECT current_account, capital_account FROM partners WHERE id=?", (partner_id,)).fetchone()
        if row is None:
            raise TreasuryError("الشريك غير موجود")
        con.execute("UPDATE partners SET active=? WHERE id=?", (int(active), partner_id))
        con.execute("UPDATE accounts SET active=? WHERE code IN (?, ?)", (int(active), row[0], row[1]))
        audit(con, by, "partner.activate" if active else "partner.deactivate", "partner", partner_id)


def list_partners(con: sqlite3.Connection, active_only: bool = False) -> list[tuple]:
    """(id, name, current account, active, balance) where a positive balance is owed to the partner."""
    rows = con.execute("SELECT id, name, current_account, active FROM partners "
                       + ("WHERE active = 1 " if active_only else "") + "ORDER BY id").fetchall()
    return [(i, n, a, bool(act), partner_balance(con, i)) for i, n, a, act in rows]


def partner_balance(con: sqlite3.Connection, partner_id: int) -> int:
    row = con.execute("SELECT current_account FROM partners WHERE id=?", (partner_id,)).fetchone()
    if row is None:
        raise TreasuryError("الشريك غير موجود")
    return -ledger.account_balance(con, row[0])


def supplier_owed(con: sqlite3.Connection, supplier_id: int) -> int:
    invoiced = con.execute("SELECT coalesce(sum(total), 0) FROM purchase_invoices WHERE supplier_id=?",
                           (supplier_id,)).fetchone()[0]
    # settlement_amount, not the inventory book value, is what actually changes what the supplier is owed;
    # they're equal unless a return's agreed settlement differs from the book value removed (P05).
    invoiced -= con.execute(
        "SELECT coalesce(sum(CASE kind WHEN 'return' THEN settlement_amount ELSE -settlement_amount END), 0) "
        "FROM purchase_returns WHERE supplier_id=?", (supplier_id,)).fetchone()[0]
    paid = con.execute(
        "SELECT coalesce(sum(effect),0) FROM supplier_payment_events WHERE supplier_id=?", (supplier_id,)).fetchone()[0]
    opening = con.execute("SELECT coalesce(sum(amount), 0) FROM active_opening_lines WHERE supplier_id=?",
                          (supplier_id,)).fetchone()[0]
    return opening + invoiced - paid


def movement_info(con: sqlite3.Connection, movement_id: int) -> tuple | None:
    """(number, kind, reference, party name, number of its reversal, number it reverses)."""
    return con.execute(
        "SELECT m.number, m.kind, m.reference, coalesce(p.name, s.name, ''), "
        "(SELECT r.number FROM treasury_movements r WHERE r.reverses_id = m.id), "
        "(SELECT o.number FROM treasury_movements o WHERE o.id = m.reverses_id) "
        "FROM treasury_movements m LEFT JOIN partners p ON p.id = m.partner_id "
        "LEFT JOIN suppliers s ON s.id = m.supplier_id WHERE m.id = ?", (movement_id,)).fetchone()


def movement_vat_period(con: sqlite3.Connection, movement_id: int) -> str | None:
    row = con.execute("SELECT vat_period_end FROM treasury_movements WHERE id=?", (movement_id,)).fetchone()
    return row[0] if row else None


def expense_accounts(con: sqlite3.Connection) -> list[tuple]:
    marks = ",".join("?" * len(EXPENSE_ACCOUNTS))
    return con.execute(f"SELECT code, name FROM accounts WHERE code IN ({marks}) AND active = 1 ORDER BY code",
                       EXPENSE_ACCOUNTS).fetchall()


# ---------- Movements ----------

def _sides(kind, money, other, partner_account, capital_account):
    """(debit, credit) accounts; money is the chosen cash or bank account, other the counterpart."""
    if kind == "vat_settlement":
        return VAT_OUTPUT, VAT_INPUT
    if kind == "vat_payment":
        return VAT_OUTPUT, money
    if kind == "transfer":
        return other, money
    if kind == "expense":
        return other, money
    if kind == "partner_withdrawal":
        return partner_account, money
    if kind == "partner_deposit":
        return money, partner_account
    if kind == "partner_capital":
        return money, capital_account
    return SUPPLIERS_ACCOUNT, money


def _account_ok(con, code, what) -> None:
    row = con.execute("SELECT active, postable FROM accounts WHERE code=?", (code,)).fetchone()
    if row is None or not row[0] or not row[1]:
        raise TreasuryError(f"{what} غير صالح")


def _funding_parts(funding: SupplementalFunding) -> tuple:
    if not isinstance(funding, SupplementalFunding) or type(funding.amount) is not int:
        raise TreasuryError("بيانات التمويل التكميلي غير صالحة")
    if not 0 < funding.amount <= MAX_MINOR:
        raise TreasuryError("مبلغ التمويل التكميلي غير صالح")
    if funding.creditor_id is not None:
        if (type(funding.creditor_id) is not int or funding.creditor_id <= 0
                or funding.partner_id is not None or funding.source_account is not None):
            raise TreasuryError("اختر مصدر تمويل واحدًا صالحًا")
        return ("personal_funding", funding.amount, funding.creditor_id)
    if funding.partner_id is not None:
        if type(funding.partner_id) is not int or funding.partner_id <= 0 or funding.source_account is not None:
            raise TreasuryError("اختر مصدر تمويل واحدًا صالحًا")
    elif funding.source_account not in MONEY_ACCOUNTS:
        raise TreasuryError("مصدر التمويل غير صالح")
    return ("supplemental_funding", funding.amount, funding.partner_id, funding.source_account)


def _funding_key(key: str) -> str:
    return "fund:" + _digest(key)


def _post_funding(con, by, key, funding, account, day, amount, confirmed) -> PostedMovement | PostedPersonalFunding:
    if account not in PROTECTED_MONEY_ACCOUNTS:
        raise TreasuryError("التمويل التكميلي متاح للحسابات النقدية المحمية فقط")
    shortfall = amount - _available_for_debit(con, account, day)
    if shortfall <= 0 or funding.amount != shortfall:
        raise TreasuryError("تغيّر العجز المطلوب؛ راجع مبلغ التمويل قبل المتابعة")
    funding_key = _funding_key(key)
    if funding.creditor_id is not None:
        if con.execute("SELECT 1 FROM personal_funding_documents WHERE request_key=?", (funding_key,)).fetchone():
            raise TreasuryError("مفتاح التمويل الشخصي مستخدم مسبقًا")
        digest = _digest("funding", funding.creditor_id, day, account, funding.amount, key)
        return _personal_post_locked(con, by, funding_key, digest, funding.creditor_id, "funding", day,
                                     funding.amount, funding.amount, account, "تمويل شخصي تكميلي")
    if con.execute("SELECT 1 FROM treasury_movements WHERE request_key=?", (funding_key,)).fetchone():
        raise TreasuryError("مفتاح التمويل مستخدم مسبقًا؛ راجع سجل الخزينة")
    kind = "partner_deposit" if funding.partner_id is not None else "transfer"
    source = account if funding.partner_id is not None else funding.source_account
    other = None if funding.partner_id is not None else account
    args = _prepare(con, by, funding_key, kind, funding.amount, "تمويل تكميلي", source, other,
                    funding.partner_id, None, day, key)
    fkey, memo, reference, fday, pid, sid = args
    if kind == "transfer":
        _require_funded(con, by, source, fday, funding.amount, protect_bank=True)
    return _post_locked(con, by, fkey, kind, funding.amount, memo, source, other, pid, sid,
                        fday, reference, confirmed, False)


def _post_locked(con, by, key, kind, amount, memo, money_account, other_account, partner_id, supplier_id, day,
                 reference, confirmed, skip_closed, *, expected_vat: VatPosition | None = None,
                 funding: SupplementalFunding | None = None) -> PostedMovement:
    """Body of post_movement; the caller owns the transaction."""
    _require_manage(con, by)
    parts = (kind, day, amount, money_account, other_account, partner_id, supplier_id, memo, reference)
    period_end = expected_vat.period_end if expected_vat is not None else None
    if funding is not None:
        parts += _funding_parts(funding)
    h = _digest(*parts, period_end) if period_end else _digest(*parts)
    old = con.execute("SELECT id, number, amount, payload_hash FROM treasury_movements WHERE request_key=?",
                      (key,)).fetchone()
    if old:
        if old[3] != h:
            raise TreasuryError("مفتاح الطلب سبق استخدامه لحركة بمحتوى مختلف")
        funding_id = personal_id = None
        if funding is not None:
            if funding.creditor_id is not None:
                linked = con.execute("SELECT funding_id FROM personal_funding_links WHERE movement_id=?",
                                     (old[0],)).fetchone()
                if linked is None:
                    raise TreasuryError("مرجع التمويل الشخصي غير موجود")
                personal_id = linked[0]
            else:
                linked = con.execute("SELECT id FROM treasury_movements WHERE request_key=?",
                                     (_funding_key(key),)).fetchone()
                if linked is None:
                    raise TreasuryError("مرجع التمويل التكميلي غير موجود")
                funding_id = linked[0]
        return PostedMovement(old[0], old[1], old[2], True, funding_id, personal_id)
    if kind in VAT_KINDS:
        if expected_vat is None:
            raise TreasuryError("معاينة الضريبة مطلوبة قبل الترحيل")
        _validate_vat(con, kind, amount, reference, expected_vat)
    partner_account = capital_account = None
    if partner_id:
        row = con.execute("SELECT current_account, capital_account, active FROM partners WHERE id=?",
                          (partner_id,)).fetchone()
        if row is None or not row[2]:
            raise TreasuryError("الشريك غير موجود أو معطّل")
        partner_account, capital_account = row[0], row[1]
    if supplier_id:
        row = con.execute("SELECT active FROM suppliers WHERE id=?", (supplier_id,)).fetchone()
        if row is None or not row[0]:
            raise TreasuryError("المورد غير موجود أو موقوف")
    debit, credit = _sides(kind, money_account, other_account, partner_account, capital_account)
    _account_ok(con, debit, "الحساب المدين")
    _account_ok(con, credit, "الحساب الدائن")

    funding_id = personal_id = None
    if funding is not None:
        if kind not in ("transfer", "expense", "partner_withdrawal", "supplier_payment"):
            raise TreasuryError("التمويل التكميلي متاح لحركات الصرف فقط")
        if kind == "transfer" and funding.source_account == debit:
            raise TreasuryError("لا يمكن تغطية التحويل من الحساب المستلم نفسه")
        funded = _post_funding(con, by, key, funding, credit, day, amount, confirmed)
        if isinstance(funded, PostedPersonalFunding):
            personal_id = funded.id
        else:
            funding_id = funded.id
    warnings, details = _warnings(con, by, kind, day, amount, debit, credit, partner_id, supplier_id, skip_closed)
    _require_funded(con, by, credit, day, amount, notes=tuple(warnings),
                    offer_funding=funding is None and kind in ("transfer", "expense", "partner_withdrawal", "supplier_payment"),
                    exclude=debit if kind == "transfer" else None)
    if warnings and not confirmed:
        raise NeedsConfirmation(warnings, details)

    movement_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM treasury_movements").fetchone()[0]
    number = f"TM-{day[:4]}-{movement_id:06d}"
    entry_id = ledger.post_entry(con, by, day, "treasury_movement", movement_id,
                                 f"{LABELS[kind]} {number}: {memo}", [(debit, amount, 0), (credit, 0, amount)])
    columns = ("id, number, request_key, payload_hash, kind, movement_date, amount, debit_account, credit_account, "
               "partner_id, supplier_id, reference, memo, journal_entry_id, user_id")
    values = (movement_id, number, key, h, kind, day, amount, debit, credit, partner_id, supplier_id,
              reference, memo, entry_id, by.id)
    if period_end:
        columns += ", vat_period_end"
        values += (period_end,)
    marks = ",".join("?" for _ in values)
    con.execute(f"INSERT INTO treasury_movements ({columns}) VALUES ({marks})", values)
    audit(con, by, "treasury.movement", "treasury_movement", movement_id, f"{number} · {kind} · {amount}")
    if funding_id is not None:
        audit(con, by, "treasury.funding_link", "treasury_movement", movement_id, str(funding_id))
    if personal_id is not None:
        con.execute("INSERT INTO personal_funding_links (movement_id,funding_id) VALUES (?,?)",
                    (movement_id, personal_id))
        audit(con, by, "personal.funding_link", "treasury_movement", movement_id, str(personal_id))
    return PostedMovement(movement_id, number, amount, False, funding_id, personal_id)


def _prepare(con, by, request_key, kind, amount, memo, money_account, other_account, partner_id, supplier_id,
             movement_date, reference) -> tuple:
    """Validates a movement without writing; returns (key, memo, reference, day, partner, supplier)."""
    _require_manage(con, by)
    key = _key(request_key)
    if kind not in KINDS + VAT_KINDS:
        raise TreasuryError("نوع الحركة غير صالح")
    if type(amount) is not int or amount <= 0:
        raise TreasuryError("المبلغ يجب أن يكون عددًا صحيحًا موجبًا بالقرش")
    memo = (memo or "").strip()
    if not memo:
        raise TreasuryError("البيان مطلوب")
    reference = (reference or "").strip() or None
    try:
        day = ledger.valid_date(movement_date or date.today().isoformat(), "تاريخ الحركة")
    except ledger.LedgerError as e:
        raise TreasuryError(str(e)) from e
    locked = ledger.locked_through(con)
    if locked and day <= locked:
        raise TreasuryError(f"التاريخ داخل فترة مالية مقفلة حتى {locked}")
    if kind == "vat_settlement":
        if money_account is not None or other_account is not None:
            raise TreasuryError("تسوية الضريبة لا تتضمن حسابًا نقديًا")
    elif money_account not in MONEY_ACCOUNTS:
        raise TreasuryError("حساب الخزينة يجب أن يكون الصندوق أو أحد حسابات البنوك والمحافظ")
    if kind == "transfer" and (other_account not in MONEY_ACCOUNTS or other_account == money_account):
        raise TreasuryError("التحويل يحتاج حسابين مختلفين من الصندوق والبنوك والمحافظ")
    if kind == "expense" and other_account not in EXPENSE_ACCOUNTS:
        raise TreasuryError("بند المصروف غير مسموح")
    if kind in PARTNER_KINDS and not partner_id:
        raise TreasuryError("الشريك مطلوب")
    if kind == "supplier_payment" and not supplier_id:
        raise TreasuryError("المورد مطلوب")
    if kind not in PARTNER_KINDS:
        partner_id = None
    if kind != "supplier_payment":
        supplier_id = None
    return key, memo, reference, day, partner_id, supplier_id


def post_movement(con: sqlite3.Connection, by, *, request_key: str, kind: str, amount: int, memo: str,
                  money_account: str, other_account: str | None = None, partner_id: int | None = None,
                  supplier_id: int | None = None, movement_date: str | None = None,
                  reference: str | None = None, confirmed: bool = False,
                  funding: SupplementalFunding | None = None) -> PostedMovement:
    """Posts one manual movement or writes nothing; unusual-but-valid ones need confirmed=True."""
    if kind not in KINDS:
        raise TreasuryError("نوع الحركة غير صالح لهذا المستند")
    key, memo, reference, day, partner_id, supplier_id = _prepare(
        con, by, request_key, kind, amount, memo, money_account, other_account, partner_id, supplier_id,
        movement_date, reference)
    with transaction(con):
        return _post_locked(con, by, key, kind, amount, memo, money_account, other_account, partner_id, supplier_id,
                            day, reference, confirmed, False, funding=funding)


def post_movement_in_transaction(con: sqlite3.Connection, by, *, request_key: str, kind: str, amount: int,
                                 memo: str, money_account: str, other_account: str | None = None,
                                 movement_date: str | None = None, reference: str | None = None,
                                 confirmed: bool = False,
                                 funding: SupplementalFunding | None = None) -> PostedMovement:
    """Post a manual movement inside the caller's open transaction so it rolls back with it."""
    if not con.in_transaction:
        raise TreasuryError("الترحيل هنا يلزمه معاملة مفتوحة من المنسق")
    if kind not in KINDS:
        raise TreasuryError("نوع الحركة غير صالح لهذا المستند")
    key, memo, reference, day, partner_id, supplier_id = _prepare(
        con, by, request_key, kind, amount, memo, money_account, other_account, None, None, movement_date, reference)
    return _post_locked(con, by, key, kind, amount, memo, money_account, other_account, partner_id, supplier_id,
                        day, reference, confirmed, False, funding=funding)


def post_supplier_payment_in_transaction(con: sqlite3.Connection, by, *, request_key: str, amount: int, memo: str,
                                         money_account: str, supplier_id: int, movement_date: str | None = None,
                                         reference: str | None = None, confirmed: bool = False,
                                         funding: SupplementalFunding | None = None) -> PostedMovement:
    """Post a supplier payment inside the caller's open transaction so it can roll back with it."""
    if not con.in_transaction:
        raise TreasuryError("الترحيل هنا يلزمه معاملة مفتوحة من المنسق")
    key, memo, reference, day, _partner, supplier_id = _prepare(
        con, by, request_key, "supplier_payment", amount, memo, money_account, None, None, supplier_id,
        movement_date, reference)
    return _post_locked(con, by, key, "supplier_payment", amount, memo, money_account, None, None, supplier_id,
                        day, reference, confirmed, False, funding=funding)


def vat_position(con: sqlite3.Connection, period_end: str, movement_date: str | None = None) -> VatPosition:
    """Cumulative balances include later treasury entries explicitly attributed to the same period."""
    try:
        cutoff = ledger.valid_date(period_end, "نهاية الفترة الضريبية")
        day = ledger.valid_date(movement_date or date.today().isoformat(), "تاريخ الحركة")
    except ledger.LedgerError as e:
        raise TreasuryError(str(e)) from e
    if cutoff > day:
        raise TreasuryError("نهاية الفترة الضريبية لا تتجاوز تاريخ الحركة")
    rows = con.execute(
        "SELECT l.account_code, "
        "coalesce(sum(CASE WHEN coalesce(m.vat_period_end, e.entry_date)<=? THEN l.debit-l.credit ELSE 0 END),0), "
        "coalesce(sum(l.debit-l.credit),0) FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id "
        "LEFT JOIN treasury_movements m ON e.source_type='treasury_movement' AND m.id=e.source_id "
        "AND m.journal_entry_id=e.id WHERE e.status='posted' AND e.entry_date<=? "
        "AND l.account_code IN ('1520','2350') GROUP BY l.account_code", (cutoff, day)).fetchall()
    balances = {code: (period, current) for code, period, current in rows}
    i, ci = balances.get(VAT_INPUT, (0, 0))
    o, co = balances.get(VAT_OUTPUT, (0, 0))
    return VatPosition(cutoff, day, i, -o, ci, -co)


def _validate_vat(con, kind, amount, reference, expected: VatPosition) -> None:
    position = vat_position(con, expected.period_end, expected.movement_date)
    if position != expected:
        raise TreasuryError("تغيّرت أرصدة الضريبة؛ أعد المعاينة قبل الترحيل")
    if con.execute("SELECT 1 FROM treasury_movements WHERE vat_period_end IS NOT NULL AND movement_date>? LIMIT 1",
                   (position.movement_date,)).fetchone():
        raise TreasuryError("لا تسجل حركة ضريبية بتاريخ أسبق من حركة ضريبية مرحّلة")
    # A later cumulative cutoff already includes earlier liabilities. Reversed pairs no longer consume them.
    if con.execute(
        "SELECT 1 FROM treasury_movements m WHERE m.kind IN ('vat_settlement','vat_payment') AND m.vat_period_end>? "
        "AND NOT EXISTS (SELECT 1 FROM treasury_movements r WHERE r.reverses_id=m.id) LIMIT 1",
        (position.period_end,)).fetchone():
        raise TreasuryError("توجد حركة ضريبية قائمة لفترة لاحقة؛ استخدم نهاية تلك الفترة أو فترة أحدث")
    if min(position.input_balance, position.output_balance, position.current_input, position.current_output) < 0:
        raise TreasuryError("رصيد ضريبي غير معتاد؛ راجع دفتر الأستاذ قبل التسوية أو السداد")
    if kind == "vat_settlement":
        existing = con.execute(
            "SELECT 1 FROM treasury_movements m WHERE m.kind='vat_settlement' AND m.vat_period_end>=? "
            "AND NOT EXISTS (SELECT 1 FROM treasury_movements r WHERE r.reverses_id=m.id) LIMIT 1",
            (position.period_end,)).fetchone()
        if existing:
            raise TreasuryError("توجد تسوية قائمة لهذه الفترة أو لفترة لاحقة")
        if not position.offset or amount != position.offset:
            raise TreasuryError("مبلغ التسوية يجب أن يساوي الرصيد القابل للمقاصة")
        if amount > min(position.current_input, position.current_output):
            raise TreasuryError("الرصيد الحالي لا يغطي تسوية الفترة؛ راجع دفتر الأستاذ")
    else:
        if position.offset:
            raise TreasuryError("سوِّ الرصيد القابل للمقاصة قبل سداد الضريبة")
        if not reference:
            raise TreasuryError("مرجع سداد الضريبة مطلوب")
        if amount > min(position.payable, position.current_output):
            raise TreasuryError("المبلغ أكبر من الضريبة المستحقة القابلة للسداد")
        if con.execute(
            "SELECT 1 FROM treasury_movements m WHERE m.kind='vat_payment' AND m.reference=? COLLATE NOCASE "
            "AND NOT EXISTS (SELECT 1 FROM treasury_movements r WHERE r.reverses_id=m.id) LIMIT 1",
            (reference,)).fetchone():
            raise TreasuryError("مرجع سداد الضريبة مستخدم في حركة قائمة")


def post_vat_movement(con: sqlite3.Connection, by, *, request_key: str, kind: str, amount: int, memo: str,
                      expected: VatPosition, money_account: str | None = None, reference: str | None = None,
                      confirmed: bool = False) -> PostedMovement:
    if kind not in VAT_KINDS or not isinstance(expected, VatPosition):
        raise TreasuryError("نوع الحركة الضريبية أو المعاينة غير صالح")
    key, memo, reference, day, _, _ = _prepare(
        con, by, request_key, kind, amount, memo, money_account, None, None, None, expected.movement_date, reference)
    with transaction(con):
        return _post_locked(con, by, key, kind, amount, memo, money_account, None, None, None,
                            day, reference, confirmed, False, expected_vat=expected)


def _available_for_debit(con, account: str, day: str) -> int:
    """Lowest posted balance from the proposed posting date onward, before the new outflow."""
    balance = con.execute(
        "SELECT coalesce(sum(l.debit-l.credit),0) FROM journal_lines l "
        "JOIN journal_entries e ON e.id=l.entry_id "
        "WHERE e.status='posted' AND l.account_code=? AND e.entry_date<=?",
        (account, day)).fetchone()[0]
    available = balance
    for (delta,) in con.execute(
        "SELECT sum(l.debit-l.credit) FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id "
        "WHERE e.status='posted' AND l.account_code=? AND e.entry_date>? "
        "GROUP BY e.entry_date, e.id ORDER BY e.entry_date, e.id", (account, day)):
        balance += delta
        available = min(available, balance)
    return available


def _require_funded(con, by, account: str, day: str, amount: int, *, notes: tuple[str, ...] = (),
                    protect_bank: bool = False, offer_funding: bool = False, exclude=None) -> None:
    if account not in PROTECTED_MONEY_ACCOUNTS and not protect_bank:
        return
    available = _available_for_debit(con, account, day)
    if available >= amount:
        return
    message = "رصيد الحساب الدافع لا يكفي"
    action = "سجّل التمويل الفعلي أو اختر حسابًا آخر أو عدّل المبلغ."
    headline = "رصيد الحساب الدافع غير كافٍ"
    facts = ()
    if has_permission(con, by, "treasury.view"):
        name = con.execute("SELECT name FROM accounts WHERE code=?", (account,)).fetchone()[0]
        headline = f"رصيد {name} غير كافٍ"
        message += f": «{name}» المتاح {fmt(available)} والمطلوب {fmt(amount)} والعجز {fmt(amount - available)}"
        facts = (Fact("الرصيد المتاح", f"{fmt(available)} ج.م"), Fact("المبلغ المطلوب", f"{fmt(amount)} ج.م"),
                 Fact("العجز", f"{fmt(amount - available)} ج.م", True))
    detail = Guidance("error", "تعذّر تسجيل حركة الخزينة", headline, facts=facts, facts_layout="rows",
                      notes=notes, action=action, primary_label="مراجعة الحركة")
    if offer_funding and has_permission(con, by, "treasury.view"):
        raise FundingRequired(f"{message}؛ {action}", detail, account=account, day=day,
                              shortfall=amount - available, exclude=exclude)
    raise FundingRequired(f"{message}؛ {action}", detail)


def supplemental_sources(con, by, error: FundingRequired) -> list[tuple[str, SupplementalFunding]]:
    """List eligible sources for a dated shortfall without exposing figures to an unauthorized user."""
    if not (error.shortfall and error.account in PROTECTED_MONEY_ACCOUNTS
            and has_permission(con, by, "treasury.view") and has_permission(con, by, "treasury.manage")):
        return []
    result = [(f"تمويل من الشريك: {name}", SupplementalFunding(error.shortfall, partner_id=pid))
              for pid, name, _account, _active, _balance in list_partners(con, active_only=True)]
    for code in MONEY_ACCOUNTS:
        if code in (error.account, error.exclude):
            continue
        row = con.execute("SELECT name, active, postable FROM accounts WHERE code=?", (code,)).fetchone()
        if row and row[1] and row[2] and _available_for_debit(con, code, error.day) >= error.shortfall:
            result.append((f"تحويل من: {row[0]}", SupplementalFunding(error.shortfall, source_account=code)))
    result.extend((f"تمويل من المسؤول: {name}", SupplementalFunding(error.shortfall, creditor_id=cid))
                  for cid, name, _balance in personal_claims(con, by))
    return result


def _short_cash(con, by, kind: str, account: str, other: str, amount: int) -> tuple[str, Guidance]:
    """Figures appear only for users who may view the treasury; others get the plain warning."""
    action = "راجع الحركة لتعديل المبلغ أو اختيار حساب آخر، أو تابع ليصبح الرصيد سالبًا."
    def name(code: str) -> str:
        return con.execute("SELECT name FROM accounts WHERE code=?", (code,)).fetchone()[0]

    summary = f"{LABELS[kind]} إلى «{name(other)}»" if kind == "transfer" else LABELS[kind]
    if by is None or not has_permission(con, by, "treasury.view"):
        detail = Guidance("warning", "تأكيد حركة الخزينة", "رصيد الحساب الدافع غير كافٍ", summary=summary,
                          action=action, primary_label="مراجعة الحركة", proceed_label="متابعة رغم العجز")
        return "رصيد الحساب الدافع لا يكفي، وسيصبح سالبًا", detail
    balance = ledger.account_balance(con, account)
    payer = name(account)
    detail = Guidance(
        "warning", "تأكيد حركة الخزينة", f"رصيد {payer} غير كافٍ", summary=summary, facts_layout="rows",
        facts=(Fact("الرصيد المتاح", f"{fmt(balance)} ج.م"), Fact("المبلغ المطلوب", f"{fmt(amount)} ج.م"),
               Fact("العجز", f"{fmt(amount - balance)} ج.م", True)),
        action=f"إذا تابعت سيصبح رصيد {payer} سالبًا. يمكنك العودة لتعديل المبلغ أو اختيار حساب آخر.",
        primary_label="مراجعة الحركة", proceed_label="متابعة رغم العجز")
    return (f"رصيد الحساب الدافع لا يكفي: «{payer}» رصيده {fmt(balance)} والمطلوب {fmt(amount)} "
            f"والعجز {fmt(amount - balance)}؛ ألغِ واختر حسابًا آخر أو عدّل المبلغ، أو تابع ليصبح الرصيد سالبًا"), detail


def _warnings(con, by, kind, day, amount, debit, credit, partner_id, supplier_id,
              skip_closed=False) -> tuple[list[str], tuple[Guidance, ...]]:
    out, details = [], []
    if credit in MONEY_ACCOUNTS and credit not in PROTECTED_MONEY_ACCOUNTS and ledger.account_balance(con, credit) < amount:
        text, detail = _short_cash(con, by, kind, credit, debit, amount)
        out.append(text)
        details.append(detail)
    closed = cash_closing.last_closed_date(con)
    if closed and day < closed and not skip_closed:
        out.append(f"التاريخ يقع في فترة مُقفلة (آخر إقفال {closed})")
    if kind == "supplier_payment":
        owed = supplier_owed(con, supplier_id)
        if amount > owed:
            out.append(f"المبلغ أكبر من مستحقات المورد ({fmt(max(owed, 0))})؛ سيُسجَّل الفرق دفعة مقدمة")
    if kind == "partner_withdrawal" and amount > partner_balance(con, partner_id):
        out.append("السحب يتجاوز رصيد جاري الشريك؛ سيصبح مدينًا للشركة")
    same = con.execute(
        "SELECT 1 FROM treasury_movements m WHERE m.kind=? AND m.movement_date=? AND m.amount=? "
        "AND m.debit_account=? AND m.credit_account=? AND coalesce(m.partner_id,0)=? AND coalesce(m.supplier_id,0)=? "
        "AND NOT EXISTS (SELECT 1 FROM treasury_movements r WHERE r.reverses_id = m.id) LIMIT 1",
        (kind, day, amount, debit, credit, partner_id or 0, supplier_id or 0)).fetchone()
    if same:
        out.append("سُجّلت حركة مماثلة (النوع والمبلغ والتاريخ والطرف) من قبل")
    if details and len(out) > len(details):          # the short-cash warning is always first
        details = [replace(details[0], notes=tuple(out[1:]))]
    return out, tuple(details)


def reverse_movement(con: sqlite3.Connection, by, *, request_key: str, movement_id: int, memo: str) -> PostedMovement:
    """Mirrors a movement with a new entry dated today; the original stays untouched."""
    _require_manage(con, by)
    key = _key(request_key)
    memo = (memo or "").strip()
    if not memo:
        raise TreasuryError("سبب العكس مطلوب")
    with transaction(con):
        _require_manage(con, by)
        h = _digest("reversal", movement_id, memo)
        old = con.execute("SELECT id, number, amount, payload_hash FROM treasury_movements WHERE request_key=?",
                          (key,)).fetchone()
        if old:
            if old[3] != h:
                raise TreasuryError("مفتاح الطلب سبق استخدامه لحركة بمحتوى مختلف")
            return PostedMovement(old[0], old[1], old[2], True)
        src = con.execute("SELECT kind, number, amount, debit_account, credit_account, partner_id, supplier_id "
                          "FROM treasury_movements WHERE id=?", (movement_id,)).fetchone()
        if src is None:
            raise TreasuryError("الحركة غير موجودة")
        if src[0] == "reversal":
            raise TreasuryError("لا يُعكس مستند عكسي")
        if con.execute("SELECT 1 FROM treasury_movements WHERE reverses_id=?", (movement_id,)).fetchone():
            raise TreasuryError("الحركة معكوسة من قبل")
        day = date.today().isoformat()
        _require_funded(con, by, src[3], day, src[2])
        new_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM treasury_movements").fetchone()[0]
        number = f"TM-{day[:4]}-{new_id:06d}"
        entry_id = ledger.post_entry(con, by, day, "treasury_movement", new_id,
                                     f"{LABELS['reversal']} {src[1]} {number}: {memo}",
                                     [(src[4], src[2], 0), (src[3], 0, src[2])])
        columns = ("id, number, request_key, payload_hash, kind, movement_date, amount, debit_account, "
                   "credit_account, partner_id, supplier_id, memo, reverses_id, journal_entry_id, user_id")
        values = (new_id, number, key, h, "reversal", day, src[2], src[4], src[3], src[5], src[6],
                  memo, movement_id, entry_id, by.id)
        if src[0] in VAT_KINDS:
            period = con.execute("SELECT vat_period_end FROM treasury_movements WHERE id=?", (movement_id,)).fetchone()[0]
            columns += ", vat_period_end"
            values += (period,)
        marks = ",".join("?" for _ in values)
        con.execute(f"INSERT INTO treasury_movements ({columns}) VALUES ({marks})", values)
        audit(con, by, "treasury.reverse", "treasury_movement", new_id, f"{number} عكس {src[1]}")
    return PostedMovement(new_id, number, src[2], False)


def close_and_hand_over(con: sqlite3.Connection, by, *, request_key: str, closing_date: str, counted: int,
                        expected_book: int, memo: str | None, handover: int, partner_id: int | None = None,
                        bank_account: str | None = None, confirmed: bool = False) -> cash_closing.Closed:
    """Closes the till and moves the surplus out in one transaction; a failed handover undoes the closing."""
    _require_manage(con, by)
    if type(handover) is not int or not 0 < handover <= counted:
        raise TreasuryError("مبلغ التسليم يجب أن يكون موجبًا ولا يزيد على العد الفعلي")
    if bool(partner_id) == bool(bank_account):
        raise TreasuryError("اختر شريكًا أو حسابًا بنكيًا للتسليم")
    kind = "partner_withdrawal" if partner_id else "transfer"
    today = date.today().isoformat()
    other = bank_account if kind == "transfer" else None
    ckey, cday = cash_closing.prepare_close(con, by, request_key, closing_date, counted)
    # The closing key also derives the movement key, so a replay of the pair returns both unchanged.
    key, memo_h, reference, day, pid, sid = _prepare(
        con, by, ckey + ":h", kind, handover, "تسليم فائض الصندوق بعد الإقفال", "1110", other, partner_id, None,
        today, None)
    memo = (memo or "").strip() or None
    with transaction(con):
        closed = cash_closing.close_in_tx(con, by, ckey, cday, counted, expected_book, memo)
        _post_locked(con, by, key, kind, handover, memo_h, "1110", other, pid, sid, day, reference, confirmed, True)
    return closed
