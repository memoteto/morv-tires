"""Bank reconciliation history exactly as saved, one row per record or cancel, never re-derived."""
import sqlite3

ACCOUNTS = ("1210", "1220", "1230")
ALL = "all"
KIND_TEXT = {"reconciliation": "مطابقة", "cancel": "إلغاء"}


def choices(con: sqlite3.Connection) -> list[tuple[str, str]]:
    names = dict(con.execute("SELECT code, name FROM accounts WHERE code IN (?,?,?)", ACCOUNTS))
    return [(ALL, "الحسابات البنكية الثلاثة")] + [(c, f"{c} {names.get(c, '')}".strip()) for c in ACCOUNTS]


def rows(con: sqlite3.Connection, account: str, start: str, end: str) -> list[tuple]:
    """Balances come from the saved columns; the cancelled original number is joined, not recomputed."""
    wanted = ACCOUNTS if account in ("", ALL) else (account,)
    marks = ",".join("?" * len(wanted))
    return [(number, name, KIND_TEXT[kind] + (" (ملغاة)" if kind == "reconciliation" and cancelled else ""),
             day, (at or "")[:10], statement, program, difference, original or "",
             " · ".join(part for part in (reference, memo) if part))
            for number, name, kind, day, at, statement, program, difference, reference, original, memo, cancelled
            in con.execute(
                "SELECT r.number, a.name, r.kind, r.statement_date, r.at, r.statement_balance, "
                "r.program_balance, r.difference, r.reference, o.number, r.memo, "
                "EXISTS (SELECT 1 FROM bank_reconciliations x WHERE x.cancels_id = r.id) "
                "FROM bank_reconciliations r JOIN accounts a ON a.code = r.account_code "
                "LEFT JOIN bank_reconciliations o ON o.id = r.cancels_id "
                f"WHERE r.account_code IN ({marks}) AND r.statement_date BETWEEN ? AND ? "
                "ORDER BY r.account_code, r.statement_date DESC, r.id DESC", (*wanted, start, end))]
