"""Measure existing treasury confirmation and funding behavior on isolated databases."""
import tempfile
import unittest
from pathlib import Path

from morv.infra import ledger, treasury, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.treasury import NeedsConfirmation


class FundingBaselineTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.con = open_main_db(Path(tmp.name) / "morv_tires.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "Admin", "Admin12345", "manager")
        self.partner = treasury.add_partner(self.con, self.admin, "Test partner")

    def move(self, key, **kwargs):
        return treasury.post_movement(self.con, self.admin, request_key=key, memo="Fixture", **kwargs)

    def test_confirmed_shortfall_baseline(self):
        self.move("fund-0001", kind="partner_deposit", amount=100, money_account="1110",
                  partner_id=self.partner.id)
        args = dict(kind="expense", amount=101, money_account="1110", other_account="5210")
        with self.assertRaises(NeedsConfirmation):
            self.move("expense-0001", **args)
        self.assertEqual(ledger.account_balance(self.con, "1110"), 100)
        self.move("expense-0001", confirmed=True, **args)
        self.assertEqual(ledger.account_balance(self.con, "1110"), -1)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_partner_funding_covers_shortfall(self):
        self.move("fund-0001", kind="partner_deposit", amount=100, money_account="1110",
                  partner_id=self.partner.id)
        self.move("fund-0002", kind="partner_deposit", amount=1, money_account="1110",
                  partner_id=self.partner.id)
        self.move("expense-0001", kind="expense", amount=101, money_account="1110",
                  other_account="5210")
        self.assertEqual(ledger.account_balance(self.con, "1110"), 0)
        self.assertEqual(treasury.partner_balance(self.con, self.partner.id), 101)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
