"""Instalment contract: collects the down payment and books the markup against deferred interest."""
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import date

from morv.core import eir
from morv.core import installments as calc
from morv.core import validate
from morv.core.sales_rules import PAYMENT_ACCOUNT
from morv.core import installment_tax as tax_calc
from morv.infra import customer_receipts, installment_clauses, installment_tax, ledger, settings, shop
from morv.infra.db.connection import transaction
from morv.infra.users import audit, has_permission

RECEIVABLE_ACCOUNT = "1320"
DEFERRED_INTEREST_ACCOUNT = "2410"
OUTPUT_VAT_ACCOUNT = "2350"
DOWN_METHODS = ("cash", "card", "transfer", "wallet")


class ContractError(ValueError):
    """Contract refused, with a message fit to show."""


@dataclass(frozen=True)
class Guarantor:
    name: str = ""
    mobile: str = ""
    national_id: str = ""
    relation: str = ""


@dataclass(frozen=True)
class PostedContract:
    id: int
    number: str
    months: int
    monthly: int
    contract_total: int
    replayed: bool


@dataclass(frozen=True)
class PostedPayment:
    id: int
    number: str
    amount: int
    replayed: bool


@dataclass(frozen=True)
class PostedPaymentReversal:
    id: int
    number: str
    payment_id: int
    amount: int
    replayed: bool


COLLECT_METHODS = ("cash", "card", "transfer", "wallet")


def _hash(sale_id, day, down, rate_bp, months, first_due, down_method, tax_method=None, collection=None) -> str:
    body = [sale_id, day, down, rate_bp, months, first_due, down_method]
    if tax_method:
        body.append(tax_method)
    if collection == tax_calc.MONTHLY:
        body.append(collection)
    return hashlib.sha256(json.dumps(body, ensure_ascii=False).encode("utf-8")).hexdigest()


def _sale(con: sqlite3.Connection, sale_id: int) -> tuple:
    row = con.execute("SELECT id, number, sale_date, total, customer_id FROM sales WHERE id=?", (sale_id,)).fetchone()
    if not row:
        raise ContractError("الفاتورة غير موجودة")
    if row[4] is None:
        raise ContractError("فاتورة بلا عميل مسجّل؛ لا يُبنى عليها عقد")
    owed = con.execute("SELECT coalesce(sum(amount), 0) FROM sale_payments WHERE sale_id=? AND method='installment'",
                       (sale_id,)).fetchone()[0]
    if owed != row[3]:
        raise ContractError("هذه الفاتورة لم تُرحَّل بوسيلة التقسيط بكامل قيمتها")
    if con.execute("SELECT 1 FROM installment_contracts WHERE sale_id=?", (sale_id,)).fetchone():
        raise ContractError("لهذه الفاتورة عقد تقسيط بالفعل")
    return row


