"""Exercise email durability, independent authorization and scaled communication history."""
import json
import os
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing
from statistics import median
from time import perf_counter
from unittest.mock import patch

from morv.core.email_policy import EmailError
from morv.infra import email_delivery, email_documents, users
from morv.infra.db.connection import db_path, open_db, open_reader, transaction
from tests.test_communication_history import HistoryFixture
from tests.test_email_delivery import DeliveryFixture


PDF = b"%PDF-1.7\n%%EOF\n"
SECRET = "fake-em04-password"


class EmailIntegratedDiagnostic(DeliveryFixture, unittest.TestCase):
    def send(self, reader, actor, preview, prior=None):
        return email_delivery.send_from_worker(
            reader, actor, preview, "Synthetic subject", "Synthetic body", PDF, SECRET, prior=prior)

    def assert_integrity(self):
        self.assertEqual(self.con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_independent_connections_refuse_competing_attempt(self):
        preview = email_documents.prepare(self.con, self.admin, self.ref)
        before = self.snapshot()
        path = db_path(self.con)
        competing = []

        def compete(*args):
            with closing(open_reader(path)) as other:
                with self.assertRaises(EmailError):
                    self.send(other, self.admin, preview)
                competing.append(True)

        with closing(open_reader(path)) as reader, patch("smtplib.SMTP") as smtp:
            smtp.return_value.login.side_effect = compete
            smtp.return_value.send_message.return_value = {}
            result = self.send(reader, self.admin, preview)
            self.assertEqual(result.status, "accepted")
            smtp.assert_called_once()
            smtp.return_value.send_message.assert_called_once()
        self.assertEqual(competing, [True])
        self.assertEqual(email_delivery.previous(self.con, preview).status, "accepted")
        self.assertEqual(self.con.execute(
            "SELECT count(*) FROM audit_log WHERE action='email.send.begin'").fetchone()[0], 1)
        self.assertEqual(self.snapshot(), before)
        self.assert_integrity()

    def test_live_document_permission_revoked_on_another_connection(self):
        for perm in ("email.communicate", "sales.post"):
            users.set_permission(self.con, self.admin, self.cashier.id, perm, True)
        preview = email_documents.prepare(self.con, self.cashier, self.ref)
        path = db_path(self.con)
        revoked = []

        def revoke(*args):
            with closing(open_db(path)) as writer:
                users.set_permission(writer, self.admin, self.cashier.id, "sales.post", False)
            revoked.append(True)

        with closing(open_reader(path)) as reader, patch("smtplib.SMTP") as smtp:
            smtp.return_value.login.side_effect = revoke
            result = self.send(reader, self.cashier, preview)
            self.assertEqual(result.status, "not_sent")
            smtp.return_value.send_message.assert_not_called()
        self.assertEqual(revoked, [True])
        self.assertFalse(users.has_permission(self.con, self.cashier, "sales.post"))
        self.assertEqual(email_delivery.previous(self.con, preview).status, "not_sent")
        self.assert_integrity()

    def test_result_write_failure_rolls_back_and_blocks_resend(self):
        preview = email_documents.prepare(self.con, self.admin, self.ref)
        before = self.snapshot()
        real_audit = users.audit
        injected = []

        def fail_after_write(con, user, action, *args, **kwargs):
            real_audit(con, user, action, *args, **kwargs)
            if action == "email.send.result":
                injected.append(True)
                raise sqlite3.OperationalError("synthetic outcome write failure")

        with closing(open_reader(db_path(self.con))) as reader, patch("smtplib.SMTP") as smtp:
            smtp.return_value.send_message.return_value = {}
            with patch.object(users, "audit", side_effect=fail_after_write), self.assertRaises(EmailError):
                self.send(reader, self.admin, preview)
            self.assertEqual(injected, [True])
            self.assertEqual(self.con.execute(
                "SELECT count(*) FROM audit_log WHERE action='email.send.result'").fetchone()[0], 0)
            prior = email_delivery.previous(self.con, preview)
            self.assertEqual(prior.status, "pending")
            with self.assertRaises(EmailError):
                self.send(reader, self.admin, preview, prior)
            smtp.return_value.send_message.assert_called_once()
        self.assertEqual(self.snapshot(), before)
        self.assert_integrity()

    def test_real_process_exit_after_durable_intent(self):
        before = self.snapshot()
        preview = email_documents.prepare(self.con, self.admin, self.ref)
        child = """
import os
import sys
from unittest.mock import patch
from morv.infra import email_delivery, email_documents, users
from morv.infra.db.connection import open_db
path, actor_id, sale_id = sys.argv[1:]
with open_db(path) as con:
    actor = users.get_user(con, int(actor_id))
    preview = email_documents.prepare(con, actor, email_documents.Ref("sale", int(sale_id)))
    with patch("smtplib.SMTP") as smtp:
        smtp.return_value.send_message.side_effect = lambda *a, **kw: os._exit(77)
        email_delivery.send(con, actor, preview, "Synthetic subject", "Synthetic body",
                            b"%PDF-1.7\\n%%EOF\\n", "fake-em04-password", prior=None)
raise SystemExit(78)
"""
        result = subprocess.run(
            [sys.executable, "-c", child, db_path(self.con), str(self.admin.id), str(self.sale.id)],
            capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(result.returncode, 77, result.stderr)
        prior = email_delivery.previous(self.con, preview)
        self.assertIsNotNone(prior)
        self.assertEqual(prior.status, "unknown")
        self.assertEqual(self.con.execute(
            "SELECT count(*) FROM audit_log WHERE action='email.send.result'").fetchone()[0], 0)
        with closing(open_reader(db_path(self.con))) as reader, patch("smtplib.SMTP") as smtp:
            with self.assertRaises(EmailError):
                self.send(reader, self.admin, preview, prior)
            smtp.assert_not_called()
        self.assertEqual(self.snapshot(), before)
        self.assert_integrity()
        print("EM04_EVIDENCE process_exit=77 previous=unknown no_unconfirmed_retry")


class EmailHistoryPerformanceDiagnostic(HistoryFixture, unittest.TestCase):
    def test_scaled_history_read_only_and_isolated(self):
        count = int(os.environ.get("MORV_EM04_AUDIT_ROWS", "10000"))
        self.assertIn(count, (10000, 100000, 1000000))
        expected = self.rows()
        expected_email = self.rows(channel="email")
        self.assertEqual(len(expected), 2)
        detail = json.dumps(dict(party_kind="supplier", party_id=self.suppliers[0].id,
                                 kind="supplier_statement", reference="synthetic", domain="example.net"))
        noise = ((self.admin.id, self.admin.username, "email.send.begin", "email.delivery",
                  str(i), detail) if i % 2 else
                 (self.admin.id, self.admin.username, "synthetic.other", "synthetic", str(i), "{}")
                 for i in range(count))
        with transaction(self.con):
            self.con.executemany(
                "INSERT INTO audit_log(user_id,username,action,entity,entity_id,detail) VALUES(?,?,?,?,?,?)",
                noise)
        total = self.con.execute("SELECT count(*) FROM audit_log").fetchone()[0]
        before = self.snapshot()
        changes = self.con.total_changes
        samples = {}
        plans = {}
        for channel, wanted in (("all", expected), ("email", expected_email)):
            elapsed = []
            for _ in range(20):
                started = perf_counter()
                rows = self.rows(channel=channel)
                elapsed.append((perf_counter() - started) * 1000)
                self.assertEqual(rows, wanted)
            self.assertEqual(self.rows(channel=channel, limit=1), wanted[:1])
            self.assertEqual(self.rows(channel=channel, limit=1, offset=1), wanted[1:2])
            samples[channel] = dict(median_ms=round(median(elapsed), 3),
                                    p95_ms=round(sorted(elapsed)[18], 3), max_ms=round(max(elapsed), 3))
            statements = []
            self.con.set_trace_callback(statements.append)
            try:
                self.assertEqual(self.rows(channel=channel), wanted)
            finally:
                self.con.set_trace_callback(None)
            sql = next(q for q in statements if q.startswith("SELECT id,at,user_id,username,action,detail"))
            plans[channel] = [row[-1] for row in self.con.execute("EXPLAIN QUERY PLAN " + sql)]
        self.assertEqual(self.con.total_changes, changes)
        self.assertEqual(self.con.execute("SELECT count(*) FROM audit_log").fetchone()[0], total)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])
        print("EM04_EVIDENCE " + json.dumps(dict(
            synthetic_noise=count, audit_rows=total, repeated_open_connection=samples, plans=plans)))


if __name__ == "__main__":
    unittest.main()
