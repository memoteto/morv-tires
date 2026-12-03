"""Test return snapshots against actual posted settlements, grants and audit-only handoff."""
import sqlite3
import unittest
from dataclasses import replace

from morv.core.sales_rules import Payment
from morv.core.whatsapp import WhatsAppError
from morv.infra import inventory, ledger, sale_returns, settings, shop, whatsapp
from morv.infra import whatsapp_consents as consents
from morv.infra import whatsapp_history as history, whatsapp_returns as returns
from morv.infra.db.migrator import applied, migrate
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn
from tests import test_installment_return_eir, test_purchase_return_vat, test_sale_return_vat
from tests.whatsapp_history_checks import assert_contact_additions


def enable(con, by, kind):
    shop.save_identity(con, by, shop.Shop(name="Test Shop", phone="01000000099"))
    old = whatsapp.load(con)
    whatsapp.save(con, by, replace(old, enabled=True, enabled_types=(kind,)), expected=old)


class SaleReturnPreviewTest(test_sale_return_vat._Fixture, unittest.TestCase):
    version = 61

    def setUp(self):
        super().setUp()
        enable(self.con, self.admin, "sale_return")

    def post_return(self, *, anonymous=False):
        settings.put(self.con, "tax.enabled", "1")
        settings.put(self.con, "tax.rate", "1400")
        sale = self.post("wa-return-src", [SaleLineIn(self.tire, 1, 114000)],
                         [Payment("cash", 114000, received=114000)] if anonymous else
                         [Payment("cash", 14000, received=14000), Payment("credit", 100000)],
                         customer_id=None if anonymous else self.customer, prices_tax_inclusive=True)
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        posted = sale_returns.post_return(
            self.con, self.admin, request_key="wa-return-01", sale_id=sale.id,
            lines=[ReturnLineIn(line, 1, "defective")], reason="اختبار المرتجع",
            return_date="2026-11-11", refund_method="cash")
        return sale, posted

    def preview(self, posted, party=None, by=None):
        return returns.prepare_return_preview(self.con, by or self.admin, "sale_return", posted.id,
                                              self.customer if party is None else party, "01000000002")

    def test_mixed_taxed_return_uses_posted_values_and_current_grant(self):
        sale, posted = self.post_return()
        consents.grant(self.con, self.admin, "customer", self.customer, "sale",
                       "01000000002", confirmed=True, expected=None)
        with self.assertRaises(WhatsAppError):
            self.preview(posted)
        grant = consents.grant(self.con, self.admin, "customer", self.customer, "sale_return",
                               "01000000002", confirmed=True, expected=None)
        settings.put(self.con, "tax.enabled", "0")
        settings.put(self.con, "tax.rate", "1000")
        before = tuple(self.con.iterdump())
        data = self.preview(posted)
        doc = data.document
        self.assertEqual((doc.amount, doc.tax, doc.credit_reduced, doc.refunds),
                         (114000, 14000, 100000, (("cash", 14000),)))
        self.assertEqual((doc.items[0].value, doc.items[0].tax), (114000, 14000))
        self.assertIn("تخفيض مديونية العميل", data.message)
        self.assertEqual(returns.sale_return_documents(self.con, self.admin, sale.id), (doc,))
        self.assertEqual(returns.sale_return_documents(self.con, self.admin, sale.id, offset=1), ())
        for party in (True, 9999):
            with self.assertRaises(WhatsAppError):
                self.preview(posted, party=party)
        with self.assertRaises(WhatsAppError):
            self.preview(posted, by=self.cashier)
        self.assertEqual(tuple(self.con.iterdump()), before)
        attempt = history.begin(self.con, self.admin, data)
        history.finish(self.con, self.admin, attempt, True)
        contact = history.history(self.con, self.admin, "customer", self.customer)[0]
        self.assertEqual((contact.kind, contact.reference, contact.status), ("sale_return", posted.number, "opened"))
        history.confirm(self.con, self.admin, attempt)
        assert_contact_additions(self, self.con, before, ("sale_return", "opened", "confirmed"))
        consents.revoke(self.con, self.admin, "customer", self.customer, "sale_return",
                        "01000000002", expected=grant)
        with self.assertRaises(WhatsAppError):
            history.begin(self.con, self.admin, data)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_anonymous_cash_return_has_no_recipient(self):
        _, posted = self.post_return(anonymous=True)
        with self.assertRaises(WhatsAppError):
            returns.return_recipient(self.con, self.admin, "sale_return", posted.id)


class InstallmentReturnPreviewTest(unittest.TestCase):
    def test_actual_refunds_and_cancelled_debt_are_distinct(self):
        f = test_installment_return_eir.FullInstallmentReturnTest()
        f.setUp()
        self.addCleanup(f.tearDown)
        sale, line = f.make_sale()
        contract = f.contract(sale)
        f.collect(contract)
        posted = f.cancel(sale, f.lines(line))
        enable(f.con, f.manager, "sale_return")
        consents.grant(f.con, f.manager, "customer", f.customer, "sale_return",
                       "01000000099", confirmed=True, expected=None)
        before = tuple(f.con.iterdump())
        data = returns.prepare_return_preview(f.con, f.manager, "sale_return", posted.id,
                                              f.customer, "01000000099")
        doc = data.document
        self.assertEqual((doc.amount, doc.markup, doc.installments_cancelled),
                         (1200000, 150000, 1035000))
        self.assertEqual(dict(doc.refunds), {"cash": 115000, "card": 200000})
        self.assertEqual(doc.contract, contract.number)
        self.assertIn("مديونية الأقساط الملغاة", data.message)
        self.assertEqual(tuple(f.con.iterdump()), before)
        self.assertEqual(ledger.unbalanced_entries(f.con), [])


