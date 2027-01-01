"""Every money-moving or rights-changing action leaves its audit line; found missing by deliberate errors."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from morv.core.sales_rules import Payment
from morv.infra import (cash_closing, customer_deposits, installments, interest_recognition, ledger, period_lock,
                        purchase_returns, sales, treasury, users)
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import transaction
from morv.infra.sales import SaleLineIn
from tests.test_opening_balances import OpeningBase
from tests.test_purchasing import Base


def audit_rows(con, action):
    return con.execute("SELECT entity, entity_id, user_id, detail FROM audit_log WHERE action=? ORDER BY id",
                       (action,)).fetchall()


class PurchasingAuditTest(Base):
    def test_purchase_and_journal_lines_name_their_documents(self):
        invoice = self.buy(self.tire, 2, 100000)
        self.assertEqual([r[:3] for r in audit_rows(self.con, "purchase.post")],
                         [("purchase_invoice", str(invoice.id), self.admin.id)])
        entry = self.con.execute("SELECT journal_entry_id FROM purchase_invoices WHERE id=?",
                                 (invoice.id,)).fetchone()[0]
        self.assertIn(("journal_entry", str(entry), self.admin.id),
                      [r[:3] for r in audit_rows(self.con, "journal.post")])

    def test_a_supplier_return_reversal_is_audited(self):
        self.buy(self.tire, 2, 100000)
        line = self.con.execute("SELECT id FROM purchase_lines ORDER BY id DESC").fetchone()[0]
        sent = purchase_returns.post_return(
            self.con, self.admin, request_key="gap-ret-0001", supplier_id=self.sup,
            lines=[purchase_returns.ReturnLine(line, 1)], reason="عيب", return_date="2026-11-10")
        undone = purchase_returns.reverse_return(self.con, self.admin, request_key="gap-rev-0001",
                                                 return_id=sent.id, reason="تصحيح")
        self.assertEqual([r[:3] for r in audit_rows(self.con, "purchase.return.reverse")],
                         [("purchase_return", str(undone.id), self.admin.id)])


class OpeningAuditTest(OpeningBase):
    def test_posting_an_opening_balance_is_audited(self):
        from morv.infra import opening_balances
        posted = opening_balances.post_opening(self.con, self.admin, request_key="gap-open-0001",
                                               opening_date="2026-11-01", lines=[
                                                   opening_balances.OpeningLine("account", 500000, account="1110"),
                                                   opening_balances.OpeningLine("partner_capital", 500000,
                                                                                partner_id=self.p1.id)])
        self.assertEqual([r[:3] for r in audit_rows(self.con, "opening.post")],
                         [("opening_balance", str(posted.id), self.admin.id)])


class _Shop(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "a.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.n = 0
        self.fund("1110", 1_000_000)

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def key(self):
        self.n += 1
        return f"gap-key-{self.n:04d}"

    def fund(self, account, amount, day="2026-11-01"):
        self.n += 1
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, day, "sale", 900 + self.n, "رصيد وهمي",
                              [(account, amount, 0), ("4110", 0, amount)])


class TreasuryAuditTest(_Shop):
    def test_a_movement_and_its_reversal_are_audited(self):
        moved = treasury.post_movement(self.con, self.admin, request_key=self.key(), kind="transfer", amount=1000,
                                       memo="بيان", money_account="1110", other_account="1210")
        undone = treasury.reverse_movement(self.con, self.admin, request_key=self.key(), movement_id=moved.id,
                                           memo="خطأ")
        self.assertEqual([r[:3] for r in audit_rows(self.con, "treasury.movement")],
                         [("treasury_movement", str(moved.id), self.admin.id)])
        self.assertEqual([r[:3] for r in audit_rows(self.con, "treasury.reverse")],
                         [("treasury_movement", str(undone.id), self.admin.id)])

    def test_a_cash_closing_is_audited_with_its_difference(self):
        book = cash_closing.book_snapshot(self.con)[1]
        done = cash_closing.close_day(self.con, self.admin, request_key=self.key(), closing_date="2026-11-02",
                                      counted=book - 500, expected_book=book, memo="عجز")
        rows = audit_rows(self.con, "cash.close")
        self.assertEqual([r[:3] for r in rows], [("cash_closing", str(done.id), self.admin.id)])
        self.assertIn("-500", rows[0][3])

    def test_unlocking_a_period_is_audited(self):
        book = cash_closing.book_snapshot(self.con)[1]
        cash_closing.close_day(self.con, self.admin, request_key=self.key(), closing_date="2026-11-02",
                               counted=book, expected_book=book)
        lock = period_lock.lock_period(self.con, self.admin, request_key=self.key(), through_date="2026-11-01")
        undone = period_lock.unlock_period(self.con, self.admin, request_key=self.key(), lock_id=lock.id, memo="تصحيح")
        self.assertEqual([r[:3] for r in audit_rows(self.con, "period.unlock")],
                         [("period_lock", str(undone.id), self.admin.id)])

    def test_every_deposit_document_is_audited(self):
        customer = self.con.execute(
            "INSERT INTO customers (name, name_norm, mobile, credit_limit) "
            "VALUES ('عميل وهمي','عميل وهمي','01000000011',0) RETURNING id").fetchone()[0]
        taken = customer_deposits.post_document(self.con, self.admin, request_key=self.key(), customer_id=customer,
                                                kind="deposit", amount=5000, method="cash", doc_date="2026-11-02")
        paid = customer_deposits.post_document(self.con, self.admin, request_key=self.key(), customer_id=customer,
                                               kind="refund", amount=2000, method="cash", doc_date="2026-11-03")
        self.assertEqual([r[:3] for r in audit_rows(self.con, "deposit.deposit")],
                         [("customer_deposit", str(taken.id), self.admin.id)])
        self.assertEqual([r[:3] for r in audit_rows(self.con, "deposit.refund")],
                         [("customer_deposit", str(paid.id), self.admin.id)])


class InstalmentAuditTest(_Shop):
    def test_contract_collection_and_interest_recognition_are_audited(self):
        service = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('service','SV-1','خدمة','خدمه',1200000,1200000,1200000) RETURNING id").fetchone()[0]
        customer = self.con.execute(
            "INSERT INTO customers (name, name_norm, mobile, credit_limit) "
            "VALUES ('عميل وهمي','عميل وهمي','01000000011',100000000) RETURNING id").fetchone()[0]
        sale = sales.post_sale(self.con, self.admin, request_key=self.key(), customer_id=customer,
                               lines=[SaleLineIn(service, 1, 1200000)], payments=[Payment("installment", 1200000)],
                               sale_date="2025-07-10")
        contract = installments.post_contract(
            self.con, self.admin, request_key=self.key(), sale_id=sale.id, down=200000, rate_bp=1500, months=10,
            first_due="2025-08-13", national_id="29001011201234", down_method="cash", contract_date="2025-07-13")
        paid = installments.collect_payment(self.con, self.admin, request_key=self.key(), contract_id=contract.id,
                                            amount=50000, method="cash", payment_date="2025-08-14")
        recognised = interest_recognition.recognise_month(self.con, self.admin, contract_id=contract.id,
                                                          period="2025-07")
        self.assertEqual([r[:3] for r in audit_rows(self.con, "installment.contract")],
                         [("installment_contract", str(contract.id), self.admin.id)])
        self.assertEqual([r[:3] for r in audit_rows(self.con, "installment.payment")],
                         [("installment_payment", str(paid.id), self.admin.id)])
        self.assertEqual([r[:3] for r in audit_rows(self.con, "installment.interest_recognise")],
                         [("interest_recognition", str(recognised.id), self.admin.id)])


class UserAuditTest(_Shop):
    def test_a_rights_change_and_a_password_reset_are_audited(self):
        clerk = users.create_user(self.con, self.admin, "clerk", "موظف", "Clerk12345", "cashier")
        users.set_permission(self.con, self.admin, clerk.id, "sales.discount", False)
        users.set_password(self.con, self.admin, clerk.id, "Another12345")
        rows = audit_rows(self.con, "user.permission")
        self.assertEqual([r[:3] for r in rows], [("user", str(clerk.id), self.admin.id)])
        self.assertIn("sales.discount=0", rows[0][3])
        self.assertEqual([r[:3] for r in audit_rows(self.con, "user.password")],
                         [("user", str(clerk.id), self.admin.id)])
        users.set_password(self.con, clerk, clerk.id, "Mine1234567")
        self.assertEqual(len(audit_rows(self.con, "user.password")), 2)


if __name__ == "__main__":
    unittest.main()
