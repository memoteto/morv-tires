"""Read-only internal vouchers from posted sources; never use these as party documents."""
from dataclasses import dataclass

from morv.infra import opening_balances, reports, treasury, users

KINDS = {
    "internal_report": ("internal", "reports.view", "تقرير داخلي"),
    "treasury_internal": ("internal", "treasury.view", "مستند حركة خزينة"),
    "opening_internal": ("internal", "opening.post", "مستند الأرصدة الافتتاحية"),
}


@dataclass(frozen=True)
class ReportScope:
    key: str
    start: str
    end: str
    account: str = ""
    compare: bool = False


def report_table(con, by, scope):
    if (type(scope) is not ReportScope or scope.key not in reports.KEYS
            or any(type(v) is not str for v in (scope.key, scope.start, scope.end, scope.account))
            or type(scope.compare) is not bool):
        raise ValueError("نطاق التقرير غير صالح")
    reports._range(scope.start, scope.end)
    return reports.build_for(con, by, scope.key, scope.start, scope.end, scope.account,
                             scope.compare, full=scope.key == "journal")


def resolve(con, by, kind, identity, scope=None):
    from morv.infra import internal_recipients

    if kind not in KINDS or type(identity) is not int or identity <= 0:
        raise ValueError("مرجع المستند الداخلي غير صالح")
    internal_recipients.require_manager(con, by)
    users.require(con, by, KINDS[kind][1], ValueError)
    if kind == "internal_report":
        if identity != 1:
            raise ValueError("مرجع التقرير غير صالح")
        table = report_table(con, by, scope)
        number = f"{scope.key}_{scope.start}_{scope.end}_{scope.account}_{int(scope.compare)}"
        return number, table
    if scope is not None:
        raise ValueError("نطاق التقرير لا يخص هذا المستند")
    table = (treasury_voucher(con, by, identity) if kind == "treasury_internal"
             else opening_voucher(con, by, identity))
    number = (treasury.movement_info(con, identity)[0] if kind == "treasury_internal"
              else opening_balances.current(con)[1])
    return number, table


def _table(key, title, subtitle, lines):
    if not lines:
        raise ValueError("لا توجد سطور مرحّلة للمستند")
    debit = sum(row[-2] for row in lines)
    credit = sum(row[-1] for row in lines)
    if debit != credit:
        raise ValueError("سطور المستند غير متوازنة")
    return reports.Table(key, title, subtitle,
                         ("البيان", "الحساب", "مدين (ج.م)", "دائن (ج.م)"),
                         (reports.TEXT, reports.TEXT, reports.MONEY, reports.MONEY),
                         tuple(("line", row) for row in lines) + (("grand", ("الإجمالي", "", debit, credit)),))


def treasury_voucher(con, by, movement_id):
    """Resolve the movement, not a cash-side line (a transfer has two such lines)."""
    users.require(con, by, "treasury.view", ValueError)
    if type(movement_id) is not int or movement_id <= 0:
        raise ValueError("هوية الحركة غير صالحة")
    info = treasury.movement_info(con, movement_id)
    head = con.execute(
        "SELECT e.entry_date,coalesce(e.memo,''),e.id FROM treasury_movements m "
        "JOIN journal_entries e ON e.id=m.journal_entry_id WHERE m.id=? AND e.status='posted' "
        "AND e.source_type='treasury_movement' AND e.source_id=m.id", (movement_id,)).fetchone()
    if info is None or head is None:
        raise ValueError("الحركة المرحّلة غير موجودة")
    number, kind, reference, party, reversed_by, reverses = info
    day, memo, entry_id = head
    parts = [day, "مستند داخلي", memo]
    parts.extend(value for value in (party, reference) if value)
    if reversed_by:
        parts.append("معكوسة بالحركة " + reversed_by)
    if reverses:
        parts.append("تعكس الحركة " + reverses)
    lines = tuple((memo, f"{code} {name}", debit, credit) for code, name, debit, credit in con.execute(
        "SELECT l.account_code,a.name,l.debit,l.credit FROM journal_lines l "
        "JOIN accounts a ON a.code=l.account_code WHERE l.entry_id=? ORDER BY l.line_no", (entry_id,)))
    return _table("treasury_internal", f"{treasury.LABELS[kind]} {number}", " · ".join(parts), lines)


def opening_voucher(con, by, opening_id):
    """Full internal opening; do not expose inventory values through a lower privilege."""
    users.require(con, by, "opening.post", ValueError)
    users.require(con, by, "items.cost_view", ValueError)
    if type(opening_id) is not int or opening_id <= 0:
        raise ValueError("هوية الأرصدة الافتتاحية غير صالحة")
    live = opening_balances.current(con)
    if live is None or live[0] != opening_id:
        raise ValueError("لم يعد مستند الأرصدة الافتتاحية ساريًا")
    _, number, day, count = live
    # Each opening line has one posted entry against clearing account 3500.
    rows = con.execute(
        "SELECT o.id,e.memo,l.account_code,a.name,l.debit,l.credit "
        "FROM opening_balance_lines o JOIN journal_entries e ON e.id=o.journal_entry_id "
        "JOIN journal_lines l ON l.entry_id=e.id JOIN accounts a ON a.code=l.account_code "
        "WHERE o.opening_id=? AND e.status='posted' AND e.source_type='opening_balance' "
        "AND e.source_id=o.id ORDER BY o.line_no,l.line_no", (opening_id,)).fetchall()
    if len({row[0] for row in rows}) != count or sum(row[4]-row[5] for row in rows
                                                       if row[2] == opening_balances.CLEARING):
        raise ValueError("الأرصدة الافتتاحية لا تطابق القيود المرحّلة")
    lines = tuple((memo or "", f"{code} {name}", debit, credit)
                  for _, memo, code, name, debit, credit in rows if code != opening_balances.CLEARING)
    return _table("opening_internal", f"الأرصدة الافتتاحية {number}",
                  f"{day} · مستند داخلي · {count} سطر", lines)