class PurchaseReturnPreviewTest(unittest.TestCase):
    def setUp(self):
        self.f = test_purchase_return_vat.PurchaseReturnVatPartialTest()
        self.f.setUp()
        self.addCleanup(self.f.tearDown)
        self.con, self.admin = self.f.con, self.f.admin
        enable(self.con, self.admin, "purchase_return")
        consents.grant(self.con, self.admin, "supplier", self.f.sup, "purchase_return",
                       "01000000001", confirmed=True, expected=None)

    def preview(self, posted):
        return returns.prepare_return_preview(self.con, self.admin, "purchase_return", posted.id,
                                              self.f.sup, "01000000001")

    def test_supplier_settlement_excludes_internal_book_value_and_reversal_blocks(self):
        line = self.f.buy_line(2, 100000, freight_amount=20000, freight_taxable=True)
        posted = self.f.send(line, tax=14000, settlement_amount=114000,
                             credit_note_ref="CN-1", settlement_reason="الشحن غير مسترد")
        self.assertEqual(self.f.amounts(posted), (110000, 114000, 14000, 14000))
        before = tuple(self.con.iterdump())
        data = self.preview(posted)
        self.assertEqual((data.document.amount, data.document.tax, data.document.credit_note),
                         (114000, 14000, "CN-1"))
        self.assertIsNone(data.document.items[0].value)
        self.assertNotIn("1,100.00", data.message)
        self.assertEqual(tuple(self.con.iterdump()), before)
        attempt = history.begin(self.con, self.admin, data)
        history.finish(self.con, self.admin, attempt, False)
        self.assertEqual(history.history(self.con, self.admin, "supplier", self.f.sup)[0].reference, posted.number)
        assert_contact_additions(self, self.con, before, ("purchase_return", "failed"))
        reversal = self.f.reverse(posted)
        for record in (posted, reversal):
            with self.assertRaises(WhatsAppError):
                self.preview(record)
        with self.assertRaises(WhatsAppError):
            history.begin(self.con, self.admin, data)
        self.f.reconciled()

    def test_zero_settlement_is_not_replaced_with_book_cost(self):
        self.f.enable_tax()
        # Use an untaxed source; the posted zero settlement must remain zero.
        other = self.f.item(treatment="exempt")
        invoice = self.f.buy(other, 1, 100000, rate=0, deductible=False)
        line = self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (invoice.id,)).fetchone()[0]
        posted = self.f.send(line, settlement_amount=0, settlement_reason="لا تسوية")
        data = self.preview(posted)
        self.assertEqual(data.document.amount, 0)
        self.assertIn("0.00", data.message)
        self.f.reconciled()


class ReturnConsentUpgradeTest(test_sale_return_vat._Fixture, unittest.TestCase):
    version = 60

    def test_0061_preserves_existing_grants_and_financial_rows(self):
        con, by = self.con, self.admin
        self.assertEqual((self.migrations[60].version, self.migrations[60].name), (61, "whatsapp_returns"))
        sale = self.post("wa-upgrade-sale", [SaleLineIn(self.service, 1, 10000)],
                         [Payment("credit", 10000)], customer_id=self.customer)
        line = con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        sale_returns.post_return(
            con, by, request_key="wa-upgrade-return", sale_id=sale.id, lines=[ReturnLineIn(line, 1)],
            reason="اختبار", return_date="2026-11-11")
        first = consents.grant(con, by, "customer", self.customer, "customer_receipt",
                               "01000000002", confirmed=True, expected=None)
        consents.revoke(con, by, "customer", self.customer, "customer_receipt", "01000000002", expected=first)
        consents.grant(con, by, "customer", self.customer, "customer_receipt",
                       "01000000002", confirmed=True,
                       expected=consents.status(con, by, "customer", self.customer, "customer_receipt", "01000000002"))
        last = consents.grant(con, by, "supplier", self.supplier, "supplier_rfq",
                              "01000000001", confirmed=True, expected=None)
        con.execute("DELETE FROM whatsapp_consents WHERE id=?", (last.id,))
        def business():
            return tuple(line for line in con.iterdump() if not any(
                key in line for key in ("whatsapp_consents", "schema_migrations", "sqlite_sequence",
                                        "whatsapp_customer_consent", "whatsapp_supplier_consent")))
        before = business()
        grants = con.execute("SELECT * FROM whatsapp_consents ORDER BY id").fetchall()
        self.assertEqual(migrate(con, self.migrations[:61]), [61])
        self.assertEqual(con.execute("SELECT * FROM whatsapp_consents ORDER BY id").fetchall(), grants)
        self.assertEqual(business(), before)
        for kind, party, purpose, phone in (("customer", self.customer, "sale_return", "01000000002"),
                                           ("supplier", self.supplier, "purchase_return", "01000000001")):
            self.assertIsNone(consents.status(con, by, kind, party, purpose, phone))
            new = consents.grant(con, by, kind, party, purpose, phone, confirmed=True, expected=None)
            self.assertGreater(new.id, last.id)
        with self.assertRaises(sqlite3.IntegrityError):
            con.execute("INSERT INTO whatsapp_consents(supplier_id,phone,purpose,granted_by) VALUES(?,?,?,?)",
                        (self.supplier, "+201000000001", "sale_return", by.id))
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(applied(con), {mig.version: mig.checksum for mig in self.migrations[:61]})
        self.assertEqual(migrate(con, self.migrations[:61]), [])
