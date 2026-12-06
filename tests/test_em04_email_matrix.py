"""Verify real loopback TLS, rendered document coverage, asynchronous sending and large histories."""
import base64
import ipaddress
import os
import socketserver
import ssl
import tempfile
import threading
import unittest
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from pathlib import Path
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from morv.core.rfq import QuoteLine, QuoteTerms, RequestLine
from morv.core.sales_rules import Payment
from morv.infra import customer_receipts, email_delivery, email_documents, email_transport
from morv.infra import installment_view, installments, inventory, ledger, purchase_returns, purchasing
from morv.infra import rfq, rfq_awards, sale_quotes, sale_returns, sales, treasury
from tests import test_em04_email_diag as diag
from tests.qt_app import get_app, own_widget, require_qt, wait_until
from tests.test_communication_history import HistoryFixture
from tests.test_email_delivery import DeliveryFixture
from tests.test_email_foundation import config


class _SmtpHandler(socketserver.BaseRequestHandler):
    def handle(self):
        server = self.server
        conn = self.request
        conn.settimeout(8)
        secured = False
        stream = None

        def reply(line):
            conn.sendall(line + b"\r\n")

        try:
            if server.mode == "ssl":
                conn = server.context.wrap_socket(conn, server_side=True)
                secured = True
            stream = conn.makefile("rb")
            reply(b"220 loopback ESMTP")
            while line := stream.readline(65536):
                command = line.rstrip(b"\r\n")
                verb = command.split(b" ", 1)[0].upper()
                if verb == b"EHLO":
                    reply(b"250-loopback")
                    reply(b"250 AUTH PLAIN" if secured else b"250 STARTTLS")
                elif verb == b"STARTTLS" and not secured:
                    reply(b"220 Ready for TLS")
                    stream.close()
                    stream = None
                    conn = server.context.wrap_socket(conn, server_side=True)
                    secured = True
                    stream = conn.makefile("rb")
                elif verb == b"AUTH":
                    server.auth.append((secured, base64.b64decode(command.split()[-1])))
                    reply(b"235 Authentication successful" if secured else b"538 TLS required")
                elif verb in (b"MAIL", b"RCPT"):
                    server.envelope.append(command)
                    reply(b"250 OK")
                elif verb == b"DATA":
                    reply(b"354 End with dot")
                    parts = []
                    while True:
                        chunk = stream.readline(65536)
                        if not chunk or chunk == b".\r\n":
                            break
                        parts.append(chunk[1:] if chunk.startswith(b"..") else chunk)
                    if not chunk:
                        return
                    server.messages.append(b"".join(parts))
                    if server.outcome == "disconnect":
                        return
                    reply(b"554 Rejected" if server.outcome == "reject" else b"250 Accepted")
                elif verb == b"QUIT":
                    reply(b"221 Bye")
                    return
                elif verb == b"RSET":
                    reply(b"250 OK")
                else:
                    reply(b"500 Unsupported")
        except (OSError, ValueError) as error:
            server.errors.append(error)
        finally:
            if stream is not None:
                stream.close()
            conn.close()


class LoopbackTlsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Morv synthetic loopback")])
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
                .not_valid_after(now + timedelta(days=1))
                .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                               critical=False).sign(key, hashes.SHA256()))
        self.cert = Path(folder.name) / "local.pem"
        self.cert.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        key_file = Path(folder.name) / "key.pem"
        key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                               serialization.NoEncryption()))
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(self.cert, key_file)

    @contextmanager
    def server(self, mode, outcome="accept"):
        with socketserver.TCPServer(("127.0.0.1", 0), _SmtpHandler) as server:
            server.timeout = 10
            server.mode, server.outcome, server.context = mode, outcome, self.context
            server.auth, server.envelope, server.messages, server.errors = [], [], [], []
            thread = threading.Thread(target=server.handle_request, daemon=True)
            thread.start()
            try:
                yield server
            finally:
                thread.join(15)
                self.assertFalse(thread.is_alive(), "Loopback SMTP handler did not finish")

    def deliver(self, server, *, trusted=True):
        cfg = replace(config(), host="127.0.0.1", port=server.server_address[1], security=server.mode)
        context = ssl.create_default_context(cafile=str(self.cert)) if trusted else ssl.create_default_context()
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        with patch.object(ssl, "create_default_context", return_value=context):
            return email_transport.deliver(cfg, diag.SECRET, "buyer@example.com", "Synthetic subject",
                                           "Synthetic body", pdf=diag.PDF, filename="synthetic.pdf")

    def test_real_tls_modes_and_server_outcomes(self):
        for mode, outcome, expected in (("ssl", "accept", "accepted"), ("starttls", "accept", "accepted"),
                                        ("starttls", "reject", "rejected"),
                                        ("ssl", "disconnect", "unknown")):
            with self.subTest(mode=mode, outcome=outcome):
                with self.server(mode, outcome) as server:
                    self.assertEqual(self.deliver(server), expected)
                self.assertEqual(server.errors, [])
                self.assertEqual(server.auth, [(True, b"\x00shop@example.com\x00fake-em04-password")])
                self.assertEqual(server.envelope, [b"mail FROM:<shop@example.com>", b"rcpt TO:<buyer@example.com>"])
                self.assertEqual(len(server.messages), 1)
                message = BytesParser(policy=policy.default).parsebytes(server.messages[0])
                self.assertEqual(message["To"].addresses[0].addr_spec, "buyer@example.com")
                self.assertEqual(next(message.iter_attachments()).get_payload(decode=True), diag.PDF)

    def test_untrusted_certificate_never_authenticates_or_sends(self):
        for mode in ("ssl", "starttls"):
            with self.subTest(mode=mode):
                with self.server(mode) as server:
                    self.assertEqual(self.deliver(server, trusted=False), "not_sent")
                self.assertEqual(server.auth, [])
                self.assertEqual(server.envelope, [])
                self.assertEqual(server.messages, [])
                self.assertTrue(any(isinstance(error, ssl.SSLError) for error in server.errors))


class LargeHistoryDiagnostic(HistoryFixture, unittest.TestCase):
    def test_history_100000(self):
        with patch.dict(os.environ, {"MORV_EM04_AUDIT_ROWS": "100000"}):
            diag.EmailHistoryPerformanceDiagnostic.test_scaled_history_read_only_and_isolated(self)

    def test_history_1000000(self):
        with patch.dict(os.environ, {"MORV_EM04_AUDIT_ROWS": "1000000"}):
            diag.EmailHistoryPerformanceDiagnostic.test_scaled_history_read_only_and_isolated(self)


