"""Read account-specific ledger movements and documents through one party register."""
from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import date

from morv.infra import (customer_deposits, customer_receipts, ledger, party_account, reports, statement_document,
                        supplier_statement)
from morv.infra.db.connection import read_snapshot

MODES = {"all": "جميع العمليات", "1310": "الآجل", "1320": "التقسيط",
         "2340": "العربون", "2110": "حساب المورد"}
_ACCOUNTS = {"customer": ("1310", "1320", "2340"), "supplier": ("2110",)}
_SOURCES = {
    "1310": ("sale", "sale_return", "customer_receipt", "customer_deposit", "opening_balance"),
    "1320": ("sale", "sale_return", "installment_contract", "installment_receipt", "installment_receipt_reversal"),
    "2340": ("customer_deposit",),
    "2110": ("purchase_invoice", "purchase_return", "supplier_payment", "supplier_direct", "opening_balance"),
}
_CREDIT_NORMAL = ("2340", "2110")
_NAMES = {
    "sale": "فاتورة بيع", "sale_return": "مرتجع بيع", "customer_receipt": "سند قبض",
    "installment_contract": "عقد تقسيط", "installment_receipt": "تحصيل قسط",
    "installment_receipt_reversal": "تحصيل قسط",
    "purchase_invoice": "فاتورة شراء", "purchase_return": "مرتجع شراء",
    "supplier_payment": "سند سداد", "supplier_direct": "سداد مباشر", "opening_balance": "رصيد افتتاحي",
}


@dataclass(frozen=True)
class Movement:
    kind: str
    id: int
    number: str
    day: str
    variant: str
    debit: int
    credit: int
    balance: int
    document: party_account.Record | None = None

    @property
    def key(self):
        return self.kind, self.id

    @property
    def label(self):
        if self.kind == "customer_deposit":
            return "عكس عربون" if self.variant == "reversal" else customer_deposits.LABELS[self.variant]
        return ("عكس " if self.variant == "reversal" else "") + _NAMES[self.kind]


@dataclass(frozen=True)
class Period:
    opening: int
    debit_total: int
    credit_total: int
    closing: int
    start: str
    end: str


@dataclass(frozen=True)
class ViewPage:
    account: party_account.AccountPage
    modes: tuple
    kinds: tuple
    rows: tuple
    types: dict
    period: Period | None
    has_more: bool
    diagnostics: tuple = ()      # (entry id, date, debit, credit) of 1320 entries no document owns


def _authorized(con, by, party, mode):
    kinds, permissions = party_account._access(con, by, party)
    modes = tuple(m for m in _ACCOUNTS[party]
                  if m != "1320" or "installments.manage" in permissions)
    if mode != "all" and mode not in modes:
        raise ValueError("لا تملك صلاحية عرض هذا الحساب")
    return kinds, modes


def _dates(start, end):
    start = ledger.valid_date(start, "تاريخ البداية") if start else ""
    end = ledger.valid_date(end, "تاريخ النهاية") if end else ""
    if start and end and start > end:
        raise ValueError("تاريخ البداية بعد تاريخ النهاية")
    return start, end


def _effects(con, party, identity, kinds, accounts, keys=()):
    if not kinds or not accounts:
        return ()
    # The same document sources used by the register supply ledger entry identities.
    params = {"party": identity, **{f"account{i}": account for i, account in enumerate(accounts)}}
    placeholders = ",".join(f":account{i}" for i in range(len(accounts)))
    sql = ("WITH " + party_account.document_sources(party, kinds)
           + ", owned(kind,id,number,variant,entry_id) AS ("
           "SELECT kind,id,number,variant,entry_id FROM docs WHERE kind<>'opening_balance' "
           "UNION ALL SELECT d.kind,d.id,d.number,d.variant,o.journal_entry_id "
           "FROM docs d JOIN opening_balance_lines o ON o.opening_id=d.id "
           f"AND o.{party}_id=:party WHERE d.kind='opening_balance') "
           "SELECT d.kind,d.id,d.number,e.entry_date,d.variant,l.account_code,"
           "sum(l.debit),sum(l.credit),e.id FROM owned d "
           "JOIN journal_entries e ON e.id=d.entry_id AND e.status='posted' "
           "JOIN journal_lines l ON l.entry_id=e.id "
           "WHERE l.account_code IN (" + placeholders + ") ")
    if keys:
        parts = []
        for i, (kind, key) in enumerate(keys):
            parts.append(f"(:kind{i},:id{i})")
            params.update({f"kind{i}": kind, f"id{i}": key})
        sql += "AND (d.kind,d.id) IN (" + ",".join(parts) + ") "
    sql += ("GROUP BY d.kind,d.id,d.number,e.entry_date,d.variant,l.account_code,e.id "
            "ORDER BY e.entry_date,e.id,d.kind,d.id,l.account_code")
    return tuple(con.execute(sql, params))


def _types(con, party, identity, kinds, modes, records):
    if not records:
        return {}
    found = {r.key: [] for r in records}
    for kind, key, _number, _day, _variant, account, _dr, _cr, _entry in _effects(
            con, party, identity, kinds, _ACCOUNTS[party], tuple(found)):
        found[(kind, key)].append(MODES[account] if account in modes else "غير متاح")
    return {r.key: " + ".join(dict.fromkeys(found[r.key])) or (
        "التقسيط" if r.kind == "installment_contract" and "1320" in modes else "—") for r in records}


