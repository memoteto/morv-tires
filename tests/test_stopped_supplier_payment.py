"""A stopped supplier with a balance can still be paid; buying from them stays refused."""
from datetime import date

from morv.infra import ledger, suppliers, treasury
from morv.infra.db.connection import transaction
from morv.infra.purchasing import PurchaseError
from tests.test_purchasing import Base

DAY = date.today().isoformat()


class StoppedSupplierPaymentTest(Base):
    def setUp(self):
        super().setUp()
        self.person = treasury.add_personal_creditor(self.con, self.admin, "مسؤول أول")
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, DAY, "sale", 9001, "تمويل اختبار",
                              [("1110", 10_000_000, 0), ("4110", 0, 10_000_000)])

    def stop(self):
        suppliers.set_active(self.con, self.admin, self.sup, False)

    def pay(self, amount, key):
        return treasury.post_movement(self.con, self.admin, request_key=key, kind="supplier_payment", amount=amount,
                                      memo="سداد", money_account="1110", supplier_id=self.sup)

    def direct(self, amount, key):
        return treasury.pay_supplier_personal(self.con, self.admin, request_key=key, creditor_id=self.person,
                                              supplier_id=self.sup, amount=amount, memo="إيصال دفع فعلي")

    def test_payment_to_a_stopped_supplier_with_a_balance_is_posted(self):
        invoice = self.buy(self.tire, 1, 10000)
        self.stop()
        self.pay(4000, "stopped-pay-0001")
        self.assertEqual(treasury.supplier_owed(self.con, self.sup), invoice.total - 4000)
        self.direct(2000, "stopped-direct-0001")
        self.assertEqual(treasury.supplier_owed(self.con, self.sup), invoice.total - 6000)

    def test_buying_from_a_stopped_supplier_stays_refused(self):
        self.buy(self.tire, 1, 10000)
        self.stop()
        with self.assertRaisesRegex(PurchaseError, "المورد موقوف"):
            self.buy(self.tire, 1, 10000)

    def test_stopped_supplier_without_a_balance_cannot_be_paid(self):
        self.stop()
        with self.assertRaisesRegex(treasury.TreasuryError, "موقوف"):
            self.pay(100, "stopped-pay-0002")
        with self.assertRaisesRegex(treasury.TreasuryError, "موقوف"):
            self.direct(100, "stopped-direct-0002")