def post_contract(con: sqlite3.Connection, by, *, request_key: str, sale_id: int, down: int, rate_bp: int,
                  months: int, first_due: str, national_id: str, down_method: str | None = None,
                  contract_date: str | None = None, guarantor: Guarantor | None = None,
                  notes: str | None = None, tax_method: str | None = None,
                  expected_tax: int | None = None, tax_collection: str = tax_calc.UPFRONT,
                  clauses: installment_clauses.ClauseSet | None = None) -> PostedContract:
    """Posts the contract, its schedule and its entry together, or writes nothing at all.

    Interest VAT, when active, is booked to output VAT in full at signing, never into the interest or EIR.
    Upfront: paid at signing with tax_method. Monthly: added to the receivable and spread beside the rows.
    """
    if by is None or not has_permission(con, by, "installments.manage"):
        raise ContractError("لا تملك صلاحية اعتماد عقود التقسيط")
    key = (request_key or "").strip()
    if len(key) < 8:
        raise ContractError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    try:
        day = ledger.valid_date(contract_date or date.today().isoformat(), "تاريخ العقد")
        nid = validate.national_id(national_id)
    except (ledger.LedgerError, validate.ValidationError) as e:
        raise ContractError(str(e)) from e
    if down and down_method not in DOWN_METHODS:
        raise ContractError("طريقة تحصيل المقدم مطلوبة")
    if not down:
        down_method = None
    if tax_collection not in tax_calc.COLLECTIONS:
        raise ContractError("طريقة تحصيل ضريبة الفوائد غير معروفة")

    with transaction(con):
        if by is None or not has_permission(con, by, "installments.manage"):
            raise ContractError("لا تملك صلاحية اعتماد عقود التقسيط")
        h = _hash(sale_id, day, down, rate_bp, months, first_due, down_method, tax_method, tax_collection)
        clauses_supported = installment_clauses.supported(con)
        if not clauses_supported and clauses is not None:
            raise ContractError("يلزم ترقية قاعدة البيانات لحفظ شروط العقد")
        if clauses is not None and not isinstance(clauses, installment_clauses.ClauseSet):
            raise ContractError("شروط العقد غير صالحة")
        clause_column = "contract_clauses" if clauses_supported else "NULL"
        old = con.execute(f"SELECT id, number, months, instalments_total, contract_total, payload_hash, {clause_column} "
                          "FROM installment_contracts WHERE request_key=?", (key,)).fetchone()
        if old:
            if old[5] != h or (clauses is not None and
                               installment_clauses.decode(old[6]) != clauses):
                raise ContractError("مفتاح الطلب سبق استخدامه لعقد بمحتوى مختلف")
            return PostedContract(old[0], old[1], old[2], old[3] // old[2], old[4], True)
        snapshot = clauses
        if clauses_supported and snapshot is None:
            try:
                snapshot = installment_clauses.load(con)
            except installment_clauses.ClauseError as e:
                raise ContractError(str(e)) from e
        sale = _sale(con, sale_id)
        if day < sale[2]:
            raise ContractError("تاريخ العقد قبل تاريخ الفاتورة")
        try:
            terms = calc.plan(sale[3], down, rate_bp, months, first_due)
        except calc.InstalmentError as e:
            raise ContractError(str(e)) from e
        if terms.rows[0].due_date < day:
            raise ContractError("تاريخ أول قسط قبل تاريخ العقد")
        # A schedule the interest engine cannot price would be accepted here and blocked for ever there.
        try:
            eir.calculate(terms.financed, day, [(row.due_date, row.amount) for row in terms.rows])
        except eir.EirError as e:
            raise ContractError("لا تُحسب الفائدة الفعلية لهذا الجدول: القسط الأول بتاريخ العقد يغطي المبلغ الممول كله؛ "
                                "أجّل أول قسط أو عدّل المقدم أو النسبة أو عدد الأشهر") from e
        customer = con.execute("SELECT active,national_id,address,work_place,credit_limit FROM customers WHERE id=?",
                               (sale[4],)).fetchone()
        if not customer or not customer[0]:
            raise ContractError("العميل موقوف")
        try:
            recorded_nid = validate.national_id(customer[1] or "")
        except validate.ValidationError as e:
            raise ContractError(str(e)) from e
        if recorded_nid and nid and recorded_nid != nid:
            raise ContractError("تغير الرقم القومي في بطاقة العميل؛ أعد فتح العقد")
        nid = recorded_nid or nid
        if not nid:
            raise ContractError("الرقم القومي مطلوب لاعتماد العقد")
        try:
            itax = installment_tax.quote(con, sale_id=sale_id, sale_date=sale[2], financed=terms.financed,
                                         gross=terms.cash_price, markup=terms.markup, months=months)
        except tax_calc.InterestTaxError as e:
            raise ContractError(str(e)) from e
        tax = itax.tax if itax else 0
        if expected_tax is not None and expected_tax != tax:
            raise ContractError("تغيّرت ضريبة الفوائد عن المعروضة؛ راجع العقد قبل الاعتماد")
        monthly = bool(itax) and tax_collection == tax_calc.MONTHLY
        if tax and not monthly and tax_method not in DOWN_METHODS:
            raise ContractError("طريقة دفع ضريبة الفوائد عند التعاقد مطلوبة")

        # The invoice is already in receivables. Count only net new debt at signing.
        # Reducing existing debt remains possible even above the current limit.
        increase = terms.markup + (tax if monthly else 0) - down
        if increase > 0:
            capacity = customer_receipts.credit_capacity(con, sale[4], customer[4])
            debt = customer_receipts.credit_exposure(con, sale[4])
            if debt + increase > capacity:
                raise ContractError("يتجاوز اعتماد العقد حد ائتمان العميل؛ عدّل المقدم أو شروط التقسيط")

        contract_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM installment_contracts").fetchone()[0]
        number = f"IC-{day[:4]}-{contract_id:06d}"
        entry = []
        if down:
            entry += [(PAYMENT_ACCOUNT[down_method], down, 0), (RECEIVABLE_ACCOUNT, 0, down)]
        if terms.markup:
            entry += [(RECEIVABLE_ACCOUNT, terms.markup, 0), (DEFERRED_INTEREST_ACCOUNT, 0, terms.markup)]
        if tax:
            booked = RECEIVABLE_ACCOUNT if monthly else PAYMENT_ACCOUNT[tax_method]
            entry += [(booked, tax, 0), (OUTPUT_VAT_ACCOUNT, 0, tax)]
        entry_id = None
        if entry:
            try:
                entry_id = ledger.post_entry(con, by, day, "installment_contract", contract_id,
                                             f"عقد تقسيط {number} على {sale[1]}", entry)
            except ledger.LedgerError as e:
                raise ContractError(str(e)) from e
        g = guarantor or Guarantor()
        columns = ("id, number, request_key, payload_hash, sale_id, customer_id, contract_date, cash_price, down, "
                   "financed, rate_bp, markup, months, instalments_total, contract_total, first_due, down_method, "
                   "national_id, address, work_place, guarantor_name, guarantor_mobile, guarantor_nid, "
                   "guarantor_relation, notes, journal_entry_id, user_id")
        values = [contract_id, number, key, h, sale_id, sale[4], day, terms.cash_price, down, terms.financed, rate_bp,
                  terms.markup, months, terms.instalments_total, terms.contract_total, terms.rows[0].due_date,
                  down_method, nid, customer[2], customer[3],
                  g.name.strip() or None, g.mobile.strip() or None, g.national_id.strip() or None,
                  g.relation.strip() or None, (notes or "").strip() or None, entry_id, by.id]
        if clauses_supported:
            columns += ", contract_clauses"
            values.append(installment_clauses.encode_contract(snapshot, shop.load(con)))
        if itax:
            columns += ", " + ", ".join(_TAX_COLUMNS)
            values += _tax_values(con, itax, None if monthly else tax_method, tax_collection)
        con.execute(f"INSERT INTO installment_contracts ({columns}) VALUES ({','.join('?' * len(values))})", values)
        shares = tax_calc.split_monthly(tax, months) if monthly else (0,) * months
        for r, share in zip(terms.rows, shares, strict=True):
            cols, vals = "contract_id, no, due_date, principal, markup, amount, balance_after", [
                contract_id, r.no, r.due_date, r.principal, r.markup, r.amount, r.balance_after]
            if monthly:
                cols, vals = cols + ", tax", vals + [share]
            con.execute(f"INSERT INTO installment_rows ({cols}) VALUES ({','.join('?' * len(vals))})", vals)
        audit(con, by, "installment.contract", "installment_contract", contract_id,
              f"{number} · {terms.contract_total} · {months}")
    return PostedContract(contract_id, number, months, terms.monthly, terms.contract_total, False)


_TAX_COLUMNS = ("tax_method", "tax_reference_bp", "tax_reference_date", "tax_rate_bp", "tax_base",
                "tax_reference_interest", "tax_taxable_interest", "tax_amount", "tax_pay_method", "tax_collection")


def _tax_values(con: sqlite3.Connection, itax, pay_method, collection) -> list:
    """Snapshot stored in the contract: method, reference rate and its date, VAT rate and every amount."""
    return [itax.method, itax.reference_bp, settings.get(con, "tax.installment.reference_date"), itax.rate_bp,
            itax.base, itax.reference_interest, itax.taxable_interest, itax.tax, pay_method if itax.tax else None, collection]


def _payment_hash(contract_id, day, amount, method) -> str:
    return hashlib.sha256(json.dumps([contract_id, day, amount, method], ensure_ascii=False).encode("utf-8")).hexdigest()


def remaining_rows(con: sqlite3.Connection, contract_id: int) -> list[tuple]:
    """Unpaid/partly-paid rows, oldest due first: (row_id, no, due_date, amount, remaining)."""
    rows = con.execute(
        "SELECT r.id, r.no, r.due_date, r.amount + r.tax, "
        "r.amount + r.tax - coalesce((SELECT sum(l.amount) FROM installment_line_events l "
        "WHERE l.row_id=r.id),0) - coalesce((SELECT sum(a.amount) "
        "FROM installment_return_allocations a WHERE a.row_id=r.id),0) AS remaining "
        "FROM installment_rows r WHERE r.contract_id=? ORDER BY r.no", (contract_id,)).fetchall()
    return [r for r in rows if r[4] > 0]


# Every entry that the contract's own documents posted; a cancelled contract nets to zero on each of its accounts.
_CONTRACT_NET = (
    "WITH docs(kind, id) AS ("
    "SELECT 'sale', sale_id FROM installment_contracts WHERE id = :contract "
    "UNION ALL SELECT 'installment_contract', id FROM installment_contracts WHERE id = :contract "
    "UNION ALL SELECT 'installment_payment', id FROM installment_payments WHERE contract_id = :contract "
    "UNION ALL SELECT 'installment_payment_reversal', v.id FROM installment_payment_reversals v "
    "JOIN installment_payments p ON p.id = v.payment_id WHERE p.contract_id = :contract "
    "UNION ALL SELECT 'interest_recognition', id FROM interest_recognitions WHERE contract_id = :contract "
    "UNION ALL SELECT 'interest_recognition_reversal', v.id FROM interest_recognition_reversals v "
    "JOIN interest_recognitions r ON r.id = v.recognition_id WHERE r.contract_id = :contract "
    "UNION ALL SELECT 'sale_return', r.id FROM sale_returns r JOIN installment_contracts c ON c.sale_id = r.sale_id "
    "WHERE c.id = :contract) "
    "SELECT 1 FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id "
    "JOIN docs d ON d.kind = e.source_type AND d.id = e.source_id "
    "WHERE e.status = 'posted' AND l.account_code IN ('1320', '2410', '4140') "
    "GROUP BY l.account_code HAVING sum(l.debit - l.credit) <> 0 LIMIT 1")


def cancellation(con: sqlite3.Connection, contract_id: int) -> tuple[str, str] | None:
    """(return number, date) of the one full return that settled the contract, if the ledger confirms it."""
    settled = con.execute(
        "SELECT r.number, r.return_date FROM installment_return_adjustments a JOIN sale_returns r ON r.id=a.return_id "
        "JOIN installment_contracts c ON c.id = a.contract_id WHERE c.id = ? AND a.principal = c.cash_price "
        "AND a.markup = c.markup AND (SELECT count(*) FROM installment_return_adjustments "
        "WHERE contract_id = c.id) = 1", (contract_id,)).fetchone()
    if settled is None or remaining_rows(con, contract_id):
        return None
    return None if con.execute(_CONTRACT_NET, {"contract": contract_id}).fetchone() else settled


def _latest_reversal_day(con, contract_id: int) -> str | None:
    """Date of the newest collection reversal on a contract; None if none or the table is absent."""
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='installment_payment_reversals'").fetchone() is None:
        return None
    return con.execute("SELECT max(v.reversal_date) FROM installment_payment_reversals v "
                       "JOIN installment_payments p ON p.id = v.payment_id WHERE p.contract_id=?",
                       (contract_id,)).fetchone()[0]


def collect_payment(con: sqlite3.Connection, by, *, request_key: str, contract_id: int, amount: int, method: str,
                    payment_date: str | None = None, notes: str | None = None) -> PostedPayment:
    """Posts a payment against a contract's outstanding rows (oldest due first), or writes nothing at all."""
    if by is None or not has_permission(con, by, "installments.manage"):
        raise ContractError("لا تملك صلاحية تحصيل أقساط التقسيط")
    key = (request_key or "").strip()
    if len(key) < 8:
        raise ContractError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    if type(amount) is not int or amount <= 0:
        raise ContractError("مبلغ التحصيل يجب أن يكون عددًا صحيحًا أكبر من صفر")
    if method not in COLLECT_METHODS:
        raise ContractError("طريقة التحصيل غير صالحة")
    try:
        day = ledger.valid_date(payment_date or date.today().isoformat(), "تاريخ التحصيل")
    except ledger.LedgerError as e:
        raise ContractError(str(e)) from e

    with transaction(con):
        if by is None or not has_permission(con, by, "installments.manage"):
            raise ContractError("لا تملك صلاحية تحصيل أقساط التقسيط")
        h = _payment_hash(contract_id, day, amount, method)
        old = con.execute("SELECT id, number, amount, payload_hash FROM installment_payments WHERE request_key=?",
                          (key,)).fetchone()
        if old:
            if old[3] != h:
                raise ContractError("مفتاح الطلب سبق استخدامه لتحصيل بمحتوى مختلف")
            return PostedPayment(old[0], old[1], old[2], True)
        contract = con.execute("SELECT id, number, contract_date FROM installment_contracts WHERE id=?",
                               (contract_id,)).fetchone()
        if not contract:
            raise ContractError("العقد غير موجود")
        if day < contract[2]:
            raise ContractError("تاريخ التحصيل قبل تاريخ العقد")
        latest_payment = con.execute(
            "SELECT max(payment_date) FROM installment_payments WHERE contract_id=?", (contract_id,)).fetchone()[0]
        if latest_payment is not None and day < latest_payment:
            raise ContractError("تاريخ التحصيل يسبق آخر تحصيل مسجل لهذا العقد")
        undone = _latest_reversal_day(con, contract_id)
        if undone is not None and day < undone:
            raise ContractError(f"تاريخ التحصيل يسبق تاريخ عكس تحصيل سابق لهذا العقد ({undone})")
        due = remaining_rows(con, contract_id)
        if not due:
            raise ContractError("لا يوجد مبلغ مستحق على هذا العقد")
        if amount > sum(r[4] for r in due):
            raise ContractError("مبلغ التحصيل أكبر من المتبقي على العقد")

        payment_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM installment_payments").fetchone()[0]
        number = f"IP-{day[:4]}-{payment_id:06d}"
        entry_id = ledger.post_entry(con, by, day, "installment_payment", payment_id,
                                     f"تحصيل قسط {number} على {contract[1]}",
                                     [(PAYMENT_ACCOUNT[method], amount, 0), (RECEIVABLE_ACCOUNT, 0, amount)])
        con.execute(
            "INSERT INTO installment_payments (id, number, request_key, payload_hash, contract_id, payment_date, "
            "method, amount, notes, journal_entry_id, user_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (payment_id, number, key, h, contract_id, day, method, amount, (notes or "").strip() or None,
             entry_id, by.id))
        left = amount
        for row_id, _, _, _, remaining in due:
            if left <= 0:
                break
            take = min(left, remaining)
            con.execute("INSERT INTO installment_payment_lines (payment_id, row_id, amount) VALUES (?,?,?)",
                        (payment_id, row_id, take))
            left -= take
        audit(con, by, "installment.payment", "installment_payment", payment_id, f"{number} · {amount}")
    return PostedPayment(payment_id, number, amount, False)