def _period_rows(con, party, identity, mode, start, end):
    sign = -1 if mode in _CREDIT_NORMAL else 1
    opening = debit = credit = balance = 0
    rows = []
    for kind, key, number, day, variant, _account, dr, cr, _entry in _effects(
            con, party, identity, _SOURCES[mode], (mode,)):
        if end and day > end:
            break
        balance += sign * (dr - cr)
        if start and day < start:
            opening = balance
            continue
        debit += dr
        credit += cr
        rows.append(Movement(kind, key, number, day, variant, dr, cr, balance))
    first = start or (rows[0].day if rows else end or date.today().isoformat())
    last = end or max(date.today().isoformat(), first, rows[-1].day if rows else "")
    return Period(opening, debit, credit, balance, first, last), tuple(rows)


def _filtered(rows, kind, query, oldest):
    query = query.strip().casefold()
    matches = [row for row in rows
               if (not kind or kind == row.kind or (kind == "debit" and row.debit)
                   or (kind == "credit" and row.credit))
               and (not query or query in row.number.casefold() or query in row.label.casefold())]
    return matches if oldest else list(reversed(matches))


def page(con, by, party, identity, *, mode="all", kind="", query="", start="", end="",
         offset=0, limit=100, oldest=False):
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("حجم الصفحة غير صالح")
    start, end = _dates(start, end)
    with nullcontext() if con.in_transaction else read_snapshot(con):
        allowed, modes = _authorized(con, by, party, mode)
        account = party_account.page(con, by, party, identity, limit=1)
        if mode == "all":
            selected = allowed if not kind else (kind,) if kind in allowed else ()
            records = party_account._records(con, party, identity, selected, query=query, start=start,
                                             end=end, offset=offset, limit=limit+1, oldest=oldest)
            rows = records[:limit]
            return ViewPage(account, ("all", *modes), allowed, rows,
                            _types(con, party, identity, allowed, modes, rows), None, len(records) > limit)
        period, movements = _period_rows(con, party, identity, mode, start, end)
        if mode == "2110":
            balances = supplier_statement.balances_as_of(con, period.end)
            if None in balances or balances.get(identity, 0) != period.closing:
                raise ValueError("كشف حساب المورد لا يطابق الدفتر؛ راجع الحركات")
        if not end:
            index = {"1310": 0, "1320": 1, "2340": 2, "2110": 0}[mode]
            if period.closing != account.metrics[index]:
                raise ValueError("كشف الحساب لا يطابق الرصيد الحالي؛ راجع الحركات")
        matches = _filtered(movements, kind, query, oldest)
        rows = matches[offset:offset+limit]
        keys = tuple(row.key for row in rows)
        records = party_account._records(con, party, identity, allowed, keys=keys,
                                         limit=limit) if keys else ()
        docs = {row.key: row for row in records}
        unowned = tuple(row for row in customer_receipts.unattributed_installment(con)
                        if not end or row[1] <= end) if mode == "1320" else ()
        return ViewPage(account, ("all", *modes), _SOURCES[mode], tuple(
            replace(row, document=docs.get(row.key)) for row in rows), {}, period, len(matches) > offset+limit, unowned)


def report(con, by, party, identity, *, mode, start="", end="", kind="", query="", oldest=False):
    start, end = _dates(start, end)
    with nullcontext() if con.in_transaction else read_snapshot(con):
        allowed, modes = _authorized(con, by, party, mode)
        account = party_account.page(con, by, party, identity, limit=1)
        title = "العميل" if party == "customer" else "المورد"
        if mode == "all":
            selected = allowed if not kind else (kind,) if kind in allowed else ()
            rows, offset = [], 0
            while True:
                records = party_account._records(con, party, identity, selected, query=query, start=start,
                                                 end=end, offset=offset, limit=100, oldest=oldest)
                types = _types(con, party, identity, allowed, modes, records)
                rows.extend(("line", (r.day, r.number, r.label, r.amount, types[r.key], r.state))
                            for r in records)
                if len(records) < 100:
                    break
                offset += 100
            subtitle = f"من {start or 'البداية'} إلى {end or 'آخر حركة'} · قيم مستندات وليست أرصدة"
            if kind:
                subtitle += " · " + party_account.LABELS.get(kind, "")
            if query:
                subtitle += " · بحث: " + query
            return reports.Table("party_operations", f"كشف عمليات {title} — {account.name}", subtitle,
                                 ("التاريخ", "المستند", "العملية", "قيمة المستند", "نوع الحساب", "الحالة"),
                                 (reports.DATE, reports.CODE, reports.TEXT, reports.MONEY, reports.TEXT,
                                  reports.TEXT), tuple(rows), 2)
        summary, movements = _period_rows(con, party, identity, mode, start, end)
        if mode in ("1310", "2110"):
            # Preserve the original external document and its consent scope.
            _, _, original, _, table = statement_document.build(
                con, party, identity, account.name, summary.start, summary.end)
            if (original.opening, original.debit_total, original.credit_total, original.closing) != (
                    summary.opening, summary.debit_total, summary.credit_total, summary.closing):
                raise ValueError("كشف الحساب لا يطابق الدفتر؛ راجع الحركات")
            return table
        rows = [("head", ("", "", "رصيد أول المدة", 0, 0, summary.opening))]
        rows.extend(("line", (r.day, r.number, r.label, r.debit, r.credit, r.balance)) for r in movements)
        rows.append(("grand", ("", "", "الإجمالي والرصيد الختامي",
                               summary.debit_total, summary.credit_total, summary.closing)))
        return reports.Table("party_" + mode, f"كشف حساب {MODES[mode]} — {account.name}",
                             f"من {start or 'البداية'} إلى {end or 'آخر حركة'}",
                             ("التاريخ", "المستند", "البيان", "مدين", "دائن", "الرصيد"),
                             (reports.DATE, reports.CODE, reports.TEXT, reports.MONEY, reports.MONEY,
                              reports.MONEY), tuple(rows), 2)
