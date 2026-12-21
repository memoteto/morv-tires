"""Verify email validation, transport safety, party consent, migration and restore."""
import os
import smtplib
import ssl
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import patch

from morv.core import security
from morv.core.email_policy import EmailConfig, EmailError, address, render_template
from morv.core.sales_rules import Payment
from morv.infra import backup, customers, email_config, email_contacts, email_transport
from morv.infra import purchasing, sales, suppliers, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import open_db, read_snapshot
from morv.infra.db.migrator import applied, load_migrations, migrate


def config():
    return EmailConfig(enabled=True, host="smtp.example.com", username="shop@example.com",
                       sender="shop@example.com", sender_name="Morv Tires")


class EmailPolicyTest(unittest.TestCase):
    def test_one_address_only_and_header_injection(self):
        self.assertEqual(address(" Alice+test@EXAMPLE.COM "), "Alice+test@example.com")
        self.assertEqual(address(""), "")
        for bad in ("a", "a@b", "a..b@example.com", "a@example.com,b@example.com", "Name <a@example.com>",
                    "a@example.com\r\nBcc: b@example.com", "a@-example.com", "a@example..com", "a b@example.com"):
            with self.subTest(bad=bad), self.assertRaises(EmailError):
                address(bad)
        with self.assertRaises(EmailError):
            address("", required=True)

    def test_template_allows_only_named_fields(self):
        values = dict(document="عرض", number="SQ-1", recipient="عميل", shop="متجر")
        self.assertEqual(render_template("{document} {number}", values), "عرض SQ-1")
        for bad in ("{shop.__class__}", "{shop[0]}", "{missing}", "{shop!r}", "{shop:>20}", "{"):
            with self.subTest(bad=bad), self.assertRaises(EmailError):
                render_template(bad, values)


class EmailTransportTest(unittest.TestCase):
    pdf = b"%PDF-1.7\n%%EOF\n"
    secret = "fake-app-password"

    def test_tls_before_login_and_exact_single_recipient_attachment(self):
        for mode, constructor in (("ssl", "SMTP_SSL"), ("starttls", "SMTP")):
            with self.subTest(mode=mode), patch.object(smtplib, constructor) as connect:
                client = connect.return_value
                client.send_message.return_value = {}
                result = email_transport.deliver(replace(config(), security=mode), self.secret, "alice@example.com",
                                                 "عرض سعر SQ-1", "المرفق", pdf=self.pdf, filename="SQ-1.pdf")
                self.assertEqual(result, "accepted")
                self.assertEqual(connect.call_args.kwargs["timeout"], email_transport.TIMEOUT)
                if mode == "starttls":
                    calls = [call[0] for call in client.method_calls]
                    self.assertLess(calls.index("starttls"), calls.index("login"))
                    context = client.starttls.call_args.kwargs["context"]
                else:
                    context = connect.call_args.kwargs["context"]
                self.assertTrue(context.check_hostname)
                self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
                client.login.assert_called_once_with("shop@example.com", self.secret)
                client.send_message.assert_called_once()
                msg = client.send_message.call_args.args[0]
                self.assertEqual(client.send_message.call_args.kwargs["to_addrs"], ["alice@example.com"])
                self.assertEqual(str(msg["To"]), "alice@example.com")
                self.assertIsNone(msg["Bcc"])
                attachment, = msg.iter_attachments()
                self.assertEqual(attachment.get_filename(), "SQ-1.pdf")
                self.assertEqual(attachment.get_payload(decode=True), self.pdf)

    def test_no_cleartext_fallback_no_send_on_failed_test(self):
        with patch.object(smtplib, "SMTP") as connect:
            client = connect.return_value
            client.starttls.side_effect = ssl.SSLError("TLS unavailable")
            with self.assertRaises(EmailError):
                email_transport.check_connection(config(), self.secret)
            client.login.assert_not_called()
            client.send_message.assert_not_called()
            self.assertEqual(email_transport.deliver(config(), self.secret, "alice@example.com", "test", "test"),
                             "not_sent")
        with patch.object(smtplib, "SMTP") as connect:
            self.assertTrue(email_transport.check_connection(config(), self.secret))
            connect.return_value.send_message.assert_not_called()

    def test_unknown_result_never_retries_and_rejected_is_distinct(self):
        for error, expected in ((TimeoutError("lost reply"), "unknown"),
                                (smtplib.SMTPDataError(550, b"refused"), "rejected")):
            with self.subTest(expected=expected), patch.object(smtplib, "SMTP") as connect:
                connect.return_value.send_message.side_effect = error
                self.assertEqual(email_transport.deliver(config(), self.secret, "alice@example.com", "test", "test"),
                                 expected)
                connect.assert_called_once()
                connect.return_value.send_message.assert_called_once()

    def test_invalid_headers_attachment_and_disabled_config_never_connect(self):
        with patch.object(smtplib, "SMTP") as connect:
            for kwargs in (dict(subject="test\nBcc: other@example.com"),
                           dict(pdf=b"invalid", filename="SQ.pdf"),
                           dict(pdf=self.pdf, filename="../SQ.pdf")):
                fields = dict(subject="test", body="test")
                fields.update(kwargs)
                with self.assertRaises(EmailError):
                    email_transport.deliver(config(), self.secret, "alice@example.com", **fields)
            with self.assertRaises(EmailError):
                email_transport.deliver(replace(config(), enabled=False), self.secret, "alice@example.com", "test", "test")
            connect.assert_not_called()


class EmailDatabaseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"MORV_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.con = open_main_db(Path(tmp.name) / "mail.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "Admin", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")

    def test_both_party_types_roundtrip_reset_consent_and_reject_stale_edit(self):
        for kind, store, cls, phone in (("customer", customers, customers.Customer, "01000000011"),
                                        ("supplier", suppliers, suppliers.Supplier, "01000000022")):
            with self.subTest(kind=kind):
                p = store.create(self.con, self.admin, cls(None, "Test", phone, email="old@example.com", email_ok=True))
                before = (p.email, p.email_ok)
                self.assertEqual(before, ("old@example.com", True))
                with read_snapshot(self.con):
                    self.assertEqual(email_contacts.current_recipient(self.con, self.admin, kind, p.id), ("Test", before[0]))
                original = p
                replacement = replace(p, email="new@example.com")
                with self.assertRaises(ValueError):
                    store.update(self.con, self.admin, replacement, expected_email=before)
                self.assertEqual(store.get(self.con, p.id).email, before[0])
                p = store.update(self.con, self.admin, replace(replacement, email_ok=None), expected_email=before)
                self.assertEqual((p.email, p.email_ok), ("new@example.com", False))
                with read_snapshot(self.con), self.assertRaises(EmailError):
                    email_contacts.current_recipient(self.con, self.admin, kind, p.id)
                with self.assertRaises(ValueError):
                    store.update(self.con, self.admin, original, expected_email=before, email_confirmed=True)
                p = store.update(self.con, self.admin, replace(p, email_ok=True),
                                 expected_email=(p.email, False), email_confirmed=True)
                self.assertTrue(p.email_ok)
                p = store.update(self.con, self.admin, replace(p, email=None, email_ok=None, notes="normal edit"))
                self.assertEqual((p.email, p.email_ok), ("new@example.com", True))
                store.set_active(self.con, self.admin, p.id, False)
                with read_snapshot(self.con), self.assertRaises(EmailError):
                    email_contacts.current_recipient(self.con, self.admin, kind, p.id)

    def test_communication_requires_live_permission_for_both_party_types(self):
        c = customers.create(self.con, self.admin, customers.Customer(
            None, "Customer", "01000000011", email="customer@example.com", email_ok=True))
        s = suppliers.create(self.con, self.admin, suppliers.Supplier(
            None, "Supplier", "01000000022", email="supplier@example.com", email_ok=True))
        parties = (("customer", c), ("supplier", s))
        for kind, party in parties:
            with read_snapshot(self.con), self.assertRaisesRegex(EmailError, "صلاحية"):
                email_contacts.current_recipient(self.con, self.cashier, kind, party.id)
        users.set_permission(self.con, self.admin, self.cashier.id, "email.communicate", True)
        for kind, party in parties:
            with read_snapshot(self.con):
                self.assertEqual(email_contacts.current_recipient(self.con, self.cashier, kind, party.id),
                                 (party.name, party.email))
        users.set_permission(self.con, self.admin, self.cashier.id, "email.communicate", False)
        for kind, party in parties:
            with read_snapshot(self.con), self.assertRaisesRegex(EmailError, "صلاحية"):
                email_contacts.current_recipient(self.con, self.cashier, kind, party.id)
        users.set_permission(self.con, self.admin, self.cashier.id, "email.communicate", True)
        users.set_active(self.con, self.admin, self.cashier.id, False)
        for kind, party in parties:
            with read_snapshot(self.con), self.assertRaisesRegex(EmailError, "صلاحية"):
                email_contacts.current_recipient(self.con, self.cashier, kind, party.id)

    def test_invalid_contact_rolls_back_party_and_audit(self):
        before = tuple(self.con.iterdump())
        with self.assertRaises(customers.CustomerError):
            customers.create(self.con, self.admin,
                             customers.Customer(None, "Test", "01000000033", email="not an email", email_ok=True))
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertFalse(self.con.in_transaction)

    def test_settings_permission_stale_config_and_secret_not_persisted(self):
        default = email_config.load(self.con)
        self.assertEqual(default, EmailConfig())
        with self.assertRaises(EmailError):
            email_config.save(self.con, self.cashier, config(), expected=default)
        users.set_permission(self.con, self.admin, self.cashier.id, "email.settings", True)
        with self.assertRaises(EmailError):
            email_config.save(self.con, self.cashier, config(), expected=default)
        self.assertEqual(email_config.save(self.con, self.admin, config(), expected=default), config())
        with self.assertRaises(EmailError):
            email_config.save(self.con, self.admin, default, expected=default)
        before = tuple(self.con.iterdump())
        with patch.object(email_transport, "check_connection", return_value=True) as check:
            with self.assertRaises(EmailError):
                email_config.check_connection(self.con, self.cashier, config(), "fake-secret")
            check.assert_not_called()
            self.assertTrue(email_config.check_connection(self.con, self.admin, config(), "fake-secret"))
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertNotIn("fake-secret", "\n".join(before))


