"""Reject permission revocation at the transaction boundary of customer and installment writes."""
import os
import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

from morv.core.sales_rules import Payment
from morv.infra import customer_deposits as cd
from morv.infra import customer_receipts as cr
from morv.infra import installments, ledger, sales, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import db_path, open_db, transaction


class AtomicAuthorizationTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict(os.environ, {"MORV_DATA_DIR": directory.name})
        env.start()
        self.addCleanup(env.stop)
        self.con = open_main_db(Path(directory.name) / "authorization.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "مدير", "Admin12345", "manager")
        self.actor = users.create_user(self.con, self.admin, "clerk", "موظف", "Clerk12345", "cashier")
        self.item = self.con.execute(
            "INSERT INTO items (kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES ('service','SV-1','خدمة','خدمه',50000,50000,50000) RETURNING id").fetchone()[0]
        self.customer = self.con.execute(
            "INSERT INTO customers (name,name_norm,mobile,credit_limit) "
            "VALUES ('عميل وهمي','عميل وهمي','01000000011',2000000) RETURNING id").fetchone()[0]

    def _grant(self, perm):
        users.set_permission(self.con, self.admin, self.actor.id, perm, True)

    def _integrity(self):
        self.assertFalse(self.con.in_transaction)
        self.assertEqual(self.con.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertEqual(ledger.incomplete_entries(self.con), [])
        self.assertEqual(ledger.open_entries(self.con), [])

    def _revoke_and_refuse(self, module, perm, error, operation):
        snapshots = []
        with closing(open_db(db_path(self.con))) as other:
            @contextmanager
            def interleave(con):
                self.assertIs(con, self.con)
                self.assertFalse(con.in_transaction)
                self.assertTrue(users.has_permission(con, self.actor, perm))
                users.set_permission(other, self.admin, self.actor.id, perm, False)
                snapshots.append(tuple(con.iterdump()))
                with transaction(con):
                    self.assertFalse(users.has_permission(con, self.actor, perm))
                    yield con

            with patch.object(module, "transaction", interleave):
                with self.assertRaisesRegex(error, "لا تملك صلاحية"):
                    operation()
        self.assertEqual(len(snapshots), 1)
        self.assertFalse(users.has_permission(self.con, self.actor, perm))
        self.assertEqual(tuple(self.con.iterdump()), snapshots[0])
        self._integrity()

    def _exercise(self, module, perm, error, operation):
        self._grant(perm)
        self._revoke_and_refuse(module, perm, error, operation)
        self._grant(perm)
        posted = operation()
        self.assertFalse(posted.replayed)
        snapshot = tuple(self.con.iterdump())
        replay = operation()
        self.assertEqual((replay.id, replay.replayed), (posted.id, True))
        self.assertEqual(tuple(self.con.iterdump()), snapshot)
        self._revoke_and_refuse(module, perm, error, operation)

    def _sale(self, method, amount):
        return sales.post_sale(self.con, self.admin, request_key="auth-sale-0001",
                               customer_id=self.customer, lines=[sales.SaleLineIn(self.item, 1, amount)],
                               payments=[Payment(method, amount)], sale_date="2026-02-01")

    def _receipt(self, by):
        return cr.post_receipt(self.con, by, request_key="auth-receipt-0001", customer_id=self.customer,
                               amount=40000, method="transfer", receipt_date="2026-02-10")

    def _deposit(self, by, kind="deposit", key="auth-deposit-0001", amount=80000):
        return cd.post_document(self.con, by, request_key=key, customer_id=self.customer,
                                kind=kind, amount=amount, method=None if kind == "apply" else "cash",
                                doc_date="2026-02-10")

    def _contract(self, by, sale):
        return installments.post_contract(self.con, by, request_key="auth-contract-0001",
                                          sale_id=sale.id, down=200000, rate_bp=1500, months=10,
                                          first_due="2026-03-13", national_id="29001011201234",
                                          down_method="cash", contract_date="2026-02-13")

    def test_receipt_revocation(self):
        self._sale("credit", 100000)
        self._exercise(cr, cr.PERMISSION, cr.ReceiptError, lambda: self._receipt(self.actor))
        self.assertEqual(cr.customer_balance(self.con, self.customer), 60000)

    def test_receipt_reversal_revocation(self):
        self._sale("credit", 100000)
        doc = self._receipt(self.admin)
        self._exercise(cr, cr.PERMISSION, cr.ReceiptError,
                       lambda: cr.reverse_receipt(self.con, self.actor, request_key="auth-reverse-rcpt",
                                                  receipt_id=doc.id, reason="تصحيح تجريبي"))
        self.assertEqual(cr.customer_balance(self.con, self.customer), 100000)

    def test_deposit_revocation(self):
        self._exercise(cd, cd.PERMISSION, cd.DepositError, lambda: self._deposit(self.actor))
        self.assertEqual(cr.deposit_balance(self.con, self.customer), 80000)

    def test_deposit_refund_revocation(self):
        self._deposit(self.admin)
        self._exercise(cd, cd.PERMISSION, cd.DepositError,
                       lambda: self._deposit(self.actor, "refund", "auth-refund-0001", 20000))
        self.assertEqual(cr.deposit_balance(self.con, self.customer), 60000)

    def test_deposit_application_revocation(self):
        self._sale("credit", 100000)
        self._deposit(self.admin)
        self._exercise(cd, cd.PERMISSION, cd.DepositError,
                       lambda: self._deposit(self.actor, "apply", "auth-apply-0001", 20000))
        self.assertEqual(cr.deposit_balance(self.con, self.customer), 60000)
        self.assertEqual(cr.customer_balance(self.con, self.customer), 80000)

    def test_deposit_reversal_revocation(self):
        doc = self._deposit(self.admin)
        self._exercise(cd, cd.PERMISSION, cd.DepositError,
                       lambda: cd.reverse_document(self.con, self.actor, request_key="auth-reverse-dep",
                                                   document_id=doc.id, reason="تصحيح تجريبي"))
        self.assertEqual(cr.deposit_balance(self.con, self.customer), 0)

    def test_contract_revocation(self):
        sale = self._sale("installment", 1200000)
        self._exercise(installments, "installments.manage", installments.ContractError,
                       lambda: self._contract(self.actor, sale))
        self.assertEqual(ledger.account_balance(self.con, "1320"), 1150000)
        self.assertEqual(ledger.account_balance(self.con, "2410"), -150000)

    def test_installment_collection_revocation(self):
        contract = self._contract(self.admin, self._sale("installment", 1200000))
        self._exercise(installments, "installments.manage", installments.ContractError,
                       lambda: installments.collect_payment(
                           self.con, self.actor, request_key="auth-payment-0001", contract_id=contract.id,
                           amount=115000, method="cash", payment_date="2026-03-14"))
        self.assertEqual(ledger.account_balance(self.con, "1320"), 1035000)


if __name__ == "__main__":
    unittest.main()
