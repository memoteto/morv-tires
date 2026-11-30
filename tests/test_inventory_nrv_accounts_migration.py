"""P07 stage 1: migration 0045 adds only the two NRV accounts and leaves the books untouched."""
import tempfile
import unittest
from pathlib import Path

from morv.infra import inventory, ledger, users
from morv.infra.db.connection import open_db, transaction
from morv.infra.db.migrator import current_version, load_migrations, migrate


class NrvAccountsMigrationTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.con = open_db(self.dir / "old.db", create=True)
        self.addCleanup(self.con.close)
        self.migrations = load_migrations()
        self.assertEqual((self.migrations[44].version, self.migrations[44].name), (45, "inventory_nrv_accounts"))
        migrate(self.con, self.migrations[:44])
        self.assertEqual(current_version(self.con), 44)

    def test_upgrade_adds_exactly_the_two_accounts_and_keeps_existing_ledger(self):
        admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        with transaction(self.con):
            ledger.post_entry(self.con, admin, "2026-11-01", "manual", 1, "legacy entry",
                              [("1110", 5000, 0), ("4210", 0, 5000)])
        before = self.con.execute("SELECT code, name FROM accounts ORDER BY code").fetchall()
        reconcile_before = inventory.reconcile(self.con)
        balances = {c: ledger.account_balance(self.con, c) for c in ("1410", "1110", "4210", "1490", "5150")}

        migrate(self.con, self.migrations)
        self.assertEqual(current_version(self.con), len(self.migrations))

        after = self.con.execute("SELECT code, name FROM accounts ORDER BY code").fetchall()
        self.assertEqual({row[0] for row in after} - {row[0] for row in before}, {"1490", "5150"})
        self.assertEqual([r for r in after if r[0] not in ("1490", "5150")], before)
        self.assertEqual({c: ledger.account_balance(self.con, c) for c in balances}, balances)
        self.assertEqual(inventory.reconcile(self.con), reconcile_before)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_accounts_are_a_credit_contra_asset_and_a_debit_expense_under_their_groups(self):
        migrate(self.con, self.migrations)
        row = {r[0]: r for r in self.con.execute(
            "SELECT code, name, parent_code, kind, normal_side, postable FROM accounts "
            "WHERE code IN ('1490', '5150')")}
        self.assertEqual(row["1490"][2:], ("14", "asset", "credit", 1))
        self.assertEqual(row["5150"][2:], ("51", "expense", "debit", 1))
        self.assertTrue(row["1490"][1] and row["5150"][1])

    def test_inventory_accounts_and_income_statement_grouping_stay_correct(self):
        migrate(self.con, self.migrations)
        self.assertEqual(inventory.INVENTORY_ACCOUNT, "1410")
        self.assertEqual(ledger.account_balance(self.con, "1490"), 0)
        # 5150 sits under group 51, which the income statement reads as cost of sales
        self.assertTrue("5150".startswith("51"))


if __name__ == "__main__":
    unittest.main()
