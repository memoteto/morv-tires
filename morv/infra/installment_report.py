"""Read-only figures for the installment reports: dues, collections, arrears and unrecognised interest."""
import sqlite3
from dataclasses import dataclass

from morv.infra import interest_review

# A row is due with its tax; returns reduce what is owed from their own date, payments count from theirs.
_ROWS = (
    "SELECT r.id AS rid, r.due_date AS due_date, c.id AS cid, c.number AS number, cu.name AS customer, "
    "r.amount + r.tax - coalesce((SELECT sum(a.amount) FROM installment_return_allocations a JOIN sale_returns sr "
    "ON sr.id = a.return_id WHERE a.row_id = r.id AND sr.return_date <= :end), 0) AS due, "
    "coalesce((SELECT sum(l.amount) FROM installment_payment_lines l JOIN installment_payments p "
    "ON p.id = l.payment_id WHERE l.row_id = r.id AND p.payment_date <= :end), 0) AS paid "
    "FROM installment_rows r JOIN installment_contracts c ON c.id = r.contract_id "
    "JOIN customers cu ON cu.id = c.customer_id WHERE c.contract_date <= :end AND {where}")


def expected(con: sqlite3.Connection, start: str, end: str) -> list[tuple]:
    """(month, contract no, customer, rows, due, collected, remaining) for rows falling due in the range."""
    sql = (f"WITH x AS ({_ROWS.format(where='r.due_date BETWEEN :start AND :end')}) "
           "SELECT substr(due_date, 1, 7), number, customer, count(*), sum(due), sum(min(paid, due)), "
           "sum(max(due - paid, 0)) FROM x GROUP BY substr(due_date, 1, 7), cid ORDER BY 1, number")
    return con.execute(sql, {"start": start, "end": end}).fetchall()


@dataclass(frozen=True)
class Efficiency:
    rows: int
    due: int            # dues of the range after returns up to the end date
    prepaid: int        # paid before the range on those dues
    collected: int      # paid inside the range on those dues
    arrears: int        # paid inside the range on dues of earlier ranges
    early: int          # paid inside the range on dues after the range
    all_paid: int       # every instalment payment line dated inside the range

    @property
    def required(self) -> int:
        return self.due - self.prepaid

    @property
    def remaining(self) -> int:
        return max(self.required - self.collected, 0)


def efficiency(con: sqlite3.Connection, start: str, end: str) -> Efficiency:
    due_rows, due, = con.execute(
        f"WITH x AS ({_ROWS.format(where='r.due_date BETWEEN :start AND :end')}) SELECT count(*), coalesce(sum(due), 0) FROM x",
        {"start": start, "end": end}).fetchone()
    prepaid, collected, arrears, early, all_paid = con.execute(
        "SELECT coalesce(sum(CASE WHEN r.due_date BETWEEN :start AND :end AND p.payment_date < :start THEN l.amount END), 0), "
        "coalesce(sum(CASE WHEN r.due_date BETWEEN :start AND :end AND p.payment_date >= :start THEN l.amount END), 0), "
        "coalesce(sum(CASE WHEN r.due_date < :start AND p.payment_date >= :start THEN l.amount END), 0), "
        "coalesce(sum(CASE WHEN r.due_date > :end AND p.payment_date >= :start THEN l.amount END), 0), "
        "coalesce(sum(CASE WHEN p.payment_date >= :start THEN l.amount END), 0) "
        "FROM installment_payment_lines l JOIN installment_payments p ON p.id = l.payment_id "
        "JOIN installment_rows r ON r.id = l.row_id WHERE p.payment_date <= :end",
        {"start": start, "end": end}).fetchone()
    return Efficiency(due_rows, due, prepaid, collected, arrears, early, all_paid)


def late_contracts(con: sqlite3.Connection, end: str) -> list[tuple]:
    """Per contract: number, customer, late rows, late amount, oldest due, last payment (or empty)."""
    sql = (f"WITH x AS ({_ROWS.format(where='r.due_date < :end')}) "
           "SELECT number, customer, count(*), sum(due - paid), min(due_date), "
           "coalesce((SELECT max(p.payment_date) FROM installment_payments p WHERE p.contract_id = x.cid "
           "AND p.payment_date <= :end), '') FROM x WHERE due > paid GROUP BY cid ORDER BY min(due_date), number")
    return con.execute(sql, {"end": end}).fetchall()


def deferred_interest(con: sqlite3.Connection, end: str) -> int:
    return con.execute(
        "SELECT coalesce(sum(l.credit - l.debit), 0) FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id "
        "WHERE e.status = 'posted' AND l.account_code = '2410' AND e.entry_date <= ?", (end,)).fetchone()[0]


def unrecognised(con: sqlite3.Connection, end: str) -> list[tuple]:
    """Per month not yet in the ledger: number, customer, period, amount or None, status text, reason."""
    names = dict(con.execute("SELECT c.id, cu.name FROM installment_contracts c JOIN customers cu ON cu.id = c.customer_id"))
    status = {interest_review.READY: "جاهز للترحيل", interest_review.BLOCKED: "يحتاج قرارًا",
              interest_review.MISDATED: "مرحّل بتاريخ لاحق"}
    return [(i.number, names[i.contract_id], i.period, i.amount, status[i.status], i.reason)
            for i in sorted(interest_review.review(con, end), key=lambda i: (i.period, i.number))]
