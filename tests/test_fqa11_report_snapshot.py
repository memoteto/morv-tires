"""Balance-sheet read consistency across a real supplier payment on a separate connection."""
from contextlib import closing
from datetime import date
from unittest.mock import patch

from morv.infra import balance_sheet, ledger, opening_balances, treasury
from morv.infra.db.connection import open_db, read_snapshot
from tests import test_opening_balances as opening


class ReportSnapshotTest(opening.OpeningBase):
    def setUp(self):
        super().setUp()
        self.day = date.today().isoformat()
        second = self.con.execute(
            "INSERT INTO suppliers(name,name_norm,mobile,payment_days) "
            "VALUES ('Audit supplier B','audit supplier b','01000000098',15) RETURNING id").fetchone()[0]
        opening_balances.post_opening(
            self.con, self.admin, request_key="snapshot-open", opening_date=self.day,
            lines=[opening_balances.OpeningLine("account", 1_000_000, account="1110"),
                   opening_balances.OpeningLine("partner_capital", 800_000, partner_id=self.p1.id),
                   opening_balances.OpeningLine("supplier", 120_000, supplier_id=self.sup),
                   opening_balances.OpeningLine("supplier", 80_000, supplier_id=second)])
        treasury.post_movement(
            self.con, self.admin, request_key="snapshot-advance", kind="supplier_payment", amount=100_000,
            memo="Audit advance", money_account="1110", supplier_id=second, movement_date=self.day,
            confirmed=True)

    def check(self, sheet, assets, liabilities):
        self.assertEqual((sheet.assets_total, sheet.liabilities_total, sheet.equity.total, sheet.difference),
                         (assets, liabilities, 800_000, 0))
        self.assertEqual(sheet.warnings, ())
        self.assertEqual(sum(line.amount for section in sheet.assets for line in section.lines
                             if line.code == "2110"), 20_000)

    def read_during_payment(self):
        original = balance_sheet._rows
        calls = []

        def interleave(con, end):
            rows = original(con, end)
            with closing(open_db(self.dir / "o.db")) as writer:
                treasury.post_movement(
                    writer, self.admin, request_key="snapshot-payment", kind="supplier_payment", amount=30_000,
                    memo="Audit concurrent payment", money_account="1110", supplier_id=self.sup,
                    movement_date=self.day)
                self.assertFalse(writer.in_transaction)
                self.assertEqual(treasury.supplier_owed(writer, self.sup), 90_000)
                self.assertEqual(ledger.account_balance(writer, "1110"), 870_000)
                calls.append(1)
            return rows

        with patch.object(balance_sheet, "_rows", side_effect=interleave):
            sheet = balance_sheet.build(self.con, self.day)
        self.assertEqual(calls, [1])
        return sheet

    def test_report_owns_consistent_read_when_no_transaction_exists(self):
        self.check(balance_sheet.build(self.con, self.day), 920_000, 120_000)
        during = self.read_during_payment()
        self.assertFalse(self.con.in_transaction)
        self.check(balance_sheet.build(self.con, self.day), 890_000, 90_000)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.check(during, 920_000, 120_000)

    def test_report_preserves_caller_owned_snapshot(self):
        with read_snapshot(self.con):
            during = self.read_during_payment()
            self.assertTrue(self.con.in_transaction)
            self.check(during, 920_000, 120_000)
            self.assertEqual(ledger.account_balance(self.con, "1110"), 900_000)
        self.assertFalse(self.con.in_transaction)
        self.check(balance_sheet.build(self.con, self.day), 890_000, 90_000)
