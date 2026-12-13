"""Personal funding obligations: dated claims, atomic posting, repayment, reversal and upgrade."""
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from morv.infra import balance_sheet, cash_flow, ledger, party_account, party_ledger, reports, supplier_statement, suppliers, treasury, users
from morv.infra.db.connection import open_db, transaction
from morv.infra.db.migrator import load_migrations, migrate, pending
from tests.test_purchasing import Base

DAY = date.today().isoformat()


class PersonalFundingTest(Base):
    def setUp(self):
        super().setUp()
        self.person = treasury.add_personal_creditor(self.con, self.admin, "مسؤول أول")
        self.other = treasury.add_personal_creditor(self.con, self.admin, "مسؤول ثان")
        self.partner = treasury.add_partner(self.con, self.admin, "شريك مستقل")

    def claims(self):
        return {cid: amount for cid, _name, amount in treasury.personal_claims(self.con, self.admin)}

    def snapshot(self):
        return tuple(self.con.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in
                     ("personal_funding_documents", "personal_funding_links", "treasury_movements",
                      "journal_entries", "journal_lines", "audit_log"))

    def cash(self, amount):
        self.n += 1
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, DAY, "sale", self.n + 1000, "تمويل اختبار",
                              [("1110", amount, 0), ("4110", 0, amount)])

    def expense(self, key="person-expense-0001", amount=2000, creditor=None):
        return treasury.post_movement(
            self.con, self.admin, request_key=key, kind="expense", amount=amount, memo="اختبار",
            money_account="1110", other_account="5210",
            funding=treasury.SupplementalFunding(amount, creditor_id=self.person if creditor is None else creditor))

    def repay(self, amount, key="person-repay-0001", creditor=None, account="1110"):
        return treasury.repay_personal(self.con, self.admin, request_key=key,
                                       creditor_id=self.person if creditor is None else creditor,
                                       amount=amount, money_account=account, memo="رد أموال فعلية")

    def direct(self, amount=4000, key="direct-supplier-0001", **extra):
        args = dict(request_key=key, creditor_id=self.person, supplier_id=self.sup,
                    amount=amount, memo="إيصال دفع فعلي")
        args.update(extra)
        return treasury.pay_supplier_personal(self.con, self.admin, **args)

    def test_direct_supplier_payment_reconciles_every_balance_without_cash(self):
        invoice = self.buy(self.tire, 1, 10000)
        initial = treasury.supplier_owed(self.con, self.sup)
        self.assertEqual(initial, invoice.total)
        cash_before = {code: ledger.account_balance(self.con, code) for code in treasury.MONEY_ACCOUNTS}
        flow_before = cash_flow.build(self.con, DAY, DAY)
        before = self.con.execute("SELECT * FROM stock_lots ORDER BY id").fetchall()
        direct = self.direct()
        snapshot = self.snapshot()
        self.assertEqual(self.direct().id, direct.id)
        self.assertEqual(self.snapshot(), snapshot)
        with self.assertRaises(treasury.TreasuryError):
            self.direct(4001)
        self.assertEqual(self.snapshot(), snapshot)
        self.assertEqual(self.claims(), {self.person: 4000, self.other: 0})
        self.assertEqual(ledger.account_balance(self.con, "2360"), -4000)
        self.assertEqual(ledger.account_balance(self.con, "2110"), -(initial - 4000))
        self.assertEqual(treasury.supplier_owed(self.con, self.sup), initial - 4000)
        account = party_account.page(self.con, self.admin, "supplier", self.sup)
        self.assertEqual(account.metrics, (initial - 4000,))
        record = party_account.record(self.con, self.admin, "supplier", self.sup, ("supplier_direct", direct.id))
        self.assertEqual((record.amount, record.variant), (4000, "supplier_direct"))
        view = party_ledger.page(self.con, self.admin, "supplier", self.sup, mode="2110")
        row = next(r for r in view.rows if r.key == ("supplier_direct", direct.id))
        self.assertEqual((row.debit, row.credit, row.balance), (4000, 0, initial-4000))
        self.assertEqual(supplier_statement.statement(self.con, self.sup, "2026-11-01", DAY).closing,
                         initial - 4000)
        self.assertEqual(reports.supplier_balances(self.con, DAY).rows[-1][1][1:],
                         (initial, 4000, initial - 4000))
        self.assertEqual(reports.supplier_aging(self.con, DAY).rows[-1][1][-1], initial - 4000)
        self.assertEqual(cash_flow.build(self.con, DAY, DAY), flow_before)
        self.assertEqual({code: ledger.account_balance(self.con, code) for code in treasury.MONEY_ACCOUNTS},
                         cash_before)
        self.assertEqual(self.con.execute("SELECT * FROM stock_lots ORDER BY id").fetchall(), before)
        self.assertEqual(self.con.execute("SELECT count(*) FROM treasury_movements").fetchone()[0], 0)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertEqual(balance_sheet.build(self.con, DAY).difference, 0)
        rev_args = dict(request_key="direct-reversal-001", document_id=direct.id, memo="تصحيح")
        rev = treasury.reverse_personal(self.con, self.admin, **rev_args)
        self.assertEqual(treasury.reverse_personal(self.con, self.admin, **rev_args).id, rev.id)
        account = party_account.page(self.con, self.admin, "supplier", self.sup)
        self.assertEqual(account.metrics, (initial,))
        records = {row.key: row for row in account.records}
        self.assertTrue(records[("supplier_direct", direct.id)].reversed)
        self.assertEqual(records[("supplier_direct", rev.id)].variant, "reversal")
        view = party_ledger.page(self.con, self.admin, "supplier", self.sup, mode="2110")
        row = next(r for r in view.rows if r.key == ("supplier_direct", rev.id))
        self.assertEqual((row.debit, row.credit, row.balance), (0, 4000, initial))
        self.assertEqual(view.period.closing, initial)
        self.assertEqual(self.claims()[self.person], 0)
        self.assertEqual(treasury.supplier_owed(self.con, self.sup), initial)
        self.assertEqual(supplier_statement.statement(self.con, self.sup, "2026-11-01", DAY).closing, initial)
        self.assertEqual(reports.supplier_balances(self.con, DAY).rows[-1][1][1:], (initial, 0, initial))
        self.assertEqual(reports.supplier_aging(self.con, DAY).rows[-1][1][-1], initial)
        self.assertEqual(cash_flow.build(self.con, DAY, DAY), flow_before)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_direct_supplier_payment_requires_permission_and_explicit_advance_confirmation(self):
        before = self.snapshot()
        with self.assertRaises(treasury.NeedsConfirmation):
            self.direct()
        self.assertEqual(self.snapshot(), before)
        with self.assertRaises(treasury.TreasuryError):
            treasury.pay_supplier_personal(self.con, self.cashier, request_key="unauthorized-001",
                                           creditor_id=self.person, supplier_id=self.sup, amount=4000,
                                           memo="x", confirmed=True)
        self.assertEqual(self.snapshot(), before)
        with mock.patch.object(treasury, "audit", side_effect=RuntimeError("rollback fixture")):
            with self.assertRaises(RuntimeError):
                self.direct(confirmed=True)
        self.assertEqual(self.snapshot(), before)
        direct = self.direct(confirmed=True)
        self.assertEqual(treasury.supplier_owed(self.con, self.sup), -4000)
        self.assertTrue(suppliers.has_documents(self.con, self.sup))
        self.cash(4000)
        self.repay(4000)
        before = self.snapshot()
        with self.assertRaises(treasury.TreasuryError):
            treasury.reverse_personal(self.con, self.admin, request_key="direct-reversal-002",
                                      document_id=direct.id, memo="تصحيح")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_actual_funding_and_expense_are_one_transaction_and_replay_once(self):
        done = self.expense()
        before = self.snapshot()
        again = self.expense()
        self.assertTrue(again.replayed)
        self.assertEqual((done.id, done.personal_funding_id), (again.id, again.personal_funding_id))
        self.assertIsNone(done.funding_id)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.claims(), {self.person: 2000, self.other: 0})
        self.assertEqual(ledger.account_balance(self.con, "2360"), -2000)
        self.assertEqual(ledger.account_balance(self.con, "1110"), 0)
        self.assertEqual(ledger.account_balance(self.con, "5210"), 2000)
        self.assertEqual(treasury.partner_balance(self.con, self.partner.id), 0)
        self.assertEqual(self.con.execute("SELECT movement_id,funding_id FROM personal_funding_links").fetchone(),
                         (done.id, done.personal_funding_id))
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        sheet = balance_sheet.build(self.con, DAY)
        self.assertEqual((sheet.liabilities_total, sheet.result, sheet.difference), (2000, -2000, 0))
        flow = cash_flow.build(self.con, DAY, DAY)
        self.assertEqual({f.key: (f.receipts, f.payments) for f in flow.flows},
                         {"personal_funding": (2000, 0), "expenses": (0, 2000)})
        self.assertEqual((flow.difference, flow.unclassified), (0, ()))
        with self.assertRaises(treasury.TreasuryError):
            self.expense(creditor=self.other)
        self.assertEqual(self.snapshot(), before)

    def test_later_failure_rolls_back_personal_claim_and_cash(self):
        before = self.snapshot()
        original = ledger.post_entry

        def fail_expense(con, by, day, source, source_id, memo, lines):
            if source == "treasury_movement":
                raise ledger.LedgerError("fixture failure")
            return original(con, by, day, source, source_id, memo, lines)

        with mock.patch.object(ledger, "post_entry", side_effect=fail_expense), self.assertRaises(ledger.LedgerError):
            self.expense()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.claims(), {self.person: 0, self.other: 0})
        self.assertEqual(ledger.account_balance(self.con, "2360"), 0)
        self.assertEqual(ledger.account_balance(self.con, "1110"), 0)

    def test_partial_full_and_duplicate_repayment_preserve_individual_rights(self):
        self.expense()
        self.expense("person-expense-0002", 3000, self.other)
        self.cash(5000)
        first = self.repay(700)
        before = self.snapshot()
        self.assertEqual(self.repay(700).id, first.id)
        self.assertEqual(self.snapshot(), before)
        for amount in (1301, 0, True):
            with self.assertRaises(treasury.TreasuryError):
                self.repay(amount, "invalid-repayment")
        with self.assertRaises(treasury.TreasuryError):
            self.repay(701)
        self.assertEqual(self.snapshot(), before)
        self.repay(1300, "person-repay-0002")
        self.assertEqual(self.claims(), {self.person: 0, self.other: 3000})
        self.assertEqual(ledger.account_balance(self.con, "2360"), -3000)
        self.assertEqual(ledger.account_balance(self.con, "1110"), 3000)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertEqual(len(treasury.personal_history(self.con, self.admin, self.person)), 3)

    def test_repayment_refuses_unfunded_cash_or_bank(self):
        self.expense()
        before = self.snapshot()
        for account in ("1110", "1210", "1230"):
            with self.assertRaises(treasury.FundingRequired):
                self.repay(1, account=account)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.claims()[self.person], 2000)

    def test_reverse_linked_funding_only_after_expense_and_keep_originals(self):
        expense = self.expense()
        before = self.snapshot()
        args = dict(request_key="reverse-person-0001", document_id=expense.personal_funding_id, memo="تصحيح")
        with self.assertRaises(treasury.TreasuryError):
            treasury.reverse_personal(self.con, self.admin, **args)
        self.assertEqual(self.snapshot(), before)
        treasury.reverse_movement(self.con, self.admin, request_key="reverse-expense-0001",
                                  movement_id=expense.id, memo="تصحيح")
        rev = treasury.reverse_personal(self.con, self.admin, **args)
        self.assertEqual(treasury.reverse_personal(self.con, self.admin, **args).id, rev.id)
        self.assertEqual((self.claims()[self.person], ledger.account_balance(self.con, "1110")), (0, 0))
        self.assertEqual(ledger.account_balance(self.con, "2360"), 0)
        self.assertEqual(len(treasury.personal_history(self.con, self.admin, self.person)), 2)
        for table in ("personal_creditors", "personal_funding_documents", "personal_funding_links"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.con.execute(f"DELETE FROM {table}")
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_reverse_repayment_restores_claim_and_cash_once(self):
        self.expense()
        self.cash(1000)
        paid = self.repay(1000)
        treasury.reverse_personal(self.con, self.admin, request_key="reverse-repayment-1",
                                  document_id=paid.id, memo="تصحيح")
        self.assertEqual(self.claims()[self.person], 2000)
        self.assertEqual(ledger.account_balance(self.con, "1110"), 1000)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_permission_and_mismatched_ledger_fail_closed(self):
        self.expense()
        before = self.snapshot()
        for fn in (lambda: treasury.personal_claims(self.con, self.cashier),
                   lambda: treasury.add_personal_creditor(self.con, self.cashier, "غير مصرح"),
                   lambda: treasury.repay_personal(self.con, self.cashier, request_key="no-access-0001",
                                                   creditor_id=self.person, amount=1, money_account="1110", memo="x")):
            with self.assertRaises(treasury.TreasuryError):
                fn()
        self.assertEqual(self.snapshot(), before)
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, DAY, "test", 777, "فرق مصطنع",
                              [("1110", 1, 0), ("2360", 0, 1)])
        before = self.snapshot()
        with self.assertRaisesRegex(treasury.TreasuryError, "لا تطابق"):
            self.repay(1)
        self.assertEqual(self.snapshot(), before)


