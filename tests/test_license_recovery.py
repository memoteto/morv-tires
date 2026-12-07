"""Verify encrypted recovery export and measure the guarded SQLite connection."""
import sqlite3
import unittest
from contextlib import closing
from statistics import median
from time import perf_counter_ns
from unittest.mock import patch

from morv.core import security
from morv.core.sales_rules import Payment
from morv.infra import backup, backup_job, inventory, sales, settings, users, vault
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import open_db
from morv.infra.license_gate import LicenseGate
from morv.infra.sales import SaleLineIn
from tests import test_license_state, test_sales
from tests.test_licensing import DAY, START

_BACKUP_PASSWORD = "Test-Backup-Password-26"


class LicenseRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.clock = test_license_state.LicenseStateTest()
        self.clock.setUp()
        self.addCleanup(self.clock.doCleanups)
        self.gate = LicenseGate(self.clock.store)
        self.gate.activate(self.clock.token(days=1))
        self.shop = test_sales.SalesTest()
        self.shop.setUp()
        self.addCleanup(self.shop.tearDown)
        self.path = self.shop.dir / "s.db"
        self.recovery = security.new_recovery_key()
        backup.setup_encryption(self.shop.con, _BACKUP_PASSWORD, self.recovery)
        self.reopen(self.gate)

    def reopen(self, gate):
        self.shop.con.close()
        self.shop.con = open_main_db(self.path, license_gate=gate)

    @property
    def con(self):
        return self.shop.con

    def expire(self):
        self.clock.wall = START + DAY
        self.clock.tick = DAY * 1_000_000_000

    def post(self):
        return self.shop.post([SaleLineIn(self.shop.tire, 1, 200000)],
                              [Payment("cash", 200000, received=200000)])

    def test_expired_restart_export_and_permanent_activation(self):
        self.assertEqual(users.login(self.con, self.shop.admin.username, "Admin12345").id,
                         self.shop.admin.id)
        self.post()
        self.expire()
        self.gate = LicenseGate(self.clock.new_store())
        self.reopen(self.gate)
        before = list(self.con.iterdump())
        with self.assertRaises(sqlite3.DatabaseError):
            self.post()
        with self.assertRaises(sqlite3.DatabaseError):
            settings.put(self.con, "license.recovery.marker", "changed")
        self.assertEqual(inventory.reconcile(self.con), [])
        self.assertEqual(self.con.execute("SELECT sum(debit-credit) FROM journal_lines").fetchone()[0], 0)
        dest = self.shop.dir / "export"
        result = backup.export_encrypted_readonly(self.path, dest, self.recovery)
        self.assertTrue(result.ok)
        self.assertEqual(result.path.suffix, vault.EXT)
        decrypted = self.shop.dir / "recovered.db"
        vault.open_vault(result.path, decrypted, secret=_BACKUP_PASSWORD)
        self.assertTrue(backup.verify_db_file(decrypted)[0])
        with closing(sqlite3.connect(decrypted)) as recovered:
            self.assertEqual(list(recovered.iterdump()), before)
        self.assertEqual(list(self.con.iterdump()), before)
        self.assertEqual(list(dest.iterdir()), [result.path])
        self.gate.activate(self.clock.token(permanent=True, start=self.clock.wall))
        self.post()
        self.assertEqual(self.shop.counts()[0], 2)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_export_refuses_wrong_secret_without_writing(self):
        self.expire()
        before = list(self.con.iterdump())
        dest = self.shop.dir / "export"
        with self.assertRaises(backup.BackupError):
            backup.export_encrypted_readonly(self.path, dest, "wrong-secret")
        self.assertFalse(dest.exists())
        self.assertEqual(list(self.con.iterdump()), before)

    def test_guarded_connection_measurement(self):
        def measure(gate):
            with closing(open_db(self.path, license_gate=gate)) as con:
                reads, writes = [], []
                for _ in range(5):
                    start = perf_counter_ns()
                    for _ in range(100):
                        con.execute("SELECT count(*) FROM items").fetchone()
                    reads.append(perf_counter_ns() - start)
                    start = perf_counter_ns()
                    for _ in range(20):
                        settings.put(con, "license.benchmark.marker", "fixed")
                    writes.append(perf_counter_ns() - start)
                self.assertEqual(settings.get(con, "license.benchmark.marker"), "fixed")
                return int(median(reads)), int(median(writes))

        plain = measure(None)
        guarded = measure(self.gate)
        print(f"LIC01 SQLite benchmark median ns: 100 reads plain={plain[0]} guarded={guarded[0]}; "
              f"20 settings writes plain={plain[1]} guarded={guarded[1]}")
        self.assertEqual(inventory.reconcile(self.con), [])


    def test_worker_uses_the_guard_and_preserves_backup_after_expiry(self):
        with patch.object(backup_job.paths, "db_path", return_value=self.path):
            self.expire()
            before = self.shop.counts()
            with patch.object(backup_job, "open_db", wraps=open_db) as opened:
                result = backup_job.run_scheduled_alone(self.shop.admin.username, license_gate=self.gate)
                opened.assert_called_once_with(self.path, license_gate=self.gate)
            self.assertIn("نسخة يومية", result)
            self.assertEqual(self.shop.counts(), before)
            self.assertTrue(settings.get(self.con, "backup.last_daily_at"))
            self.assertTrue(backup.list_backups()[0].encrypted)
            with self.assertRaises(sqlite3.DatabaseError):
                self.post()
            self.assertEqual(inventory.reconcile(self.con), [])

    def test_sale_latency_from_equal_starting_snapshots(self):
        self.shop.purchase(self.shop.tire, 40, 100000, "2024", "license-bench-buy")
        timings = []
        totals = []
        for name, gate in (("plain", None), ("guarded", self.gate)):
            target = self.shop.dir / f"{name}.db"
            with closing(sqlite3.connect(target)) as dest:
                self.con.backup(dest)
            with closing(open_db(target, license_gate=gate)) as con:
                values = []
                for index in range(12):
                    start = perf_counter_ns()
                    sales.post_sale(con, self.shop.admin, request_key=f"lic-bench-sale-{index:04d}",
                                    lines=[SaleLineIn(self.shop.tire, 1, 200000)],
                                    payments=[Payment("cash", 200000, received=200000)],
                                    customer_id=None, sale_date="2026-11-10")
                    values.append(perf_counter_ns() - start)
                timings.append(int(median(values)))
                self.assertEqual(inventory.reconcile(con), [])
                self.assertEqual(con.execute("SELECT sum(debit-credit) FROM journal_lines").fetchone()[0], 0)
                totals.append((con.execute("SELECT count(*) FROM sales").fetchone()[0],
                               con.execute("SELECT sum(debit),sum(credit) FROM journal_lines").fetchone()))
        self.assertEqual(totals[0], totals[1])
        print(f"LIC01 actual cash sale median ns: plain={timings[0]} guarded={timings[1]}")
