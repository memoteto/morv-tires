"""Resolve shared financial document snapshots without choosing a communication channel."""
from dataclasses import dataclass

from morv.infra import customer_deposits, installment_view, reports

KINDS = {
    "installment_contract": ("customer", "installments.manage", "عقد بيع بالتقسيط"),
    "installment_original_schedule": ("customer", "installments.manage", "جدول الأقساط الأصلي"),
    "installment_bundle": ("customer", "installments.manage", "العقد مع جدول الأقساط"),
    "installment_schedule": ("customer", "installments.manage", "كشف حالة سداد الأقساط"),
    "customer_deposit": ("customer", "receipts.post", "مستند عربون"),
    "supplier_payment": ("supplier", "treasury.manage", "سند سداد مورد"),
}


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


def resolve(con, kind, identity):
    if type(kind) is not str or kind not in KINDS or type(identity) is not int or identity <= 0:
        raise ValueError("هوية المستند غير صالحة")
    if kind == "supplier_payment":
        party, name, number, day, amount = _one(con,
            "SELECT m.supplier_id,s.name,m.number,m.movement_date,m.amount "
            "FROM treasury_movements m JOIN suppliers s ON s.id=m.supplier_id "
            "WHERE m.id=? AND m.kind='supplier_payment' "
            "AND NOT EXISTS(SELECT 1 FROM treasury_movements r WHERE r.reverses_id=m.id)", (identity,))
        table = reports.Table("email_supplier_payment", f"سند سداد مورد {number}", f"{name} · التاريخ {day}",
                              ("البيان", "المبلغ (ج.م)"), (reports.TEXT, reports.MONEY),
                              (("grand", ("المبلغ المسدد", amount)),))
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
