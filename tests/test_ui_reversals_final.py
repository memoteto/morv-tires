"""Reversal dialogs: old-goods resale history and the instalment receipt reversal from the customer account."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import get_app, own_widget, require_qt, wait_until


@require_qt()
class OldGoodsHistoryUiTest(unittest.TestCase):
    def setUp(self):
        from morv.core.old_goods import TradeIn
        from morv.core.sales_rules import Payment
        from morv.infra import items, old_goods, purchasing, sales, users
        from morv.infra.db.bootstrap import open_main_db
        from morv.infra.sales import SaleLineIn
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.session = Session(self.con, self.admin)
        self.app = get_app()
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        sup = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        acc = items.create(self.con, self.admin, items.Item(
            None, "accessory", "AC-001", "دعاسة أرضية", brand="Generic", price_retail=10000,
            price_wholesale=9000, price_super=8000)).id
        purchasing.post_invoice(self.con, self.admin, request_key="buy-key-0001", supplier_id=sup,
                                supplier_invoice_no="S-1", invoice_date="2026-11-01",
                                lines=[purchasing.PurchaseLine(acc, 20, 6000)])
        sales.post_sale(self.con, self.admin, request_key="sale-key-0001", customer_id=None, sale_date="2026-11-10",
                        lines=[SaleLineIn(acc, 1, 10000)], payments=[Payment("cash", 6000, received=6000)],
                        trade_ins=[TradeIn("tire", "إطار قديم", 4, 4000)])
        held = old_goods.stock(self.con)[0]
        self.done = old_goods.sell(self.con, self.admin, request_key="og-sale-0001", lines=[(held.id, 2, 3000)],
                                   method="cash", sale_date="2026-11-12")
        self.old_goods = old_goods

    def test_history_lists_the_resale_and_reverses_it_from_the_dialog(self):
        from morv.ui.trade_in_dialog import OldGoodsHistoryDialog, ReverseOldGoodsSaleDialog
        history = OldGoodsHistoryDialog(self.session)
        own_widget(self, history)
        self.assertTrue(wait_until(lambda: history.model.rowCount() == 1))
        record = history.model.rows[0]
        self.assertTrue(record.reversible)
        reverse = ReverseOldGoodsSaleDialog(self.session, record.key)
        own_widget(self, reverse)
        reverse.reason.setText("خطأ في الإدخال")
        reverse.save()
        self.assertIsNotNone(reverse.saved)
        self.assertEqual(self.old_goods.totals(self.con)["qty"], 4)
        history._fill()
        self.assertTrue(wait_until(lambda: history.model.rowCount() == 2))
        self.assertEqual([r.cells[-1] for r in history.model.rows], ["مستند عكس", "معكوس"])
        self.assertFalse(any(r.reversible for r in history.model.rows))

    def test_a_blank_reason_is_refused_in_the_dialog_and_nothing_is_written(self):
        from morv.ui.trade_in_dialog import ReverseOldGoodsSaleDialog
        reverse = ReverseOldGoodsSaleDialog(self.session, self.done.id)
        own_widget(self, reverse)
        reverse.save()
        self.assertIsNone(reverse.saved)
        self.assertEqual(self.con.execute("SELECT count(*) FROM old_goods_sale_reversals").fetchone()[0], 0)


@require_qt()
class InstalmentReceiptReversalUiTest(unittest.TestCase):
    PaymentTest = __import__("tests.test_installment_payments", fromlist=["PaymentTest"]).PaymentTest
    setUp, tearDown, pay = PaymentTest.setUp, PaymentTest.tearDown, PaymentTest.pay

    def test_the_account_offers_the_reversal_and_the_dialog_posts_it(self):
        from morv.infra import party_account
        from morv.ui.party_account_dialog import REVERSE_RIGHT
        from morv.ui.receipt_dialogs import ReverseInstallmentReceiptDialog
        from morv.ui.session import Session
        get_app()
        session = Session(self.con, self.admin)
        first = self.pay()
        record = next(r for r in party_account.page(self.con, self.admin, "customer", self.cust).records
                      if r.kind == "installment_receipt")
        self.assertTrue(record.reversible and session.can(REVERSE_RIGHT[record.kind]))
        dialog = ReverseInstallmentReceiptDialog(session, first.id)
        own_widget(self, dialog)
        dialog.save()
        self.assertIsNone(dialog.saved)
        dialog.reason.setText("خطأ في الإدخال")
        dialog.save()
        self.assertIsNotNone(dialog.saved)
        fresh = party_account.record(self.con, self.admin, "customer", self.cust, record.key)
        self.assertTrue(fresh.reversed and not fresh.reversible)

    def test_the_reversal_document_opens_through_the_central_preview_with_its_own_content(self):
        from unittest import mock
        from morv.infra import party_account
        from morv.ui import party_account_documents, printing
        from morv.ui.session import Session
        get_app()
        session = Session(self.con, self.admin)
        first = self.pay()
        installments = __import__("morv.infra.installments", fromlist=["x"])
        done = installments.reverse_payment(self.con, self.admin, request_key="rev-ui-0001", payment_id=first.id,
                                            reason="خطأ في الإدخال")
        record = next(r for r in party_account.page(self.con, self.admin, "customer", self.cust).records
                      if r.kind == "installment_receipt_reversal")
        self.assertEqual(record.key[1], done.id)
        shown = {}

        def capture(parent, sess, load, *, email_ref=None, whatsapp_ref=None, link=None):
            shown["doc"], shown["ref"] = load()[0], (email_ref, whatsapp_ref)

        with mock.patch.object(printing, "open_reviewed_document", capture):
            party_account_documents.open_record(None, session, "customer", self.cust, record)
        doc = shown["doc"]
        self.assertEqual((doc.title, doc.number), ("مستند عكس تحصيل قسط", done.number))
        self.assertIn(("الإيصال الأصلي", first.number), doc.info)
        self.assertEqual(shown["ref"], (None, None))
        with self.assertRaises(ValueError):
            party_account_documents.open_record(None, session, "customer", self.cust + 99, record)

    def test_the_reversed_original_receipt_opens_stamped_linked_to_its_reversal_and_is_not_shareable(self):
        from unittest import mock
        from morv.infra import party_account
        from morv.ui import party_account_documents, printing
        from morv.ui.session import Session
        get_app()
        session = Session(self.con, self.admin)
        first = self.pay()
        installments = __import__("morv.infra.installments", fromlist=["x"])
        done = installments.reverse_payment(self.con, self.admin, request_key="rev-ui-0002", payment_id=first.id,
                                            reason="خطأ في الإدخال")
        records = party_account.page(self.con, self.admin, "customer", self.cust).records
        original = next(r for r in records if r.kind == "installment_receipt")
        self.assertTrue(original.reversed)
        shown = {}

        def capture(parent, sess, load, *, email_ref=None, whatsapp_ref=None, link=None):
            shown["doc"], shown["refs"], shown["link"] = load()[0], (email_ref, whatsapp_ref), link
            shown.setdefault("calls", []).append(shown["doc"].title)

        with mock.patch.object(printing, "open_reviewed_document", capture):
            party_account_documents.open_record(None, session, "customer", self.cust, original)
            doc, link = shown["doc"], shown["link"]
            self.assertIn("معكوس", doc.title)
            self.assertEqual(doc.number, first.number)
            self.assertIn(("الحالة", "معكوس"), doc.info)
            self.assertIn(("مستند العكس", done.number), doc.info)
            self.assertIn("المبلغ المحصّل (معكوس)", [label for label, _ in doc.totals])
            self.assertEqual(shown["refs"], (None, None))              # neither e-mail nor WhatsApp is offered
            self.assertEqual(link[0], "فتح مستند العكس")
            link[1]()                                                  # the link opens the reversal document itself
        self.assertEqual(shown["calls"][-1], "مستند عكس تحصيل قسط")
        self.assertEqual(shown["doc"].number, done.number)

    def test_an_effective_receipt_keeps_its_plain_title_and_sharing(self):
        from unittest import mock
        from morv.infra import party_account
        from morv.ui import party_account_documents, printing
        from morv.ui.session import Session
        get_app()
        session = Session(self.con, self.admin)
        first = self.pay()
        record = next(r for r in party_account.page(self.con, self.admin, "customer", self.cust).records
                      if r.kind == "installment_receipt")
        shown = {}

        def capture(parent, sess, load, *, email_ref=None, whatsapp_ref=None, link=None):
            shown["doc"], shown["wa"], shown["link"] = load()[0], whatsapp_ref, link

        with mock.patch.object(printing, "open_reviewed_document", capture):
            party_account_documents.open_record(None, session, "customer", self.cust, record)
        self.assertEqual((shown["doc"].title, shown["doc"].number), ("إيصال تحصيل قسط", first.number))
        self.assertEqual(shown["wa"], ("installment_receipt", first.id, self.cust))
        self.assertIsNone(shown["link"])


if __name__ == "__main__":
    unittest.main()
