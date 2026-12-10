"""Bank outflows cannot overdraw the available balance, and instalment sales respect the customer credit limit."""
import tempfile
import unittest
from pathlib import Path

from morv.core.sales_rules import Payment
from morv.infra import bank_reconciliation, customer_deposits, customer_receipts, ledger, sales, treasury, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import transaction
from morv.infra.sales import SaleError, SaleLineIn


class BankBalanceProtectionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.con = open_main_db(Path(self.tmp.name) / "morv_tires.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "karim", "كريم", "Karim12345", "cashier")
        self.n = 0

    def key(self):
        self.n += 1
        return f"bank-key-{self.n:04d}"

    def fund(self, account, amount, day="2026-11-01"):
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, day, "sale", self.n + 900, "رصيد وهمي",
                              [(account, amount, 0), ("4110", 0, amount)])
        self.n += 1

    def spend(self, account="1210", amount=100, **kw):
        base = dict(request_key=self.key(), kind="expense", amount=amount, memo="بيان", money_account=account,
                    other_account="5210", confirmed=True)
        base.update(kw)
        return treasury.post_movement(self.con, self.admin, **base)

    def test_bank_outflow_above_balance_is_refused_even_when_confirmed(self):
        self.fund("1210", 100)
        with self.assertRaises(treasury.FundingRequired):
            self.spend(amount=101)
        self.assertEqual(ledger.account_balance(self.con, "1210"), 100)

    def test_both_banks_are_protected(self):
        for account in ("1210", "1220"):
            with self.assertRaises(treasury.FundingRequired):
                self.spend(account=account, amount=1)
            self.assertEqual(ledger.account_balance(self.con, account), 0)

    def test_personal_funding_covers_only_actual_bank_shortfall(self):
        self.fund("1210", 100)
        person = treasury.add_personal_creditor(self.con, self.admin, "مسؤول اختبار")
        key = self.key()
        with self.assertRaises(treasury.FundingRequired) as refused:
            self.spend(amount=300, request_key=key)
        options = treasury.supplemental_sources(self.con, self.admin, refused.exception)
        funding = next(f for _label, f in options if f.creditor_id == person)
        self.assertEqual(funding.amount, 200)
        self.assertEqual(ledger.account_balance(self.con, "1210"), 100)
        self.assertEqual(ledger.account_balance(self.con, "2360"), 0)
        done = self.spend(amount=300, request_key=key, funding=funding)
        self.assertEqual(ledger.account_balance(self.con, "1210"), 0)
        self.assertEqual(ledger.account_balance(self.con, "2360"), -200)
        self.assertEqual(ledger.account_balance(self.con, "5210"), 300)
        self.assertEqual(treasury.personal_claims(self.con, self.admin), [(person, "مسؤول اختبار", 200)])
        again = self.spend(amount=300, request_key=key, funding=funding)
        self.assertTrue(again.replayed)
        self.assertEqual(again.personal_funding_id, done.personal_funding_id)
        self.assertEqual(ledger.account_balance(self.con, "2360"), -200)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_legacy_overdraft_setting_cannot_override_bank_protection(self):
        from morv.infra import settings
        for account in ("1210", "1220"):
            settings.put(self.con, f"treasury.overdraft.{account}", "500")
            with self.assertRaises(treasury.FundingRequired):
                self.spend(account=account, amount=1)
            self.assertEqual(ledger.account_balance(self.con, account), 0)

    def test_ledger_outflows_that_bypass_treasury_respect_the_bank_guard(self):
        self.fund("1210", 100)
        with transaction(self.con):
            with self.assertRaises(ledger.LedgerError):
                ledger.post_entry(self.con, self.admin, "2026-11-02", "sale_return", 1,
                                  "رد وهمي", [("4110", 101, 0), ("1210", 0, 101)])

    def test_backdated_bank_outflow_cannot_use_later_funding(self):
        self.fund("1210", 100, day="2026-11-10")
        with self.assertRaises(treasury.FundingRequired):
            self.spend(amount=1, movement_date="2026-11-05")

    def test_bank_fee_that_would_overdraw_is_refused(self):
        self.fund("1210", 100)
        with self.assertRaises(bank_reconciliation.ReconciliationError):
            bank_reconciliation.reconcile_fee(
                self.con, self.admin, request_key=self.key(), account="1210", statement_date="2026-11-30",
                statement_balance=-50, expected_program=100)
        self.assertEqual(ledger.account_balance(self.con, "1210"), 100)
        bank_reconciliation.reconcile_fee(
            self.con, self.admin, request_key=self.key(), account="1210", statement_date="2026-11-30",
            statement_balance=40, expected_program=100)
        self.assertEqual(ledger.account_balance(self.con, "1210"), 40)

    def test_deposits_into_a_negative_bank_are_never_blocked(self):
        # Seed an already posted historical deficit, not a new permitted bank outflow.
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, "2026-11-01", "test", 777, "رصيد تاريخي وهمي",
                              [("5210", 300, 0), ("1210", 0, 300)])
        self.fund("1210", 50)
        self.assertEqual(ledger.account_balance(self.con, "1210"), -250)
        with self.assertRaises(treasury.FundingRequired):
            self.spend(amount=1)


class InstalmentCreditLimitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.con = open_main_db(Path(self.tmp.name) / "morv_tires.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.service = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('service','SV-1','خدمة','خدمه',1,1,1) RETURNING id").fetchone()[0]
        self.n = 0

    def customer(self, limit):
        self.n += 1
        return self.con.execute(
            "INSERT INTO customers (name, name_norm, mobile, credit_limit) VALUES (?,?,?,?) RETURNING id",
            (f"عميل {self.n}", f"عميل {self.n}", f"0100000{self.n:04d}", limit)).fetchone()[0]

    def sell(self, customer, method, amount, day="2026-11-10"):
        self.n += 1
        return sales.post_sale(self.con, self.admin, request_key=f"sale-key-{self.n:04d}", customer_id=customer,
                               lines=[SaleLineIn(self.service, 1, amount)], payments=[Payment(method, amount)],
                               sale_date=day)

    def test_instalment_above_the_limit_is_refused(self):
        c = self.customer(1_000_000)
        with self.assertRaisesRegex(SaleError, "حد ائتمان"):
            self.sell(c, "installment", 1_000_001)
        self.assertEqual(self.con.execute("SELECT count(*) FROM sales").fetchone()[0], 0)
        self.sell(c, "installment", 1_000_000)

    def test_zero_limit_without_deposit_refuses_instalment(self):
        c = self.customer(0)
        with self.assertRaisesRegex(SaleError, "حد ائتمان صفر"):
            self.sell(c, "installment", 100)

    def test_existing_credit_debt_and_instalments_count_once_each(self):
        c = self.customer(1_000_000)
        self.sell(c, "credit", 300_000)
        self.sell(c, "installment", 400_000)
        self.assertEqual(customer_receipts.customer_balance(self.con, c), 300_000)
        self.assertEqual(customer_receipts.installment_balance(self.con, c), 400_000)
        self.sell(c, "installment", 300_000)
        with self.assertRaisesRegex(SaleError, "حد ائتمان"):
            self.sell(c, "installment", 1)
        with self.assertRaisesRegex(SaleError, "حد ائتمان"):
            self.sell(c, "credit", 1)

    def test_instalment_balance_matches_account_1320_across_the_life_of_a_contract(self):
        from morv.infra import installments
        c = self.customer(5_000_000)
        other = self.customer(5_000_000)
        s = self.sell(c, "installment", 1_200_000)
        self.sell(other, "installment", 700_000)
        self.assertEqual(customer_receipts.installment_balance(self.con, c), 1_200_000)
        installments.post_contract(self.con, self.admin, request_key="ic-key-0001", sale_id=s.id, down=200_000,
                                   rate_bp=1500, months=10, first_due="2026-12-13", national_id="29001011201234",
                                   down_method="cash", contract_date="2026-11-13")
        mine = customer_receipts.installment_balance(self.con, c)
        self.assertEqual(mine, 1_200_000 - 200_000 + 150_000)
        both = mine + customer_receipts.installment_balance(self.con, other)
        self.assertEqual(both, ledger.account_balance(self.con, "1320"))

    def test_collections_free_the_room(self):
        from morv.infra import installments
        c = self.customer(1_000_000)
        s = self.sell(c, "installment", 1_000_000)
        with self.assertRaises(SaleError):
            self.sell(c, "installment", 1)
        posted = installments.post_contract(
            self.con, self.admin, request_key="ic-key-0002", sale_id=s.id, down=0, rate_bp=0, months=10,
            first_due="2026-12-13", national_id="29001011201234", contract_date="2026-11-13")
        installments.collect_payment(self.con, self.admin, request_key="pay-key-0001", contract_id=posted.id,
                                     amount=400_000, method="cash", payment_date="2026-11-20")
        self.assertEqual(customer_receipts.installment_balance(self.con, c), 600_000)
        self.sell(c, "installment", 400_000)
        with self.assertRaises(SaleError):
            self.sell(c, "installment", 1)

    def test_signing_cannot_add_interest_above_the_limit_and_refusal_is_atomic(self):
        from morv.infra import installments
        c = self.customer(1_000_000)
        s = self.sell(c, "installment", 1_000_000)
        tables = ("installment_contracts", "installment_rows", "journal_entries", "journal_lines", "audit_log")
        before = {t: tuple(self.con.execute(f"SELECT * FROM {t} ORDER BY rowid")) for t in tables}
        args = dict(request_key="ic-limit-0001", sale_id=s.id, rate_bp=1500, months=10,
                    first_due="2026-12-13", national_id="29001011201234", contract_date="2026-11-13")
        with self.assertRaisesRegex(installments.ContractError, "حد ائتمان"):
            installments.post_contract(self.con, self.admin, down=0, **args)
        self.assertEqual({t: tuple(self.con.execute(f"SELECT * FROM {t} ORDER BY rowid")) for t in tables}, before)
        installments.post_contract(self.con, self.admin, down=200_000, down_method="cash", **args)
        self.assertEqual(customer_receipts.installment_balance(self.con, c), 920_000)
        self.assertTrue(installments.post_contract(self.con, self.admin, down=200_000,
                                                   down_method="cash", **args).replayed)

    def test_contract_interest_can_use_the_exact_remaining_limit(self):
        from morv.infra import installments
        c = self.customer(1_150_000)
        s = self.sell(c, "installment", 1_000_000)
        installments.post_contract(self.con, self.admin, request_key="ic-limit-0002", sale_id=s.id,
                                   down=0, rate_bp=1500, months=10, first_due="2026-12-13",
                                   national_id="29001011201234", contract_date="2026-11-13")
        self.assertEqual(customer_receipts.installment_balance(self.con, c), 1_150_000)

    def test_deposit_backs_instalments_like_credit(self):
        c = self.customer(0)
        customer_deposits.post_document(self.con, self.admin, request_key="dep-key-0001", customer_id=c,
                                        kind="deposit", amount=500_000, method="cash", doc_date="2026-11-01")
        self.sell(c, "installment", 500_000)
        with self.assertRaisesRegex(SaleError, "حد ائتمان"):
            self.sell(c, "installment", 1)


if __name__ == "__main__":
    unittest.main()
