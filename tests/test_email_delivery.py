"""Email document delivery: real posted data, isolated SMTP doubles, durable outcomes."""
import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from morv.core.email_policy import EmailError
from morv.core.rfq import RequestLine
from morv.core.sales_rules import Payment
from morv.infra import customers, email_config, email_delivery, email_documents, purchasing, rfq
from morv.infra import sale_quotes, sales, shop, suppliers, users
from morv.infra.db.bootstrap import open_main_db
from tests.test_email_foundation import config


class DeliveryFixture:
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"MORV_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.con = open_main_db(Path(tmp.name) / "delivery.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "Admin", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        self.c = customers.create(self.con, self.admin, customers.Customer(
            None, "Customer", "01000000011", email="buyer@example.com", email_ok=True))
        self.suppliers = [suppliers.create(self.con, self.admin, suppliers.Supplier(
            None, f"Supplier {i}", f"0100000002{i}", email=f"supplier{i}@example.com", email_ok=True))
            for i in range(3)]
        shop.save_identity(self.con, self.admin, shop.Shop(name="Test Shop", phone="01000000099"))
        email_config.save(self.con, self.admin, config(), expected=email_config.load(self.con))
        self.item = self.con.execute("INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super)"
                                     " VALUES('service','EM-SV','Service','service',10000,10000,10000) RETURNING id").fetchone()[0]
        self.battery = self.con.execute("INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super)"
                                        " VALUES('battery','EM-BT','Battery','battery',30000,30000,30000) RETURNING id").fetchone()[0]
        self.today = date.today().isoformat()
        self.sale = sales.post_sale(self.con, self.admin, request_key="email-test-sale", customer_id=self.c.id,
                                    sale_date=self.today, lines=[sales.SaleLineIn(self.item, 1, 10000)],
                                    payments=[Payment("cash", 10000, received=10000)])
        self.ref = email_documents.Ref("sale", self.sale.id)

    def snapshot(self):
        tables = [r[0] for r in self.con.execute("SELECT name FROM sqlite_master WHERE type='table' "
                  "AND name NOT LIKE 'sqlite_%' AND name!='audit_log' ORDER BY name")]
        return {t: sorted(self.con.execute(f'SELECT * FROM "{t}"').fetchall(), key=repr) for t in tables}