class PersonalFundingMigrationTest(unittest.TestCase):
    def test_upgrade_0067_to_0068_preserves_prior_posted_rows_and_creates_no_claims(self):
        with tempfile.TemporaryDirectory() as folder:
            con = open_db(Path(folder) / "upgrade.db", create=True)
            try:
                migrations = [m for m in load_migrations() if m.version <= 68]
                self.assertEqual(migrations[-1].version, 68)
                migrate(con, migrations[:-1])
                admin = users.create_user(con, None, "admin", "المدير", "Admin12345", "manager")
                with transaction(con):
                    ledger.post_entry(con, admin, DAY, "sale", 1, "رصيد سابق",
                                      [("1110", 5000, 0), ("4110", 0, 5000)])
                tables = ("journal_entries", "journal_lines", "treasury_movements", "purchase_invoices", "stock_lots")
                old = {t: con.execute(f"SELECT * FROM {t}").fetchall() for t in tables}
                calls = []
                applied = migrate(con, migrations, before_apply=lambda: calls.append(True))
                self.assertEqual((applied, calls), ([68], [True]))
                self.assertEqual(old, {t: con.execute(f"SELECT * FROM {t}").fetchall() for t in tables})
                self.assertEqual(con.execute("SELECT kind,normal_side,parent_code FROM accounts WHERE code='2360'").fetchone(),
                                 ("liability", "credit", "23"))
                self.assertEqual(treasury.personal_claims(con, admin), [])
                self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(ledger.account_balance(con, "1110"), 5000)
                self.assertEqual(pending(con, migrations), [])
                self.assertEqual(migrate(con, migrations), [])
            finally:
                con.close()