@require_qt()
class DocumentDeliveryMatrix(DeliveryFixture, unittest.TestCase):
    def test_all_document_types_render_and_send_without_business_writes(self):
        from morv.ui.email_documents import _make_pdf, _render

        self.app = get_app()
        ref = email_documents.Ref
        seen = set()

        def verify(reference, party, recipient):
            with self.subTest(kind=reference.kind):
                before = self.snapshot()
                data = email_documents.prepare(self.con, self.admin, reference)
                self.assertEqual((data.party_id, data.recipient), (party, recipient))
                pdf = _make_pdf(data, _render(data))
                self.assertTrue(pdf.startswith(b"%PDF-"))
                self.assertTrue(pdf.rstrip().endswith(b"%%EOF"))
                subject, body = data.templates()
                with patch("smtplib.SMTP") as smtp:
                    smtp.return_value.send_message.return_value = {}
                    result = email_delivery.send(self.con, self.admin, data, subject, body, pdf,
                                                 diag.SECRET, prior=None)
                    self.assertEqual(result.status, "accepted")
                    smtp.return_value.send_message.assert_called_once()
                    call = smtp.return_value.send_message.call_args
                    self.assertEqual(call.kwargs["to_addrs"], [recipient])
                    self.assertEqual(next(call.args[0].iter_attachments()).get_payload(decode=True), pdf)
                self.assertEqual(self.snapshot(), before)
                self.assertEqual(email_delivery.previous(self.con, data).status, "accepted")
                seen.add(reference.kind)

        def customer(reference):
            verify(reference, self.c.id, self.c.email)

        supplier = self.suppliers[0]

        def vendor(reference):
            verify(reference, supplier.id, supplier.email)

        customer(self.ref)
        today = date.today()
        expires = (today + timedelta(days=10)).isoformat()
        lines = (sale_quotes.QuoteLine(self.item, 1, 10000),)
        quote = sale_quotes.save_quote(self.con, self.admin, request_key="em04-matrix-quote",
                                       issued=self.today, expires=expires, lines=lines, customer_id=self.c.id,
                                       expected_totals=sale_quotes.preview(self.con, self.admin, lines))
        customer(ref("sale_quote", quote.quote_id, quote.revision_id))
        self.con.execute("UPDATE customers SET credit_limit=200000 WHERE id=?", (self.c.id,))
        credit = sales.post_sale(self.con, self.admin, request_key="em04-matrix-credit", customer_id=self.c.id,
                                 sale_date=self.today, lines=[sales.SaleLineIn(self.item, 1, 10000)],
                                 payments=[Payment("credit", 10000)])
        receipt = customer_receipts.post_receipt(self.con, self.admin, request_key="em04-matrix-receipt",
                                                  customer_id=self.c.id, amount=1000, method="cash",
                                                  receipt_date=self.today)
        customer(ref("customer_receipt", receipt.id))
        self.assertEqual(customer_receipts.customer_balance(self.con, self.c.id), 9000)
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (self.sale.id,)).fetchone()[0]
        returned = sale_returns.post_return(self.con, self.admin, request_key="em04-matrix-sale-return",
                                            sale_id=self.sale.id, lines=[sale_returns.ReturnLineIn(line, 1)],
                                            reason="Synthetic return", refund_method="cash", return_date=self.today)
        customer(ref("sale_return", returned.id))
        self.assertNotEqual(credit.id, self.sale.id)

        invoice = purchasing.post_invoice(self.con, self.admin, request_key="em04-matrix-purchase",
                                           supplier_id=supplier.id, supplier_invoice_no="EM04-1",
                                           invoice_date=self.today,
                                           lines=[purchasing.PurchaseLine(self.battery, 2, 20000)])
        vendor(ref("purchase_invoice", invoice.id))
        payment = treasury.post_movement(self.con, self.admin, request_key="em04-matrix-pay",
                                          kind="supplier_payment", amount=1000, memo="Synthetic payment",
                                          money_account="1110", supplier_id=supplier.id,
                                          movement_date=self.today, confirmed=True)
        vendor(ref("supplier_payment", payment.id))
        line = self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (invoice.id,)).fetchone()[0]
        returned = purchase_returns.post_return(
            self.con, self.admin, request_key="em04-matrix-purchase-return", supplier_id=supplier.id,
            lines=[purchase_returns.ReturnLine(line, 1)], reason="Synthetic return", return_date=self.today)
        vendor(ref("purchase_return", returned.id))

        tire = self.con.execute("INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super)"
                                " VALUES('tire','EM04-TR','Tire','tire',10000,10000,10000) RETURNING id").fetchone()[0]
        request = rfq.save_request(self.con, self.admin, request_key="em04-matrix-rfq", issued=self.today,
                                   expires=expires, lines=(RequestLine("a", tire, 10, 2024),),
                                   supplier_ids=(supplier.id, self.suppliers[1].id))
        vendor(ref("supplier_rfq", request.request_id, request.revision_id, supplier=supplier.id))
        line_id = rfq.get_request(self.con, self.admin, request.request_id)["lines"][0]["id"]
        offer = rfq.save_quote(
            self.con, self.admin, request_key="em04-matrix-offer", rfq_revision_id=request.revision_id,
            supplier_id=supplier.id, reference="EM04-Q", issued=self.today, expires=expires,
            terms=QuoteTerms(price_mode="none", payment_days=30),
            lines=(QuoteLine(line_id, "l1", 10, 10007, offered_item_id=tire, dot="2324", conformity="match"),))
        vendor(ref("supplier_offer", offer.offer_id, offer.revision_id))
        line_id = self.con.execute("SELECT id FROM supplier_quote_lines WHERE quote_revision_id=?",
                                   (offer.revision_id,)).fetchone()[0]
        award = rfq_awards.approve(self.con, self.admin, request_id=request.request_id,
                                   expected_revision=request.revision_id, expected_award=None,
                                   request_key="em04-matrix-award", method="manual", picks=[(line_id, 10)],
                                   reason="Synthetic approval")
        vendor(ref("supplier_award", award.award_id, offer.revision_id))

        sale = sales.post_sale(self.con, self.admin, request_key="em04-matrix-installment", customer_id=self.c.id,
                               lines=[sales.SaleLineIn(self.item, 1, 1200000)],
                               payments=[Payment("installment", 1200000)], sale_date=self.today)
        contract = installments.post_contract(
            self.con, self.admin, request_key="em04-matrix-contract", sale_id=sale.id, down=200000,
            rate_bp=1500, months=10, first_due=(today + timedelta(days=30)).isoformat(),
            national_id="29001011201234", down_method="cash", contract_date=self.today, whatsapp_ok=False)
        paid = installments.collect_payment(self.con, self.admin, request_key="em04-matrix-installment-pay",
                                            contract_id=contract.id, amount=230000, method="card")
        customer(ref("installment_receipt", paid.id))
        customer(ref("installment_schedule", contract.id))
        row = next(row for row in installment_view.collection_view(self.con, contract.id).rows if row.remaining > 0)
        customer(ref("installment_reminder", contract.id, row_no=row.no))
        start = today.replace(day=1).isoformat()
        customer(ref("customer_statement", self.c.id, start=start, end=self.today))
        vendor(ref("supplier_statement", supplier.id, start=start, end=self.today))
        self.assertEqual(seen, set(email_documents.KINDS))
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertEqual(inventory.reconcile(self.con), [])
        self.assertEqual(self.con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])
        print("EM04_EVIDENCE rendered_document_kinds=" + ",".join(sorted(seen)))

    def test_slow_send_does_not_block_ui_or_allow_second_attempt(self):
        from PySide6.QtCore import QTimer
        from morv.ui import printing, workers
        from morv.ui.email_documents import EmailComposeDialog
        from morv.ui.session import Session

        self.app = get_app()
        dialog = own_widget(self, EmailComposeDialog(Session(self.con, self.admin), self.ref))
        with patch.object(printing.PrintPreview, "exec", return_value=0):
            dialog.review_attachment()
        self.assertTrue(dialog.send_btn.isEnabled())
        before = self.snapshot()
        started, release = threading.Event(), threading.Event()
        ticks = []

        def slow_login(*args):
            started.set()
            if not release.wait(10):
                raise TimeoutError("Synthetic wait expired")

        timer = QTimer(dialog)
        timer.timeout.connect(lambda: ticks.append(dialog.busy))
        timer.start(10)
        dialog.password.setText(diag.SECRET)
        with patch.object(workers, "SYNC", False), patch("morv.ui.email_documents.ask", return_value=True), \
                patch("smtplib.SMTP") as smtp:
            smtp.return_value.login.side_effect = slow_login
            smtp.return_value.send_message.return_value = {}
            try:
                dialog.send()
                self.assertTrue(wait_until(lambda: started.is_set() and any(ticks)))
                self.assertTrue(dialog.busy)
                self.assertFalse(dialog.send_btn.isEnabled())
                self.assertFalse(dialog.cancel_btn.isEnabled())
                self.assertEqual(dialog.password.text(), "")
                dialog.send()
                smtp.assert_called_once()
            finally:
                release.set()
                self.assertTrue(wait_until(lambda: not dialog.busy))
                workers.wait_all()
                timer.stop()
            smtp.return_value.send_message.assert_called_once()
        self.assertEqual(email_delivery.previous(self.con, dialog.data).status, "accepted")
        self.assertEqual(self.snapshot(), before)
        print("EM04_EVIDENCE ui_heartbeat_during_blocked_login=true")
