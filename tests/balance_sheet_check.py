"""Shared balance sheet assertions: equation, per-line ledger tie and result against the income statement."""
from morv.infra import balance_sheet, income_statement, reports

END = "2026-11-30"


class SheetChecks:
    def sheet(self, day=END):
        return balance_sheet.build(self.con, day)

    def lines(self, s):
        every = [line for sec in (*s.assets, *s.liabilities) for line in sec.lines] + list(s.equity.lines)
        return {line.code: line for line in every if line.code}

    def natural(self, code, day):
        debit, credit = self.con.execute(
            "SELECT coalesce(sum(l.debit),0), coalesce(sum(l.credit),0) FROM journal_lines l JOIN journal_entries e "
            "ON e.id = l.entry_id WHERE e.status='posted' AND l.account_code=? AND e.entry_date<=?",
            (code, day)).fetchone()
        kind = self.con.execute("SELECT kind FROM accounts WHERE code=?", (code,)).fetchone()[0]
        return debit - credit if kind == "asset" else credit - debit

    def assert_sound(self, day=END):
        """Equation, per-line tie to the ledger and the result against the income statement."""
        s = self.sheet(day)
        self.assertEqual(s.difference, 0)
        self.assertEqual(s.assets_total, s.liabilities_total + s.equity.total)
        shown = self.lines(s)
        for code, line in shown.items():
            self.assertEqual(line.amount, self.natural(code, day), code)
        used = {r[0] for r in self.con.execute(
            "SELECT DISTINCT l.account_code FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id "
            "JOIN accounts a ON a.code = l.account_code WHERE e.status='posted' AND e.entry_date<=? "
            "AND a.kind IN ('asset','liability','equity')", (day,))}
        for code in used - set(shown):
            self.assertEqual(self.natural(code, day), 0, code)
        self.assertEqual(s.result, income_statement.build(self.con, "0001-01-01", day).net_result)
        table = reports.balance_sheet(self.con, day)
        self.assertIn("الأصول = الالتزامات + حقوق الملكية", table.subtitle)
        return s
