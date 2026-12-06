"""Measure backup health, interrupted off-device copy and crash recovery on disposable databases."""
import hashlib
import json
import os
import subprocess
import sys
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from morv.core import security
from morv.core.sales_rules import Payment
from morv.infra import backup, backup_status, inventory, ledger, sales, settings, vault
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import db_path
from tests import test_backup_crypto, test_sales


def _emit(case, **values):
    print("GO01_RECOVERY " + json.dumps({"case": case, **values}, ensure_ascii=True, sort_keys=True), flush=True)


def _digest(con):
    return hashlib.sha256("\n".join(con.iterdump()).encode("utf-8")).hexdigest()


def _file_digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class RecoveryDiagnostic(unittest.TestCase):
    def _fixture(self, cls):
        previous = os.environ.get("MORV_DATA_DIR")

        def restore():
            if previous is None:
                os.environ.pop("MORV_DATA_DIR", None)
            else:
                os.environ["MORV_DATA_DIR"] = previous

        self.addCleanup(restore)
        t = cls()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.addCleanup(t.tearDown)
        return t

    def _copies(self):
        t = self._fixture(test_backup_crypto._Device)
        usb = t.dir / "usb"
        usb.mkdir()
        settings.put(t.con, "backup.usb_dir", str(usb))
        local = backup.create_backup(t.con, "manual")
        external = backup.copy_to_usb(t.con)
        self.assertEqual(_file_digest(local.path), _file_digest(external.path))
        self.assertTrue(backup.restore_test(t.con, external.path).ok)
        return t, local, external

    def _integrity(self, con):
        self.assertFalse(con.in_transaction)
        self.assertEqual(con.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(ledger.unbalanced_entries(con), [])
        self.assertEqual(ledger.incomplete_entries(con), [])
        self.assertEqual(ledger.open_entries(con), [])
        self.assertEqual(inventory.reconcile(con), [])

    def test_missing_copies_and_indicator(self):
        t, local, external = self._copies()
        with patch.object(backup, "same_drive_as_data", return_value=False):
            self.assertEqual(backup_status.snapshot(t.con).level, "ok")
            local.path.unlink()
            external.path.unlink()
            self.assertEqual(backup.list_backups(), [])
            self.assertEqual(backup.list_backups(external.path.parent), [])
            state = backup_status.snapshot(t.con)
            _emit("missing_copies_indicator", local_files=0, external_files=0,
                  level=state.level, lines=state.lines, external_device_classification_simulated=True)
            self.assertEqual(state.level, "ok")

    def test_failed_restore_test_and_indicator(self):
        t, local, external = self._copies()
        data = external.path.read_bytes()
        external.path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        last_test = settings.get(t.con, "backup.last_test_at", "")
        result = backup.restore_test(t.con, external.path)
        self.assertFalse(result.ok)
        self.assertEqual(settings.get(t.con, "backup.last_test_at", ""), last_test)
        self.assertEqual(t.con.execute(
            "SELECT status FROM backup_runs WHERE action='restore_test' ORDER BY id DESC LIMIT 1"
        ).fetchone(), ("failed",))
        with patch.object(backup, "same_drive_as_data", return_value=False):
            state = backup_status.snapshot(t.con)
            _emit("failed_restore_test_indicator", restore_ok=result.ok, level=state.level,
                  lines=state.lines, local_copy_intact=_file_digest(local.path) == local.sha256,
                  external_device_classification_simulated=True)
            self.assertEqual(state.level, "ok")
        self.assertEqual(_file_digest(local.path), local.sha256)

    def test_interrupted_repeat_external_copy_overwrites_good_copy(self):
        t, local, external = self._copies()
        original = external.path.read_bytes()
        last_usb = settings.get(t.con, "backup.last_usb_at", "")

        def partial_copy(src, dst, *args, **kwargs):
            self.assertEqual(Path(src), local.path)
            self.assertEqual(Path(dst), external.path)
            with open(src, "rb") as inp, open(dst, "wb") as out:
                out.write(inp.read(128))
                out.flush()
                os.fsync(out.fileno())
            raise OSError("diagnostic interrupted copy after partial write")

        with patch.object(backup.shutil, "copy2", partial_copy), self.assertRaises(backup.BackupError):
            backup.copy_to_usb(t.con)
        self.assertNotEqual(external.path.read_bytes(), original)
        self.assertEqual(external.path.stat().st_size, 128)
        self.assertEqual(_file_digest(local.path), local.sha256)
        self.assertEqual(settings.get(t.con, "backup.last_usb_at", ""), last_usb)
        self.assertEqual(t.con.execute(
            "SELECT status FROM backup_runs WHERE action='usb_copy' ORDER BY id DESC LIMIT 1"
        ).fetchone(), ("failed",))
        self.assertFalse(backup.restore_test(t.con, external.path).ok)
        _emit("interrupted_external_copy", previous_valid_bytes=len(original), remaining_bytes=128,
              original_local_intact=True, external_restore_ok=False, last_success_unchanged=True,
              injected_io_failure=True)
        retry = backup.copy_to_usb(t.con)
        self.assertEqual(_file_digest(retry.path), local.sha256)
        self.assertTrue(backup.restore_test(t.con, retry.path).ok)

    def test_real_process_exit_rolls_back_second_sale_and_preserves_first(self):
        t = self._fixture(test_sales.SalesTest)
        path = Path(db_path(t.con))
        child = """
import os
import sys
from morv.core.sales_rules import Payment
from morv.infra import sales, users
from morv.infra.db.connection import open_db
con = open_db(sys.argv[1])
actor = users.get_user(con, int(sys.argv[2]))
item = int(sys.argv[3])
def post(key):
    return sales.post_sale(con, actor, request_key=key, customer_id=None,
                           sale_date="2026-11-10", lines=[sales.SaleLineIn(item, 1, 150000)],
                           payments=[Payment("card", 150000, reference="GO01")])
post("go01-crash-committed")
original = sales.audit
def exit_after_audit(c, by, action, *args, **kwargs):
    original(c, by, action, *args, **kwargs)
    if action == "sale.post":
        assert c.in_transaction
        assert c.execute("SELECT count(*) FROM sales").fetchone()[0] == 2
        print("GO01_CHILD_SECOND_SALE_WRITTEN", flush=True)
        os._exit(73)
sales.audit = exit_after_audit
post("go01-crash-uncommitted")
raise AssertionError("exit did not happen")
"""
        result = subprocess.run([sys.executable, "-c", child, str(path), str(t.admin.id), str(t.tire)],
                                capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(result.returncode, 73, result.stderr)
        self.assertIn("GO01_CHILD_SECOND_SALE_WRITTEN", result.stdout)
        self.assertEqual(t.con.execute("SELECT request_key FROM sales ORDER BY id").fetchall(),
                         [("go01-crash-committed",)])
        self.assertEqual(inventory.on_hand(t.con, t.tire), 3)
        self.assertEqual(ledger.account_balance(t.con, "1410"), 340000)
        self.assertEqual(ledger.account_balance(t.con, "1220"), 150000)
        self._integrity(t.con)
        wal = Path(str(path) + "-wal")
        self.assertTrue(wal.exists() and wal.stat().st_size > 0)
        wal_bytes = wal.stat().st_size
        backup.setup_encryption(t.con, test_backup_crypto.PW, security.new_recovery_key())
        expected = _digest(t.con)
        copied = backup.create_backup(t.con, "manual")
        self.assertTrue(copied.ok)
        recovered = t.dir / "recovered.db"
        backup.restore_file(recovered, copied.path, secret=test_backup_crypto.PW)
        with closing(open_main_db(recovered)) as con:
            self.assertEqual(_digest(con), expected)
            self._integrity(con)
            self.assertEqual(inventory.on_hand(con, t.tire), 3)
            self.assertEqual(ledger.account_balance(con, "1410"), 340000)
            self.assertEqual(ledger.account_balance(con, "1220"), 150000)
        _emit("process_exit_and_wal_backup", child_exit=result.returncode, late_writes_observed=True,
              committed_sales=1, uncommitted_sales=0, wal_bytes=wal_bytes, restored_full_dump_equal=True,
              restored_qty=3, restored_inventory_piasters=340000, restored_bank_piasters=150000)

    def test_restore_over_newer_business_data_and_recover_safety_copy(self):
        t = self._fixture(test_sales.SalesTest)
        backup.setup_encryption(t.con, test_backup_crypto.PW, security.new_recovery_key())
        t.post([sales.SaleLineIn(t.tire, 1, 150000)], [Payment("card", 150000, reference="GO01")])
        earlier = _digest(t.con)
        saved = backup.create_backup(t.con, "manual")
        t.post([sales.SaleLineIn(t.tire, 1, 150000)], [Payment("card", 150000, reference="GO01")])
        later = _digest(t.con)
        self.assertNotEqual(earlier, later)
        path = Path(db_path(t.con))
        t.con.close()
        safety = backup.restore_file(path, saved.path, secret=test_backup_crypto.PW)
        self.assertIsNotNone(safety)
        self.assertEqual(safety.suffix, vault.EXT)
        with closing(open_main_db(path)) as con:
            self.assertEqual(_digest(con), earlier)
            self.assertEqual(inventory.on_hand(con, t.tire), 3)
            self.assertEqual(ledger.account_balance(con, "1410"), 340000)
            self.assertEqual(ledger.account_balance(con, "1220"), 150000)
            self._integrity(con)
        recovered = t.dir / "safety-recovered.db"
        backup.restore_file(recovered, safety, secret=test_backup_crypto.PW)
        with closing(open_main_db(recovered)) as con:
            self.assertEqual(_digest(con), later)
            self.assertEqual(inventory.on_hand(con, t.tire), 2)
            self.assertEqual(ledger.account_balance(con, "1410"), 240000)
            self.assertEqual(ledger.account_balance(con, "1220"), 300000)
            self._integrity(con)
        self.assertEqual(_file_digest(saved.path), saved.sha256)
        _emit("restore_and_safety_roundtrip", original_backup_unchanged=True,
              historical_dump_equal=True, safety_dump_equal=True, historical_qty=3, safety_qty=2,
              historical_inventory_piasters=340000, safety_inventory_piasters=240000,
              historical_bank_piasters=150000, safety_bank_piasters=300000)
