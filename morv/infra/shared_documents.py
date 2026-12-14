"""Resolve shared financial document snapshots without choosing a communication channel."""
from dataclasses import dataclass

from morv.infra import customer_deposits, installment_view, party_ledger, purchase_view, reports, supplier_statement, users

KINDS = {
    "installment_contract": ("customer", "installments.manage", "عقد بيع بالتقسيط"),
    "installment_original_schedule": ("customer", "installments.manage", "جدول الأقساط الأصلي"),
    "installment_bundle": ("customer", "installments.manage", "العقد مع جدول الأقساط"),
    "installment_schedule": ("customer", "installments.manage", "كشف حالة سداد الأقساط"),
    "customer_deposit": ("customer", "receipts.post", "مستند عربون"),
    "supplier_payment": ("supplier", "treasury.manage", "سند سداد مورد"),
    "purchase_invoice": ("supplier", "purchases.post", "بيان فاتورة شراء"),
    "customer_operations": ("customer", "reports.view", "كشف عمليات العميل"),
    "supplier_operations": ("supplier", "reports.view", "كشف عمليات المورد"),
    "customer_installment_statement": ("customer", "reports.view", "كشف حساب التقسيط"),
    "customer_deposit_statement": ("customer", "reports.view", "كشف حساب العربون"),
}

ACCOUNT_MODES = {
    "customer_operations": "all",
    "supplier_operations": "all",
    "customer_installment_statement": "1320",
    "customer_deposit_statement": "2340",
}


@dataclass(frozen=True)
class AccountScope:
    start: str = ""
    end: str = ""
    kind: str = ""
    query: str = ""
    oldest: bool = False


def account_kind(party, mode):
    return next((kind for kind, account_mode in ACCOUNT_MODES.items()
                 if account_mode == mode and KINDS[kind][0] == party), None)


def account_context(con, by, kind, identity, scope):
    """Validate captured scope without scanning the entire report for menu eligibility."""
    if kind not in ACCOUNT_MODES or type(identity) is not int or identity <= 0:
        raise ValueError("هوية كشف الحساب غير صالحة")
    if (type(scope) is not AccountScope
            or any(type(v) is not str for v in (scope.start, scope.end, scope.kind, scope.query))
            or type(scope.oldest) is not bool):
        raise ValueError("نطاق كشف الحساب غير صالح")
    party, permission, _ = KINDS[kind]
    users.require(con, by, permission, ValueError)
    mode = ACCOUNT_MODES[kind]
    allowed, _ = party_ledger._authorized(con, by, party, mode)
    start, end = party_ledger._dates(scope.start, scope.end)
    if mode != "all" and (scope.kind or scope.query or scope.oldest):
        raise ValueError("كشف الحساب المالي يشمل كامل الفترة")
    if scope.kind and scope.kind not in allowed:
        raise ValueError("لا تملك صلاحية عرض هذا النوع من العمليات")
    return identity, f"{start or 'start'}_{end or 'end'}"


@dataclass(frozen=True)
class DepositDocument:
    number: str
    name: str
    kind: str
    day: str
    method: str | None
    amount: int
    notes: str | None


def _one(con, sql, args):
    row = con.execute(sql, args).fetchone()
    if row is None:
        raise ValueError("المستند غير موجود أو معكوس")
    return row


def supplier_payment_table(kind, number, day, name, amount, state):
    """Render the same posted supplier document for local review and external sharing."""
    if kind not in ("supplier_payment", "supplier_direct", "payment_reversal", "supplier_direct_reversal"):
        raise ValueError("نوع سند المورد غير صالح")
    label = "سند " + supplier_statement.TEXTS[kind]
    subtitle = f"{name} · التاريخ {day}"
    if state != "مثبت بالدفتر":
        subtitle += " · الحالة: " + state
    return reports.Table("supplier_payment", f"{label} {number}", subtitle,
                         ("البيان", "المبلغ (ج.م)"), (reports.TEXT, reports.MONEY),
                         (("grand", ("المبلغ المعكوس" if state == "مستند عكس" else "المبلغ المسدد", amount)),))


def resolve(con, kind, identity, *, by=None, account_scope=None):
    if type(kind) is not str or kind not in KINDS or type(identity) is not int or identity <= 0:
        raise ValueError("هوية المستند غير صالحة")
    if kind in ACCOUNT_MODES:
        party_id, number = account_context(con, by, kind, identity, account_scope)
        table = party_ledger.report(con, by, KINDS[kind][0], identity,
                                    mode=ACCOUNT_MODES[kind], start=account_scope.start, end=account_scope.end,
                                    kind=account_scope.kind, query=account_scope.query, oldest=account_scope.oldest)
        return party_id, number, table
    if account_scope is not None:
        raise ValueError("نطاق كشف الحساب لا يخص هذا المستند")
    if kind == "purchase_invoice":
        return purchase_view.invoice_document(con, identity)
    if kind == "supplier_payment":
        party, name, number, day, amount = _one(con,
            "SELECT m.supplier_id,s.name,m.number,m.movement_date,m.amount "
            "FROM treasury_movements m JOIN suppliers s ON s.id=m.supplier_id "
            "WHERE m.id=? AND m.kind='supplier_payment' "
            "AND NOT EXISTS(SELECT 1 FROM treasury_movements r WHERE r.reverses_id=m.id)", (identity,))
        table = supplier_payment_table(kind, number, day, name, amount, "مثبت بالدفتر")
        return party, number, table
    if kind == "customer_deposit":
        party, name = _one(con, "SELECT d.customer_id,c.name FROM customer_deposits d "
                           "JOIN customers c ON c.id=d.customer_id WHERE d.id=?", (identity,))
        rows = customer_deposits.history(con, party, document_id=identity)
        if len(rows) != 1 or rows[0][-1] or rows[0][2] not in ("deposit", "refund", "apply"):
            raise ValueError("مستند العربون غير موجود أو معكوس")
        _, number, source_kind, day, method, amount, notes, _ = rows[0]
        return party, number, DepositDocument(number, name, source_kind, day, method, amount, notes)
    party, = _one(con, "SELECT customer_id FROM installment_contracts WHERE id=?", (identity,))
    document = (installment_view.collection_view(con, identity) if kind == "installment_schedule"
                else installment_view.get_contract(con, identity))
    return party, document.number, document