class EmailDeliveryTest(DeliveryFixture, unittest.TestCase):
    pdf = b"%PDF-1.7\n%%EOF\n"

    def prepare(self):
        return email_documents.prepare(self.con, self.admin, self.ref)

    def send(self, data, prior=None, confirmed=False):
        return email_delivery.send(self.con, self.admin, data, "Test subject", "Test body", self.pdf,
                                   "fake-app-password", prior=prior, confirmed=confirmed)

    def test_exact_recipient_and_attachment_only_audit_changes(self):
        data = self.prepare()
        before = self.snapshot()
        with patch("smtplib.SMTP") as smtp:
            smtp.return_value.send_message.return_value = {}
            result = self.send(data)
            msg = smtp.return_value.send_message.call_args.args[0]
            self.assertEqual(smtp.return_value.send_message.call_args.kwargs["to_addrs"], ["buyer@example.com"])
            self.assertEqual(next(msg.iter_attachments()).get_payload(decode=True), self.pdf)
            self.assertEqual(result.status, "accepted")
            smtp.return_value.send_message.assert_called_once()
        self.assertEqual(before, self.snapshot())
        self.assertEqual(email_delivery.previous(self.con, data).status, "accepted")
        detail = str(self.con.execute("SELECT detail FROM audit_log WHERE action LIKE 'email.send.%'").fetchall())
        for secret in ("fake-app-password", "Test subject", "Test body", "buyer@example.com"):
            self.assertNotIn(secret, detail)

    def test_revocation_during_login_refuses_data(self):
        data = self.prepare()
        def revoke(*args):
            self.con.execute("UPDATE customers SET email_ok=0 WHERE id=?", (self.c.id,))
        with patch("smtplib.SMTP") as smtp:
            smtp.return_value.login.side_effect = revoke
            result = self.send(data)
            self.assertEqual(result.status, "not_sent")
            smtp.return_value.send_message.assert_not_called()

    def test_unknown_and_pending_never_automatically_retry(self):
        data = self.prepare()
        with patch("smtplib.SMTP") as smtp:
            smtp.return_value.send_message.side_effect = TimeoutError("lost response")
            self.assertEqual(self.send(data).status, "unknown")
            previous = email_delivery.previous(self.con, data)
            with self.assertRaises(EmailError):
                self.send(data, previous)
            smtp.return_value.send_message.assert_called_once()
        email_delivery.begin(self.con, self.admin, data, self.pdf, "<test@example.com>",
                             prior=previous, confirmed=True)
        with self.assertRaises(EmailError):
            self.send(data, email_delivery.previous(self.con, data), True)
        with patch.object(email_delivery, "_PROCESS", "new-process"):
            self.assertEqual(email_delivery.previous(self.con, data).status, "unknown")

    def test_a_result_that_could_not_be_stored_can_be_resent_only_after_confirmation(self):
        import sqlite3
        data = self.prepare()
        with patch("smtplib.SMTP") as smtp:
            smtp.return_value.send_message.return_value = {}
            with patch.object(email_delivery, "finish", side_effect=sqlite3.OperationalError("database is locked")):
                with self.assertRaises(EmailError):
                    self.send(data)
            previous = email_delivery.previous(self.con, data)
            self.assertEqual(previous.status, "unknown")
            with self.assertRaises(EmailError):
                self.send(data, previous)
            self.assertEqual(self.send(data, previous, True).status, "accepted")

    def test_installment_attachments_are_bound_to_the_contract_buyer(self):
        from dataclasses import replace
        from morv.infra import installments, installment_view

        self.c = customers.update(
            self.con, self.admin,
            replace(self.c, credit_limit=46000)
        )

        sale = sales.post_sale(self.con, self.admin, request_key="email-installment-sale",
                               customer_id=self.c.id, sale_date=self.today,
                               lines=[sales.SaleLineIn(self.item, 4, 10000)],
                               payments=[Payment("installment", 40000)])
        contract = installments.post_contract(
            self.con, self.admin, request_key="email-installment-contract", sale_id=sale.id,
            down=0, rate_bp=1500, months=4, first_due=(date.today() + timedelta(days=30)).isoformat(),
            national_id="29001011201234", contract_date=self.today)
        before = self.snapshot()
        kinds = ("installment_contract", "installment_original_schedule", "installment_bundle")
        choices = email_documents.choices(self.con, self.admin, "installment_schedule", contract.id)
        self.assertTrue(set(kinds).issubset({ref.kind for ref, _ in choices}))
        reminders = email_documents.choices(self.con, self.admin, "installment_schedule", contract.id,
                                           kinds=("installment_reminder",))
        self.assertEqual(reminders, tuple((ref, label) for ref, label in choices
                                          if ref.kind == "installment_reminder"))
        self.assertEqual({ref.row_no for ref, _ in reminders}, {1, 2, 3, 4})
        for kind in kinds:
            ref = email_documents.Ref(kind, contract.id)
            data = email_documents.prepare(self.con, self.admin, ref)
            self.assertEqual(data.recipient, self.c.email)
            self.assertEqual(data.party_id, self.c.id)
            self.assertEqual(data.document, installment_view.get_contract(self.con, contract.id))
            self.assertEqual(data.number, contract.number)
        self.assertEqual(self.snapshot(), before)
        self.con.execute("UPDATE customers SET email_ok=0 WHERE id=?", (self.c.id,))
        for kind in kinds:
            with self.assertRaises(EmailError):
                email_documents.prepare(self.con, self.admin, email_documents.Ref(kind, contract.id))

    def test_stale_address_and_document_permission(self):
        data = self.prepare()
        self.con.execute("UPDATE customers SET email='new@example.com',email_ok=0 WHERE id=?", (self.c.id,))
        with patch("smtplib.SMTP") as smtp, self.assertRaises(EmailError):
            self.send(data)
        smtp.assert_not_called()
        users.set_permission(self.con, self.admin, self.cashier.id, "email.communicate", True)
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.post", False)
        with self.assertRaises(EmailError):
            email_documents.prepare(self.con, self.cashier, self.ref)

    def test_purchase_and_rfq_are_bound_to_selected_supplier(self):
        inv = purchasing.post_invoice(self.con, self.admin, request_key="email-test-purchase",
                                      supplier_id=self.suppliers[0].id, supplier_invoice_no="EM-1",
                                      invoice_date=self.today, lines=[purchasing.PurchaseLine(self.battery, 2, 20000)])
        p = email_documents.prepare(self.con, self.admin, email_documents.Ref("purchase_invoice", inv.id))
        self.assertEqual(p.recipient, self.suppliers[0].email)
        self.assertEqual(p.document.rows[-1][1][-1], 40000)
        expires = (date.today() + timedelta(days=10)).isoformat()
        saved = rfq.save_request(self.con, self.admin, request_key="email-test-rfq", issued=self.today,
                                 expires=expires, lines=(RequestLine("battery", self.battery, 3),),
                                 supplier_ids=tuple(s.id for s in self.suppliers[:2]))
        refs = email_documents.choices(self.con, self.admin, "supplier_rfq", saved.request_id)
        self.assertEqual({r.supplier for r, _ in refs}, {s.id for s in self.suppliers[:2]})
        with self.assertRaises(EmailError):
            email_documents.prepare(self.con, self.admin, email_documents.Ref(
                "supplier_rfq", saved.request_id, saved.revision_id, self.suppliers[2].id))
        for ref, _ in refs:
            p = email_documents.prepare(self.con, self.admin, ref)
            self.assertEqual(p.party_id, ref.supplier)
            self.assertNotIn("supplier2@example.com", repr(p.document))

    def test_quote_revision_and_no_implicit_status_change(self):
        lines = (sale_quotes.QuoteLine(self.item, 1, 10000),)
        q = sale_quotes.save_quote(self.con, self.admin, request_key="email-test-quote",
                                   issued=self.today, expires=(date.today() + timedelta(days=10)).isoformat(),
                                   lines=lines, customer_id=self.c.id,
                                   expected_totals=sale_quotes.preview(self.con, self.admin, lines))
        ref = email_documents.Ref("sale_quote", q.quote_id, q.revision_id)
        data = email_documents.prepare(self.con, self.admin, ref)
        with patch("smtplib.SMTP") as smtp:
            smtp.return_value.send_message.return_value = {}
            self.assertEqual(self.send(data).status, "accepted")
        self.assertEqual(sale_quotes.get_quote(self.con, self.admin, q.quote_id)["state"], "draft")
        with self.assertRaises(EmailError):
            email_documents.prepare(self.con, self.admin, email_documents.Ref("sale_quote", q.quote_id, 999999))