def reverse_payment(con: sqlite3.Connection, by, *, request_key: str, payment_id: int, reason: str) -> PostedPaymentReversal:
    """Reverses one collection once with a mirrored entry dated today; the receipt stays as posted."""
    if by is None or not has_permission(con, by, "installments.manage"):
        raise ContractError("لا تملك صلاحية عكس تحصيل أقساط التقسيط")
    key = (request_key or "").strip()
    if len(key) < 8:
        raise ContractError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise ContractError("سبب العكس مطلوب (3 أحرف على الأقل)")
    digest = hashlib.sha256(json.dumps([payment_id, reason], ensure_ascii=False).encode("utf-8")).hexdigest()
    with transaction(con):
        if not has_permission(con, by, "installments.manage"):
            raise ContractError("لا تملك صلاحية عكس تحصيل أقساط التقسيط")
        old = con.execute("SELECT v.id, v.number, v.payment_id, v.payload_hash, p.amount "
                          "FROM installment_payment_reversals v JOIN installment_payments p ON p.id = v.payment_id "
                          "WHERE v.request_key=?", (key,)).fetchone()
        if old:
            if old[3] != digest:
                raise ContractError("مفتاح الطلب سبق استخدامه لعكس بمحتوى مختلف")
            return PostedPaymentReversal(old[0], old[1], old[2], old[4], True)
        pay = con.execute("SELECT p.number, p.method, p.amount, p.contract_id, c.number, c.sale_id "
                          "FROM installment_payments p JOIN installment_contracts c ON c.id = p.contract_id "
                          "WHERE p.id=?", (payment_id,)).fetchone()
        if pay is None:
            raise ContractError("التحصيل غير موجود")
        if con.execute("SELECT 1 FROM installment_payment_reversals WHERE payment_id=?", (payment_id,)).fetchone():
            raise ContractError("التحصيل معكوس سابقًا")
        if con.execute("SELECT 1 FROM sale_returns WHERE sale_id=? LIMIT 1", (pay[5],)).fetchone() or con.execute(
                "SELECT 1 FROM installment_return_adjustments WHERE contract_id=? LIMIT 1", (pay[3],)).fetchone():
            raise ContractError("عكس التحصيل موقوف لعقد له مرتجع أو تسوية مديونية")
        day = date.today().isoformat()
        rev_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM installment_payment_reversals").fetchone()[0]
        number = f"IPR-{day[:4]}-{rev_id:06d}"
        try:
            entry_id = ledger.post_entry(con, by, day, "installment_payment_reversal", rev_id,
                                         f"عكس تحصيل قسط {pay[0]} على {pay[4]} {number}: {reason}",
                                         [(RECEIVABLE_ACCOUNT, pay[2], 0), (PAYMENT_ACCOUNT[pay[1]], 0, pay[2])])
        except ledger.LedgerError as e:
            raise ContractError(str(e)) from e
        con.execute("INSERT INTO installment_payment_reversals (id, number, request_key, payload_hash, payment_id, "
                    "reversal_date, reason, journal_entry_id, user_id) VALUES (?,?,?,?,?,?,?,?,?)",
                    (rev_id, number, key, digest, payment_id, day, reason, entry_id, by.id))
        audit(con, by, "installment.payment_reverse", "installment_payment_reversal", rev_id,
              f"{number} عكس {pay[0]} · {pay[2]}")
    return PostedPaymentReversal(rev_id, number, payment_id, pay[2], False)
