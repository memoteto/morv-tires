"""Build the same external-safe ledger statement for both communication channels."""
from datetime import date

from morv.infra import customer_statement, ledger, reports, supplier_statement


def build(con, kind, party_id, name, date_from, date_to):
    if kind not in ("customer", "supplier"):
        raise ValueError("نوع كشف الحساب غير صالح")
    try:
        start = ledger.valid_date(date_from, "تاريخ البداية")
        end = ledger.valid_date(date_to, "تاريخ النهاية")
        if start > end:
            raise ledger.LedgerError("تاريخ البداية بعد تاريخ النهاية")
        if kind == "customer":
            if any(row[0] <= end for row in customer_statement.unassigned(con)):
                raise ledger.LedgerError("توجد حركات في حساب العملاء غير مرتبطة بعميل؛ راجع الدفتر")
            data = customer_statement.statement(con, party_id, start, end)
        else:
            data = supplier_statement.statement(con, party_id, start, end)
    except (LookupError, ValueError) as error:
        raise ValueError(str(error)) from error
    label = {'customer': 'العميل', 'supplier': 'المورد'}[kind]
    purpose = f'{kind}_statement'
    if data.closing == 0:
        status = "لا يوجد رصيد مستحق"
    elif (data.closing > 0) == (kind == "customer"):
        status = "مستحق للمحل"
    else:
        status = "مستحق للعميل" if kind == "customer" else "مستحق للمورد"
    rows = [("head", ("", "", "رصيد أول المدة", 0, 0, data.opening))]
    rows.extend(("line", (r.date, r.doc, r.text, r.debit, r.credit, r.balance)) for r in data.rows)
    rows.append(("grand", ("", "", "الإجمالي والرصيد الختامي",
                           data.debit_total, data.credit_total, data.closing)))
    table = reports.Table(purpose, f"كشف حساب {label} — {name}",
                          f"من {start} إلى {end} · {status}",
                          ("التاريخ", "المستند", "البيان", "مدين", "دائن", "الرصيد"),
                          (reports.DATE, reports.CODE, reports.TEXT, reports.MONEY, reports.MONEY, reports.MONEY),
                          tuple(rows), 2)
    return start, end, data, status, table


def resolve_period(con, start, end):
    """Resolve an open-ended statement period using the existing posted ledger bounds."""
    today = date.today().isoformat()
    if not start:
        start = con.execute(
            "SELECT min(entry_date) FROM journal_entries WHERE status='posted' AND entry_date<=?", (today,)
        ).fetchone()[0] or today
    return start, end or today