class EmailMigrationTest(unittest.TestCase):
    def test_migration_keeps_all_historical_columns_and_business_rows(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MORV_DATA_DIR": folder}):
            root = Path(folder)
            with closing(open_db(root / "migration.db", create=True)) as con:
                migrations = load_migrations()
                self.assertEqual((migrations[63].version, migrations[63].name), (64, "party_email"))
                migrate(con, migrations[:63])
                admin = users.create_user(con, None, "admin", "Admin", "Admin12345", "manager")
                c = customers.create(con, admin, customers.Customer(None, "Test customer", "01000000011"))
                # Seed the historical schema before using any current supplier writer.
                supplier_id = con.execute(
                    "INSERT INTO suppliers(name,name_norm,mobile) VALUES(?,?,?) RETURNING id",
                    ("Test supplier", "test supplier", "01000000022"),
                ).fetchone()[0]
                users.audit(con, admin, "supplier.create", "supplier", supplier_id, "Test supplier · 01000000022")
                service = con.execute("INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super)"
                                      " VALUES('service','EM-SV','Service','service',10000,10000,10000) RETURNING id").fetchone()[0]
                battery = con.execute("INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super)"
                                      " VALUES('battery','EM-BT','Battery','battery',30000,30000,30000) RETURNING id").fetchone()[0]
                today = date.today().isoformat()
                purchasing.post_invoice(con, admin, request_key="em-migration-purchase", supplier_id=supplier_id,
                                        supplier_invoice_no="EM-1", invoice_date=today,
                                        lines=[purchasing.PurchaseLine(battery, 2, 20000)])
                sales.post_sale(con, admin, request_key="em-migration-sale", customer_id=c.id, sale_date=today,
                                lines=[sales.SaleLineIn(service, 1, 10000)],
                                payments=[Payment("cash", 10000, received=10000)])
                tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' "
                                                   "AND name NOT LIKE 'sqlite_%' AND name!='schema_migrations'")]
                columns = {t: ",".join(f'"{r[1]}"' for r in con.execute(f'PRAGMA table_info("{t}")')) for t in tables}

                def snapshot():
                    return {t: con.execute(f'SELECT {cols} FROM "{t}" ORDER BY {cols}').fetchall()
                            for t, cols in columns.items()}

                recorded = []

                def before_apply():
                    result = backup.create_backup(con, "pre_migration", root / "backups", plain=True)
                    self.assertTrue(result.ok)
                    with closing(open_db(result.path)) as original:
                        self.assertEqual(applied(original), {m.version: m.checksum for m in migrations[:63]})
                        self.assertEqual(original.execute("PRAGMA integrity_check").fetchone(), ("ok",))
                    recorded.append(snapshot())

                self.assertEqual(migrate(con, migrations[:64], before_apply=before_apply), [64])
                self.assertEqual(len(recorded), 1)
                self.assertEqual(snapshot(), recorded[0])
                self.assertTrue(recorded[0]["journal_lines"])
                self.assertTrue(recorded[0]["stock_lots"])
                for table in ("customers", "suppliers"):
                    self.assertEqual(con.execute(f"SELECT DISTINCT email,email_ok FROM {table}").fetchall(), [("", 0)])
                self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(con.execute("PRAGMA integrity_check").fetchone(), ("ok",))
                self.assertEqual(migrate(con, migrations[:64]), [])

    def test_restore_revokes_email_without_changing_addresses_or_source(self):
        for encrypted in (False, True):
            with self.subTest(encrypted=encrypted), tempfile.TemporaryDirectory() as folder:
                with patch.dict(os.environ, {"MORV_DATA_DIR": folder}):
                    root = Path(folder)
                    live = root / "live.db"
                    password = "Backup-Test-2026"
                    with closing(open_main_db(live)) as con:
                        admin = users.create_user(con, None, "admin", "Admin", "Admin12345", "manager")
                        c = customers.create(con, admin, customers.Customer(
                            None, "Customer", "01000000011", email="customer@example.com", email_ok=True))
                        s = suppliers.create(con, admin, suppliers.Supplier(
                            None, "Supplier", "01000000022", email="supplier@example.com", email_ok=True))
                        if encrypted:
                            backup.setup_encryption(con, password, security.new_recovery_key())
                        result = backup.create_backup(con, "manual", root / "copies", plain=not encrypted)
                        self.assertTrue(result.ok)
                        source = result.path
                        original = source.read_bytes()
                    target = root / "restored.db"
                    self.assertIsNone(backup.restore_file(target, source, secret=password if encrypted else None))
                    self.assertEqual(source.read_bytes(), original)
                    with closing(open_db(target)) as con:
                        self.assertEqual(customers.get(con, c.id).email, c.email)
                        self.assertEqual(suppliers.get(con, s.id).email, s.email)
                        self.assertFalse(customers.get(con, c.id).email_ok)
                        self.assertFalse(suppliers.get(con, s.id).email_ok)
                        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
                        self.assertEqual(con.execute("SELECT count(*) FROM audit_log "
                                                     "WHERE action='email.consent.restore'").fetchone(), (1,))
