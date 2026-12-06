"""Integrated recovery and rendered backup indicator checks using isolated shop data."""
import argparse
import hashlib
import json
import os
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from morv.core import security
from morv.core.sales_rules import Payment
from morv.infra import (backup, backup_status, installments, inventory, ledger,
                        sales, settings, users, vault)
from morv.infra.db.bootstrap import open_main_db
from tests import test_ui_dashboard_shell
from tests.qt_app import require_qt
from tests.test_backup_crypto import PW
from tools.seed_fake import seed_activity

SCALES = {"small": (100, 1000, 100), "medium": (1000, 10000, 1000), "large": (10000, 100000, 10000)}


def emit(case, **values):
    print("GO02_B3 " + json.dumps(dict(case=case, **values), ensure_ascii=True, sort_keys=True), flush=True)


def timed(fn):
    start = perf_counter()
    result = fn()
    return result, round((perf_counter() - start) * 1000, 3)


def digest(con):
    h = hashlib.sha256()
    for line in con.iterdump():
        h.update(line.encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def facts(con):
    return {
        "sales": con.execute("SELECT count(*) FROM sales").fetchone()[0],
        "contracts": con.execute("SELECT count(*) FROM installment_rows").fetchone()[0],
        "accounts": {code: ledger.account_balance(con, code)
                     for code in ("1110", "1220", "1320", "1410", "2110", "4110", "5110")},
        "stock": con.execute("SELECT coalesce(sum(qty_on_hand),0) FROM stock_lots").fetchone()[0],
        "book_value": inventory.book_value(con),
    }


class IntegratedRecoveryTest(unittest.TestCase):
    def integrity(self, con):
        self.assertEqual(con.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(ledger.unbalanced_entries(con), [])
        self.assertEqual(ledger.incomplete_entries(con), [])
        self.assertEqual(ledger.open_entries(con), [])
        self.assertEqual(inventory.reconcile(con), [])
        self.assertEqual(inventory.book_value(con), ledger.account_balance(con, "1410"))

    def scale(self, name):
        n_items, n_sales, n_contracts = SCALES[name]
        with tempfile.TemporaryDirectory(prefix="morv-go02-b3-") as tmp, patch.dict(
                os.environ, {"MORV_DATA_DIR": tmp}):
            self.exercise(Path(tmp), name, n_items, n_sales, n_contracts)

    def exercise(self, folder, name, n_items, n_sales, n_contracts):
        path = folder / "morv_tires.db"
        usb = folder / "usb"
        usb.mkdir()
        with closing(open_main_db(path)) as con:
            admin = users.create_user(con, None, "admin", "Diagnostic admin", "Admin12345", "manager")
            ids, seed_ms = timed(lambda: seed_activity(con, admin, n_items, n_sales))
            service = con.execute(
                "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
                "VALUES('service','B3-SERVICE','Service','service',1200000,1200000,1200000) RETURNING id"
            ).fetchone()[0]
            customer = con.execute(
                "INSERT INTO customers(name,name_norm,mobile,credit_limit) "
                "VALUES('Diagnostic customer','diagnostic customer','01000000123',0) RETURNING id"
            ).fetchone()[0]
            start = perf_counter()
            first_contract = None
            for i in range(n_contracts):
                sale = sales.post_sale(con, admin, request_key=f"b3-sale-{i:08d}", customer_id=customer,
                                       sale_date="2026-11-01", lines=[sales.SaleLineIn(service, 1, 1200000)],
                                       payments=[Payment("installment", 1200000)])
                doc = installments.post_contract(con, admin, request_key=f"b3-contract-{i:08d}", sale_id=sale.id,
                                                 down=200000, rate_bp=1500, months=10, first_due="2026-11-13",
                                                 national_id="29001011201234", down_method="transfer",
                                                 contract_date="2026-11-01")
                if first_contract is None:
                    first_contract = doc.id
                if i % 2 == 0:
                    installments.collect_payment(con, admin, request_key=f"b3-pay-{i:08d}",
                                                 contract_id=doc.id, amount=115000, method="transfer",
                                                 payment_date="2026-11-20")
            emit("seed", scale=name, items=n_items, cash_sales=n_sales, installment_sales=n_contracts,
                 stock_seed_ms=seed_ms, contract_seed_ms=round((perf_counter()-start)*1000, 3))
            self.assertEqual(con.execute("PRAGMA synchronous").fetchone()[0], 2)
            self.assertEqual(con.execute("SELECT count(*) FROM sales").fetchone()[0], n_sales+n_contracts)
            self.assertEqual(ledger.account_balance(con, "1320"),
                             n_contracts*1150000-((n_contracts+1)//2)*115000)
            self.integrity(con)
            backup.setup_encryption(con, PW, security.new_recovery_key())
            settings.put(con, "backup.usb_dir", str(usb))
            original_facts, original_digest = facts(con), digest(con)
            local, create_ms = timed(lambda: backup.create_backup(con, "manual"))
            external, copy_ms = timed(lambda: backup.copy_to_usb(con))
            self.assertEqual(local.sha256, external.sha256)
            result, test_ms = timed(lambda: backup.restore_test(con, external.path, local.sha256))
            self.assertTrue(result.ok, result.detail)
            with patch.object(backup, "same_drive_as_data", return_value=False), patch.object(
                    backup, "_sha256", wraps=backup._sha256) as sha:
                samples = []
                for _ in range(20):
                    status, ms = timed(lambda: backup_status.snapshot(con))
                    self.assertEqual(status.level, "ok")
                    samples.append(ms)
                self.assertEqual(sha.call_count, 0)
            emit("copy", scale=name, backup_bytes=local.size_bytes, create_ms=create_ms, copy_ms=copy_ms,
                 restore_test_ms=test_ms, indicator_median_ms=statistics.median(samples),
                 indicator_max_ms=max(samples), sqlite=sqlite3.sqlite_version)
            child = """
import os
import sys
from morv.infra import backup
from morv.infra.db.connection import open_db
def interrupted(src, dst, *args, **kwargs):
    with open(src, "rb") as inp, open(dst, "wb") as out:
        out.write(inp.read(128))
        out.flush()
        os.fsync(out.fileno())
    print("GO02_B3_PARTIAL_WRITTEN", flush=True)
    os._exit(73)
backup.shutil.copy2 = interrupted
backup.copy_to_usb(open_db(sys.argv[1]))
raise AssertionError("expected interruption")
"""
            child_result = subprocess.run([sys.executable, "-c", child, str(path)], capture_output=True,
                                          text=True, timeout=120, check=False)
            self.assertEqual(child_result.returncode, 73, child_result.stderr)
            self.assertIn("GO02_B3_PARTIAL_WRITTEN", child_result.stdout)
            self.assertEqual(backup._sha256(external.path), local.sha256)
            abandoned = sorted(p.stat().st_size for p in usb.iterdir() if p.name.endswith(".part"))
            local.path.unlink()
            self.assertFalse(local.path.exists())
            self.assertTrue(backup.restore_test(con, external.path, external.sha256).ok)
            with patch.object(backup, "same_drive_as_data", return_value=False):
                self.assertEqual(backup_status.snapshot(con).level, "danger")
            qty = inventory.on_hand(con, ids[0])
            card = ledger.account_balance(con, "1220")
            sales.post_sale(con, admin, request_key="b3-newer-sale", customer_id=None,
                            sale_date="2026-11-30", lines=[sales.SaleLineIn(ids[0], 1, 150000)],
                            payments=[Payment("card", 150000, reference="B3")])
            installments.collect_payment(con, admin, request_key="b3-newer-collection",
                                         contract_id=first_contract, amount=115000, method="transfer",
                                         payment_date="2026-11-21")
            self.assertEqual(inventory.on_hand(con, ids[0]), qty-1)
            self.assertEqual(ledger.account_balance(con, "1220"), card+150000)
            self.assertEqual(ledger.account_balance(con, "1320"), original_facts["accounts"]["1320"]-115000)
            self.integrity(con)
            newer_facts, newer_digest = facts(con), digest(con)
            self.assertNotEqual(original_digest, newer_digest)
            wal = Path(str(path) + "-wal")
            wal_bytes = wal.stat().st_size if wal.exists() else 0
        safety, restore_ms = timed(lambda: backup.restore_file(path, external.path, secret=PW))
        self.assertIsNotNone(safety)
        self.assertEqual(safety.suffix, vault.EXT)
        with closing(open_main_db(path)) as recovered:
            self.assertEqual(digest(recovered), original_digest)
            self.assertEqual(facts(recovered), original_facts)
            self.integrity(recovered)
        restored_newer = folder / "newer.db"
        _, safety_ms = timed(lambda: backup.restore_file(restored_newer, safety, secret=PW))
        with closing(open_main_db(restored_newer)) as recovered:
            self.assertEqual(digest(recovered), newer_digest)
            self.assertEqual(facts(recovered), newer_facts)
            self.integrity(recovered)
        self.assertEqual(backup._sha256(external.path), external.sha256)
        emit("roundtrip", scale=name, child_exit=73, abandoned_partial_bytes=abandoned,
             wal_bytes_before_close=wal_bytes, local_copy_deleted=True, external_unchanged=True,
             older_digest_equal=True, newer_safety_digest_equal=True, restore_ms=restore_ms,
             safety_restore_ms=safety_ms, original=original_facts, newer=newer_facts)

    def test_small_integrated_recovery(self):
        self.scale("small")


@require_qt()
class IntegratedBackupIndicatorTest(unittest.TestCase):
    setUp = test_ui_dashboard_shell.ShellSessionTest.setUp
    window = test_ui_dashboard_shell.ShellSessionTest.window

    def test_real_backup_states_paint_in_both_themes(self):
        from PySide6.QtCore import QPoint

        backup.setup_encryption(self.con, PW, security.new_recovery_key())
        folder = Path(os.environ["MORV_DATA_DIR"])
        usb = folder / "usb"
        usb.mkdir()
        settings.put(self.con, "backup.usb_dir", str(usb))
        local = backup.create_backup(self.con, "manual")
        external = backup.copy_to_usb(self.con)
        self.assertTrue(backup.restore_test(self.con, external.path, local.sha256).ok)
        with patch.object(backup, "same_drive_as_data", return_value=False):
            win = self.window()

            def check(level, key):
                win.refresh_health()
                led = win.backup_led
                self.assertEqual(led.level, level)
                self.assertEqual(led.toolTip(), "\n".join(backup_status.snapshot(self.con).lines))
                colour = led.grab().toImage().pixelColor(QPoint(led.width()//2, led.height()//2))
                self.assertEqual(colour.name().upper(), win.colors[key].upper())
                emit("rendered_indicator", dark=win.dark, level=level, pixel=colour.name())

            for dark in (False, True):
                if win.dark != dark:
                    win.toggle_theme()
                check("ok", "success")
                offline = folder / "offline"
                usb.rename(offline)
                check("warn", "warn")
                offline.rename(usb)
                external.path.unlink()
                check("danger", "danger")
                external = backup.copy_to_usb(self.con)
                self.assertTrue(backup.restore_test(self.con, external.path, local.sha256).ok)
                check("ok", "success")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scale", choices=tuple(SCALES), required=True)
    IntegratedRecoveryTest().scale(parser.parse_args().scale)
