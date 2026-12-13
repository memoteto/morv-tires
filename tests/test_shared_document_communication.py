"""Check shared document identity, permission, consent, history and channel equivalence."""
import unittest
from dataclasses import replace
from datetime import date, timedelta

from morv.core.sales_rules import Payment
from morv.core.whatsapp import WhatsAppError
from morv.infra import customer_deposits, customers, email_documents, installments, purchasing, sales, treasury
from morv.infra import shared_documents, users, whatsapp, whatsapp_consents, whatsapp_history, whatsapp_shared_documents
from tests.qt_app import require_qt
from tests.test_email_delivery import DeliveryFixture


class SharedDocumentCommunicationTest(DeliveryFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.c = customers.update(self.con, self.admin, replace(self.c, credit_limit=100000))
        sale = sales.post_sale(self.con, self.admin, request_key="shared-doc-contract-sale", customer_id=self.c.id,
                               sale_date=self.today, lines=[sales.SaleLineIn(self.item, 4, 10000)],
                               payments=[Payment("installment", 40000)])
        self.contract = installments.post_contract(
            self.con, self.admin, request_key="shared-doc-contract", sale_id=sale.id,
            down=0, rate_bp=1500, months=4, first_due=(date.today() + timedelta(days=30)).isoformat(),
            national_id="29001011201234", contract_date=self.today)
        sales.post_sale(self.con, self.admin, request_key="shared-doc-credit-sale", customer_id=self.c.id,
                        sale_date=self.today, lines=[sales.SaleLineIn(self.item, 1, 10000)],
                        payments=[Payment("credit", 10000)])
        self.deposits = []
        for kind, amount, method in (("deposit", 5000, "cash"), ("refund", 1000, "cash"), ("apply", 1000, None)):
            self.deposits.append(customer_deposits.post_document(
                self.con, self.admin, request_key=f"shared-doc-{kind}", customer_id=self.c.id,
                kind=kind, amount=amount, method=method, doc_date=self.today))
        supplier = self.suppliers[0]
        purchasing.post_invoice(self.con, self.admin, request_key="shared-doc-purchase",
                                supplier_id=supplier.id, supplier_invoice_no="SD-P",
                                invoice_date=self.today, lines=[purchasing.PurchaseLine(self.battery, 2, 20000)])
        self.payment = treasury.post_movement(self.con, self.admin, request_key="shared-doc-payment",
            kind="supplier_payment", amount=5000, memo="Test payment",
            money_account="1110", supplier_id=supplier.id, movement_date=self.today)
        old = whatsapp.load(self.con)
        whatsapp.save(self.con, self.admin, replace(old, enabled=True, enabled_types=tuple(shared_documents.KINDS)),
                      expected=old)

    def grant(self, kind, party):
        return whatsapp_consents.grant(self.con, self.admin, shared_documents.KINDS[kind][0], party.id,
                                        kind, party.mobile, confirmed=True, expected=None)

    def prepare(self, kind, identity, party, by=None):
        return whatsapp_shared_documents.prepare(self.con, by or self.admin, kind, identity, party.id, party.mobile)

    def test_all_new_types_are_exact_and_do_not_change_financial_data(self):
        cases = [(kind, self.contract.id, self.c) for kind in (
            "installment_contract", "installment_original_schedule", "installment_bundle", "installment_schedule")]
        cases.extend(("customer_deposit", doc.id, self.c) for doc in self.deposits)
        cases.append(("supplier_payment", self.payment.id, self.suppliers[0]))
        granted = set()
        for kind, identity, party in cases:
            with self.subTest(kind=kind, identity=identity):
                email = email_documents.prepare(self.con, self.admin, email_documents.Ref(kind, identity))
                if kind not in granted:
                    with self.assertRaises(WhatsAppError):
                        self.prepare(kind, identity, party)
                    self.grant(kind, party)
                    granted.add(kind)
                before = self.snapshot()
                data = self.prepare(kind, identity, party)
                self.assertEqual((data.party_id, data.number, data.document),
                                 (email.party_id, email.number, email.document))
                self.assertEqual(whatsapp_shared_documents.recipient(
                    self.con, self.admin, kind, identity).party_id, party.id)
                with self.assertRaises(WhatsAppError):
                    whatsapp_shared_documents.prepare(self.con, self.admin, kind, identity,
                                                      party.id + 1, party.mobile)
                attempt = whatsapp_history.begin(self.con, self.admin, data)
                whatsapp_history.finish(self.con, self.admin, attempt, True)
                whatsapp_history.confirm(self.con, self.admin, attempt)
                contacts = whatsapp_history.history(self.con, self.admin, shared_documents.KINDS[kind][0], party.id)
                self.assertEqual((contacts[0].kind, contacts[0].reference, contacts[0].status),
                                 (kind, data.number, "confirmed"))
                self.assertEqual(self.snapshot(), before)

    def test_stale_schedule_revocation_and_independent_permissions(self):
        kind = "installment_schedule"
        grant = self.grant(kind, self.c)
        data = self.prepare(kind, self.contract.id, self.c)
        installments.collect_payment(self.con, self.admin, request_key="shared-doc-collection",
                                     contract_id=self.contract.id, amount=1000, method="cash")
        before = self.snapshot()
        with self.assertRaises(WhatsAppError):
            whatsapp_history.begin(self.con, self.admin, data)
        self.assertEqual(self.snapshot(), before)
        whatsapp_consents.revoke(self.con, self.admin, "customer", self.c.id, kind,
                                 self.c.mobile, expected=grant)
        with self.assertRaises(WhatsAppError):
            self.prepare(kind, self.contract.id, self.c)
        self.assertEqual(email_documents.prepare(self.con, self.admin,
                         email_documents.Ref(kind, self.contract.id)).party_id, self.c.id)
        supplier = self.suppliers[0]
        self.grant("supplier_payment", supplier)
        for permission in ("treasury.manage", "whatsapp.communicate"):
            users.set_permission(self.con, self.admin, self.cashier.id, permission, True)
        users.set_permission(self.con, self.admin, self.cashier.id, "reports.view", False)
        self.assertTrue(whatsapp_shared_documents.supplier_payments_available(
            self.con, self.cashier, supplier.id))
        self.assertEqual(self.prepare("supplier_payment", self.payment.id, supplier, self.cashier).party_id,
                         supplier.id)
        users.set_permission(self.con, self.admin, self.cashier.id, "treasury.manage", False)
        with self.assertRaises(WhatsAppError):
            self.prepare("supplier_payment", self.payment.id, supplier, self.cashier)

    @require_qt()
    def test_real_preview_and_pdf_in_both_themes_without_external_delivery(self):
        from morv.ui import theme
        from morv.ui.email_documents import _render
        from morv.ui.printing import shared_document
        from morv.ui.session import Session
        from morv.ui.whatsapp_documents import SharedDocumentWhatsAppPreview
        from morv.ui.widgets import dispose
        from tests.qt_app import get_app
        from tools.ui_audit import _settle

        app = get_app()
        self.addCleanup(theme.apply, app)
        session = Session(self.con, self.admin)
        cases = [(kind, self.contract.id, self.c) for kind in (
            "installment_contract", "installment_original_schedule", "installment_bundle", "installment_schedule")]
        cases.extend((("customer_deposit", self.deposits[0].id, self.c),
                      ("supplier_payment", self.payment.id, self.suppliers[0])))
        for kind, _, party in cases:
            self.grant(kind, party)
        for dark in (False, True):
            theme.apply(app, dark=dark)
            for kind, identity, party in cases:
                with self.subTest(dark=dark, kind=kind):
                    dlg = SharedDocumentWhatsAppPreview(session, kind, identity, party.id)
                    try:
                        dlg.show()
                        dlg.phone.setCurrentIndex(1)
                        _settle(app)
                        self.assertTrue(dlg.invoice_button.isEnabled())
                        self.assertTrue(dlg.save_button.isEnabled())
                        self.assertTrue(dlg.open_button.isEnabled())
                        data = dlg.prepared
                        self.assertIsNotNone(data)
                        email = email_documents.prepare(self.con, self.admin, email_documents.Ref(kind, identity))
                        self.assertEqual(shared_document(kind, data.document), _render(email))
                        preview = dlg._render_preview(data)
                        try:
                            preview.show()
                            _settle(app)
                            self.assertFalse(preview.page.pixmap().isNull())
                            self.assertTrue(preview.screen().availableGeometry().contains(preview.frameGeometry()))
                        finally:
                            dispose(preview, app)
                        with dlg._attachment(data) as (prepared, path):
                            self.assertEqual(prepared, data)
                            self.assertTrue(path.read_bytes().startswith(b"%PDF-"))
                        self.assertFalse(path.exists())
                    finally:
                        dispose(dlg, app)
