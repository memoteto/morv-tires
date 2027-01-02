"""Work-time backup: when it is due, one at a time, honest failures, retention, and a real restore."""
import os
import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from morv.core.sales_rules import Payment
from morv.infra import (backup, backup_auto, installments, ledger, purchasing, sale_returns, sales, settings,
                        stock_adjustments, vault)
from morv.infra.db.connection import transaction
from morv.infra.purchasing import PurchaseLine
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn
from morv.infra.stock_adjustments import AdjustLine
from tests import test_backup_crypto
from tests.test_backup_crypto import PW

NOW = datetime(2026, 12, 30, 12, 0, 0)


def autos() -> list[Path]:
    return [b.path for b in backup.list_backups() if b.kind == backup.AUTO]


class AutoBase(test_backup_crypto._Device):
    def setUp(self):
        super().setUp()
        self.n = 0
        self.mark_clean()

    def mark_clean(self):
        """The state right after a startup or closing copy: marks in place, last copy just now."""
        backup.create_backup(self.con, "daily")
        settings.put(self.con, "backup.last_ok_at", NOW.strftime("%Y-%m-%d %H:%M:%S"))

    def operate(self, times=1):
        for _ in range(times):
            self.n += 1
            with transaction(self.con):
                ledger.post_entry(self.con, self.admin, "2026-12-29", "test", 5000 + self.n, "عملية وهمية",
                                  [("1110", 100, 0), ("4110", 0, 100)])

    def run_at(self, seconds: float) -> list[str]:
        return backup_auto.run_if_due(self.con, "admin", NOW + timedelta(seconds=seconds))


class DueTest(AutoBase):
    def test_nothing_changed_means_no_copy_however_long_it_has_been(self):
        self.assertEqual(self.run_at(3600), [])
        self.assertEqual(autos(), [])
        self.assertIsNone(backup_auto.due(self.con, NOW + timedelta(days=2)))

    def test_ten_operations_make_a_copy_at_once_and_nine_do_not(self):
        self.operate(9)
        self.assertEqual(self.run_at(5), [])
        self.assertEqual(autos(), [])
        self.operate()
        lines = self.run_at(5)
        self.assertEqual(len(autos()), 1)
        self.assertIn("10 عمليات", lines[0])
        self.assertIsNone(backup_auto.due(self.con, NOW + timedelta(seconds=6)))      # the position moved on

    def test_five_minutes_with_a_change_make_a_copy_and_less_does_not(self):
        self.operate()
        self.assertEqual(self.run_at(299), [])
        self.assertEqual(autos(), [])
        self.assertIn("5 دقائق", self.run_at(300)[0])
        self.assertEqual(len(autos()), 1)
        self.assertEqual(self.run_at(900), [])                                          # unchanged since: no second copy
        self.assertEqual(len(autos()), 1)

    def test_an_audited_change_without_a_ledger_entry_also_counts(self):
        from morv.infra import users
        users.audit(self.con, self.admin, "customer.create", "customer", 1, "عميل وهمي")
        self.assertEqual(self.run_at(10), [])
        self.assertIsNotNone(backup_auto.due(self.con, NOW + timedelta(seconds=400)))
        users.audit(self.con, None, "login.ok", "user", 1, None)                        # a login is not a change
        self.assertEqual(backup_auto.due(self.con, NOW + timedelta(seconds=10)), None)

    def test_any_other_copy_moves_the_position_so_nothing_is_copied_twice(self):
        self.operate(3)
        backup.create_backup(self.con, "manual")
        self.assertIsNone(backup_auto.due(self.con, NOW + timedelta(hours=1)))
        self.operate()
        self.assertEqual(backup_auto.due(self.con, NOW + timedelta(hours=2)), "time")

    def test_the_first_look_after_an_upgrade_takes_a_real_verified_copy_before_it_records_a_position(self):
        self.operate(20)
        settings.put(self.con, backup.AUTO_MARK, "")
        self.assertEqual(backup_auto.due(self.con, NOW), "baseline")
        lines = self.run_at(10)
        self.assertIn("نقطة البداية", lines[0])
        (made,) = autos()
        self.assertTrue(vault.opens_with(made, backup.device_dek(self.con)))     # written and read back whole
        self.assertEqual(backup.auto_last(self.con)["file"], made.name)
        self.assertIsNone(backup_auto.due(self.con, NOW + timedelta(hours=1)))

    def test_a_failed_baseline_copy_never_records_a_position_and_is_retried_after_the_interval(self):
        self.operate(5)
        settings.put(self.con, backup.AUTO_MARK, "")
        with mock.patch.object(backup, "_write_backup", side_effect=OSError("broken")):
            lines = self.run_at(5)
        self.assertIn("فشلت النسخة التلقائية", lines[0])
        self.assertEqual(settings.get(self.con, backup.AUTO_MARK, ""), "")       # not treated as saved
        self.assertEqual(backup.health(self.con)[0], "danger")
        self.assertIsNone(backup_auto.due(self.con, NOW + timedelta(seconds=100)))
        self.assertEqual(backup_auto.due(self.con, NOW + timedelta(seconds=400)), "baseline")
        self.assertIn("نقطة البداية", self.run_at(400)[0])
        self.assertEqual(settings.get(self.con, backup.AUTO_ERROR, ""), "")

    def test_a_saved_draft_edit_counts_even_without_an_entry_or_an_audit_row(self):
        con = self.con
        con.execute("INSERT INTO document_drafts (request_key, kind, owner_id, title, payload) "
                    "VALUES ('draft-key-0001', 'sale', ?, 'فاتورة', '{}')", (self.admin.id,))
        mark = backup.change_mark(con)
        settings.put(con, backup.AUTO_MARK, mark)
        self.assertIsNone(backup_auto.due(con, NOW + timedelta(hours=1)))
        con.execute("UPDATE document_drafts SET payload='{\"lines\": [1]}', version=version+1")
        self.assertNotEqual(backup.change_mark(con), mark)
        self.assertEqual(backup_auto.due(con, NOW + timedelta(seconds=400)), "time")       # five quiet minutes
        self.assertEqual(backup_auto.due(con, NOW + timedelta(seconds=5)), None)           # but no sooner
        self.assertIn("5 دقائق", self.run_at(400)[0])
        self.assertIsNone(backup_auto.due(con, NOW + timedelta(hours=2)))                  # no repeat without changes
        con.execute("DELETE FROM document_drafts")                                          # a discarded draft is a change
        self.assertIsNotNone(backup_auto.due(con, NOW + timedelta(hours=2)))

    def test_deleted_only_daily_copy_is_recreated_without_changes(self):
        only, = backup.list_backups()
        only.path.unlink()
        self.assertEqual(backup.change_mark(self.con), settings.get(self.con, backup.AUTO_MARK))
        self.assertEqual(backup_auto.due(self.con, NOW), "time")
        self.run_at(5)
        self.assertEqual(len(autos()), 1)
        self.assertTrue(backup.restore_test(self.con, autos()[0]).ok)
        self.assertNotEqual(backup.health(self.con)[0], "danger")
        self.assertIsNone(backup_auto.due(self.con, NOW + timedelta(hours=1)))

    def test_deleted_only_manual_copy_is_recreated_without_changes(self):
        for copy in backup.list_backups():
            copy.path.unlink()
        original = backup.create_backup(self.con, "manual")
        original.path.unlink()
        self.assertEqual(backup_auto.due(self.con, NOW), "time")
        self.run_at(5)
        self.assertEqual(len(autos()), 1)
        self.assertNotEqual(backup.health(self.con)[0], "danger")
        self.assertIsNone(backup_auto.due(self.con, NOW + timedelta(hours=1)))

    def test_no_encryption_no_automatic_copy(self):
        settings.put(self.con, "backup.keyring", "")
        self.assertEqual(self.run_at(900), [])


class OneAtATimeTest(AutoBase):
    def test_a_second_copy_while_one_runs_is_refused_and_waits_for_the_next_look(self):
        self.operate(10)
        inside, release = threading.Event(), threading.Event()
        real = backup._write_backup

        def slow(*args, **kw):
            inside.set()
            release.wait(10)
            return real(*args, **kw)

        errors = []
        with mock.patch.object(backup, "_write_backup", side_effect=slow):
            worker = threading.Thread(target=lambda: self._first(errors))
            worker.start()
            self.assertTrue(inside.wait(10))
            self.assertEqual(self.run_at(5), [])                  # busy: no copy, no failure recorded
            self.assertEqual(settings.get(self.con, backup.AUTO_ERROR, ""), "")
            release.set()
            worker.join(20)
        self.assertEqual(errors, [])
        self.assertEqual(len(autos()), 1)

    def _first(self, errors):
        from morv.infra.db.bootstrap import open_main_db
        other = open_main_db(self.dir / "morv_tires.db")
        try:
            backup.create_auto_backup(other)
        except Exception as e:                                    # noqa: BLE001
            errors.append(e)
        finally:
            other.close()


class FailureTest(AutoBase):
    def test_low_space_is_told_plainly_and_never_shown_as_success(self):
        self.operate(10)
        before = settings.get(self.con, "backup.last_ok_at", "")
        low = mock.Mock(free=1024)
        with mock.patch("morv.infra.backup.shutil.disk_usage", return_value=low):
            lines = self.run_at(5)
        self.assertIn(backup.LOW_SPACE, lines[0])
        self.assertEqual(autos(), [])
        self.assertEqual(settings.get(self.con, "backup.last_ok_at", ""), before)
        level, text = backup.health(self.con)
        self.assertEqual(level, "danger")
        self.assertIn(backup.LOW_SPACE, text)
        self.assertEqual(self.run_at(200), [])                    # a failed try waits out the interval
        self.assertEqual(self.run_at(306)[0][:4], "نسخة")          # then it tries again, and now it works
        self.assertEqual(len(autos()), 1)
        self.assertEqual(settings.get(self.con, backup.AUTO_ERROR, ""), "")

    def test_a_write_failure_leaves_no_file_and_no_success(self):
        self.operate(10)
        before = settings.get(self.con, "backup.last_ok_at", "")
        with mock.patch.object(backup, "_write_backup", side_effect=OSError("broken")):
            lines = self.run_at(5)
        self.assertIn("فشلت النسخة التلقائية", lines[0])
        self.assertEqual(autos(), [])
        self.assertEqual(settings.get(self.con, "backup.last_ok_at", ""), before)
        self.assertEqual(backup.health(self.con)[0], "danger")
        self.assertEqual([p for p in backup.paths.backups_dir().iterdir() if "snapshot" in p.name or ".part" in p.name], [])


class RetentionTest(AutoBase):
    def test_only_old_work_time_copies_go_and_manual_ones_are_never_touched(self):
        folder = backup.paths.backups_dir()
        now = datetime.now().replace(microsecond=0)
        made = []
        for kind, count in ((backup.AUTO, 12), ("manual", 9), ("daily", 3), ("pre_migration", 2)):
            for i in range(count):
                path = folder / f"morv_tires_{now - timedelta(minutes=i + 1):%Y%m%d_%H%M%S}_{i:06d}_{kind}.mtb"
                path.write_bytes(b"x")
                made.append(path)
        manual = sorted(p for p in made if p.name.endswith("_manual.mtb"))
        removed = backup.prune_auto()
        self.assertEqual(len(removed), 12 - backup.KEEP_AUTO)
        self.assertTrue(all(p.name.endswith("_auto.mtb") for p in removed))
        self.assertEqual(sorted(p for p in made if p.name.endswith("_manual.mtb") and p.exists()), manual)
        self.assertEqual(len([p for p in autos()]), backup.KEEP_AUTO)
        self.assertEqual({p.name for p in removed}, {p.name for p in made if p.name.endswith("_auto.mtb")
                                                     and not p.exists()})

    def test_the_daily_retention_keeps_recent_work_time_copies_too(self):
        folder = backup.paths.backups_dir()
        now = datetime.now().replace(microsecond=0)
        for i in range(10):
            (folder / f"morv_tires_{now - timedelta(minutes=i + 1):%Y%m%d_%H%M%S}_{i:06d}_auto.mtb").write_bytes(b"x")
        backup.prune()
        self.assertEqual(len(autos()), backup.KEEP_AUTO)


class RestoreTest(AutoBase):
    def test_a_work_time_copy_restores_onto_a_separate_database_with_everything(self):
        con, admin = self.con, self.admin
        con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد','مورد','01000000001')")
        sup = con.execute("SELECT id FROM suppliers").fetchone()[0]
        cust = con.execute("INSERT INTO customers (name, name_norm, mobile, credit_limit) VALUES "
                           "('ع','ع','01000000012',100000000) RETURNING id").fetchone()[0]
        tire = con.execute("INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
                           "VALUES ('tire','TR-B','TR-B','tr-b',300000,300000,300000) RETURNING id").fetchone()[0]
        service = con.execute("INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
                              "VALUES ('service','SV-B','خدمة','خدمه',1200000,1200000,1200000) RETURNING id").fetchone()[0]
        purchasing.post_invoice(con, admin, request_key="auto-buy-0001", supplier_id=sup, supplier_invoice_no="S-1",
                                invoice_date="2026-11-01", lines=[PurchaseLine(tire, 5, 100000, "2424")])
        sale = sales.post_sale(con, admin, request_key="auto-sale-0001", customer_id=None,
                               lines=[SaleLineIn(tire, 2, 300000)], payments=[Payment("cash", 600000, received=600000)],
                               sale_date="2026-11-10")
        line = con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        sale_returns.post_return(con, admin, request_key="auto-ret-00001", sale_id=sale.id,
                                 lines=[ReturnLineIn(line, 1, "sound")], reason="إلغاء", return_date="2026-11-12")
        stock_adjustments.post_adjustment(con, admin, request_key="auto-adj-00001", adjust_date="2026-11-13",
                                          reason="جرد", lines=[AdjustLine(tire, "loss", 1)])
        credit = sales.post_sale(con, admin, request_key="auto-sale-0002", customer_id=cust,
                                 lines=[SaleLineIn(service, 1, 1200000)], payments=[Payment("installment", 1200000)],
                                 sale_date="2026-10-10")
        contract = installments.post_contract(con, admin, request_key="auto-ic-000001", sale_id=credit.id, down=200000,
                                              rate_bp=1500, months=10, first_due="2026-11-13", national_id="29001011201234",
                                              down_method="card", contract_date="2026-10-13")
        installments.collect_payment(con, admin, request_key="auto-pay-00001", contract_id=contract.id, amount=115000,
                                     method="cash", payment_date="2026-11-13")
        from morv.infra import expense_reclassification, inventory, quantity_corrections, treasury
        buy = purchasing.post_invoice(con, admin, request_key="auto-buy-0002", supplier_id=sup,
                                      supplier_invoice_no="S-2", invoice_date="2026-11-14",
                                      lines=[PurchaseLine(tire, 2, 100000, "2524")])
        pl = con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (buy.id,)).fetchone()[0]
        p = quantity_corrections.preview_purchase(con, pl, 3, "2026-11-14")
        quantity_corrections.post_purchase_correction(
            con, admin, request_key="auto-pqc-0001", purchase_line_id=pl, new_qty=3, reason="تصحيح شراء",
            expected_cost_total=p.cost_total, expected_recorded_qty=p.recorded_qty, posting_date=p.posting_date)
        corrected_sale = sales.post_sale(
            con, admin, request_key="auto-sale-0003", customer_id=None, lines=[SaleLineIn(tire, 1, 300000)],
            payments=[Payment("cash", 300000, received=300000)], sale_date="2026-11-15")
        sl = con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (corrected_sale.id,)).fetchone()[0]
        d = quantity_corrections.preview_direct(con, sl, 2, "2026-11-15")
        quantity_corrections.post_direct_correction(
            con, admin, request_key="auto-sqc-0001", sale_line_id=sl, target_qty=2, reason="تصحيح بيع",
            expected_amount=d.amount, expected_direction=d.direction, expected_effective_before=d.effective_before,
            expected_entry_lines=d.entry_lines, posting_date=d.posting_date)
        moved = treasury.post_movement(con, admin, request_key="auto-exp-0001", kind="expense", amount=10000,
                                       memo="نجارة", money_account="1110", other_account="5210",
                                       movement_date="2026-11-15").id
        e = expense_reclassification.preview(con, moved, "5250", "2026-11-15")
        expense_reclassification.post_reclassification(
            con, admin, request_key="auto-erc-0001", movement_id=moved, to_account="5250", reason="نجارة",
            expected_from=e.from_account, expected_amount=e.amount, confirmed=True, posting_date=e.posting_date)
        self.assertEqual(inventory.reconcile(con), [])
        self.assertEqual(con.execute("SELECT effective_qty FROM sale_line_quantities WHERE sale_line_id=?",
                                     (sl,)).fetchone()[0], 2)
        self.assertEqual(con.execute("SELECT effective_qty FROM purchase_line_quantities WHERE purchase_line_id=?",
                                     (pl,)).fetchone()[0], 3)
        # A shop that has worked for a while: the copy comes from the work-time rule, not from a manual call
        self.assertIn("نسخة تلقائية", self.run_at(400)[0])
        (made,) = autos()
        restored = self.dir / "restored.db"
        vault.open_vault(made, restored, secret=PW)
        self.assertTrue(backup.verify_db_file(restored)[0])
        self.assertTrue(backup.restore_test(con, made).ok)
        copy = sqlite3.connect(restored)
        try:
            tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE "
                                                "'sqlite_%' AND name NOT IN ('backup_runs', 'settings') ORDER BY name")]
            self.assertGreater(len(tables), 50)
            for table in tables:
                order = "ORDER BY 1"
                self.assertEqual(copy.execute(f"SELECT * FROM {table} {order}").fetchall(),
                                 con.execute(f"SELECT * FROM {table} {order}").fetchall(), table)
            for table in ("sales", "purchase_invoices", "installment_contracts", "stock_adjustments", "sale_returns",
                          "stock_movements", "journal_entries", "quantity_corrections", "expense_reclassifications"):
                self.assertGreater(copy.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0, table)
            self.assertEqual(copy.execute("SELECT coalesce(sum(debit) - sum(credit), 0) FROM journal_lines").fetchone()[0], 0)
        finally:
            copy.close()

        # Exercise the actual replacement path on a different, pre-correction dummy database.
        baseline = next(b.path for b in backup.list_backups() if b.kind == "daily")
        destination = self.dir / "separate" / "morv_tires.db"
        destination.parent.mkdir()
        vault.open_vault(baseline, destination, secret=PW)
        self.assertIsNotNone(backup.restore_file(destination, made, secret=PW, by=admin))
        self.assertTrue(backup.verify_db_file(destination)[0])
        with closing(sqlite3.connect(destination)) as copy:
            for table in ("sales", "sale_lines", "purchase_invoices", "purchase_lines", "quantity_corrections",
                          "expense_reclassifications", "stock_movements", "stock_lots", "cost_layers",
                          "cost_allocations", "journal_entries", "journal_lines", "treasury_movements",
                          "installment_contracts"):
                self.assertEqual(copy.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall(),
                                 con.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall(), table)
            self.assertEqual(copy.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(inventory.reconcile(copy), [])


class LastCopyRecordTest(AutoBase):
    def test_the_last_good_copy_is_recorded_with_name_size_hash_and_verification(self):
        self.operate(10)
        self.run_at(5)
        (made,) = autos()
        record = backup.auto_last(self.con)
        self.assertEqual((record["file"], record["size"], record["verified"]), (made.name, made.stat().st_size, True))
        self.assertEqual(record["sha256"], backup._sha256(made))
        lines = backup.auto_summary(self.con)
        self.assertIn(record["at"][:16], lines[0])
        self.assertEqual(len(lines), 1)                                   # no failed try to show

    def test_a_failed_try_is_kept_apart_from_the_last_success_and_a_new_success_clears_the_alert(self):
        self.operate(10)
        self.run_at(5)
        good = backup.auto_last(self.con)
        self.operate(10)
        with mock.patch.object(backup, "_write_backup", side_effect=OSError("broken")):
            self.run_at(100)
        self.assertEqual(backup.auto_last(self.con), good)                # the success is still on record
        lines = backup.auto_summary(self.con)
        self.assertEqual(len(lines), 2)
        self.assertIn("آخر محاولة فاشلة", lines[1])
        self.assertIn(backup.failure_reason(OSError()), lines[1])
        self.assertNotIn("broken", lines[1])
        self.assertEqual(backup.health(self.con)[0], "danger")
        self.run_at(500)                                                  # the next try works
        self.assertEqual(settings.get(self.con, backup.AUTO_ERROR, ""), "")
        self.assertEqual(settings.get(self.con, backup.AUTO_ERROR_AT, ""), "")
        self.assertNotEqual(backup.auto_last(self.con)["file"], good["file"])
        self.assertEqual(len(backup.auto_summary(self.con)), 1)
        self.assertNotEqual(backup.health(self.con)[1][:6], "فشلت آ")

    def test_an_older_daily_backup_never_makes_the_status_look_fine_while_the_newest_auto_copy_is_gone_or_bad(self):
        self.operate(10)
        self.run_at(5)
        settings.put(self.con, "backup.last_ok_at", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        backup.create_backup(self.con, "daily")                           # a fresh, healthy daily exists
        self.assertNotEqual(backup.health(self.con)[0], "danger")
        (made,) = autos()
        made.write_bytes(b"not a vault")                                   # the newest auto copy is damaged
        level, text = backup.health(self.con)
        self.assertEqual(level, "danger")
        self.assertIn(made.name, text)
        made.unlink()                                                      # or gone
        level, text = backup.health(self.con)
        self.assertEqual(level, "danger")
        self.assertIn("مفقودة", text)


class NewestRestorableTest(AutoBase):
    def _with_auto(self):
        self.operate(10)
        self.run_at(5)
        (made,) = autos()
        return made

    def test_the_flash_copy_and_the_restore_test_take_the_newest_valid_copy_auto_included(self):
        auto = self._with_auto()
        usb = self.dir / "usb"
        usb.mkdir()
        backup.set_usb_dir(self.con, self.admin, str(usb))
        self.assertEqual(backup.newest_restorable(self.con).path, auto)
        result = backup.copy_to_usb(self.con, "admin")
        self.assertEqual(result.path.name, auto.name)
        self.assertTrue(vault.opens_with(usb / auto.name, backup.device_dek(self.con)))
        target, where = backup._test_target(self.con)
        self.assertEqual((target.path.name, where), (auto.name, "الفلاشة"))
        self.assertTrue(backup.restore_test(self.con, target.path).ok)

    def test_a_damaged_newest_auto_copy_is_skipped_for_the_newest_one_that_opens(self):
        auto = self._with_auto()
        daily = next(b for b in backup.list_backups() if b.kind == "daily")
        auto.write_bytes(auto.read_bytes()[:40])                           # cut short: header only, no body
        self.assertEqual(backup.newest_restorable(self.con).path, daily.path)

    def test_manual_retention_is_unchanged_by_choosing_among_all_kinds(self):
        self._with_auto()
        for _ in range(7):
            backup.create_backup(self.con, "manual")
        before = sorted(p.name for p in backup.paths.backups_dir().glob("*_manual.mtb"))
        backup.newest_restorable(self.con)
        backup.prune_auto()
        self.assertEqual(sorted(p.name for p in backup.paths.backups_dir().glob("*_manual.mtb")), before)


class CancelAndRestoreTest(AutoBase):
    """A work-time copy never outlives a restore, a logout or a close: it is stopped, waited for, and leaves nothing."""

    def _held_seal(self, inside, release):
        real = vault.seal

        def slow(*args, **kw):
            inside.set()
            release.wait(20)
            return real(*args, **kw)

        return mock.patch.object(backup.vault, "seal", side_effect=slow)

    def test_a_cancel_before_anything_is_published_leaves_no_file_and_no_failure(self):
        self.operate(10)
        stop = threading.Event()
        stop.set()
        self.assertEqual(backup_auto.run_if_due(self.con, "admin", NOW + timedelta(seconds=5), cancel=stop), [])
        self.assertEqual(autos(), [])
        self.assertEqual(settings.get(self.con, backup.AUTO_ERROR, ""), "")
        self.assertEqual([p for p in backup.paths.backups_dir().iterdir() if "snapshot" in p.name or ".part" in p.name], [])

    def test_the_job_stops_at_its_next_safe_point_and_a_late_one_is_reported_not_killed(self):
        from morv.infra.backup_job import AutoBackup
        self.operate(10)
        inside, release = threading.Event(), threading.Event()
        with self._held_seal(inside, release):
            job = AutoBackup("admin")
            job.start()
            self.assertTrue(inside.wait(20))
            self.assertTrue(job.running)
            self.assertFalse(job.stop(0.2))                       # still inside the write: told, not killed
            release.set()
            self.assertTrue(job.wait(20))
        self.assertTrue(job.cancelled)
        self.assertIsNone(job.error)
        self.assertEqual(autos(), [])                              # past the seal it saw the stop and published nothing
        self.assertEqual([p for p in backup.paths.backups_dir().iterdir() if "snapshot" in p.name or ".part" in p.name], [])

    def test_a_real_restore_while_a_copy_runs_loses_nothing_and_leaves_no_connection_to_the_old_data(self):
        from morv.infra.backup_job import AutoBackup
        from morv.infra.db.bootstrap import open_main_db
        db = self.dir / "morv_tires.db"
        daily = next(b for b in backup.list_backups() if b.kind == "daily")
        before = self.con.execute("SELECT count(*) FROM journal_entries").fetchone()[0]
        self.operate(10)
        inside, release = threading.Event(), threading.Event()
        with self._held_seal(inside, release):
            job = AutoBackup("admin")
            job.start()
            self.assertTrue(inside.wait(20))
            job.cancel()
            release.set()
            self.assertTrue(job.wait(20))
        self.con.close()
        if hasattr(os, "listdir") and os.path.isdir("/proc/self/fd"):
            held = []
            for fd in os.listdir("/proc/self/fd"):
                try:
                    held.append(os.readlink(f"/proc/self/fd/{fd}"))
                except OSError:                      # a descriptor closed meanwhile (the listing itself, another thread)
                    continue
            self.assertEqual([h for h in held if h.startswith(str(db))], [])       # nothing still holds the old file
        safety = backup.restore_file(db, daily.path, secret=PW, by=self.admin)
        self.assertIsNotNone(safety)                                               # the 10 operations are kept apart
        self.con = open_main_db(db)
        self.assertEqual(self.con.execute("SELECT count(*) FROM journal_entries").fetchone()[0], before)
        copy = sqlite3.connect(safety) if str(safety).endswith(".db") else None
        if copy is not None:
            self.assertEqual(copy.execute("SELECT count(*) FROM journal_entries").fetchone()[0], before + 10)
            copy.close()
        self.assertEqual(autos(), [])
        self.assertEqual([p for p in backup.paths.backups_dir().iterdir() if "snapshot" in p.name or ".part" in p.name], [])
        self.assertTrue(backup.verify_db_file(db)[0])

    def test_a_connection_that_cannot_open_or_a_status_that_cannot_be_written_reaches_the_caller(self):
        from morv.infra.backup_job import AutoBackup
        with mock.patch("morv.infra.backup_job.open_db", side_effect=sqlite3.OperationalError("unable to open")):
            job = AutoBackup("admin")
            job.start()
            self.assertTrue(job.wait(20))
        self.assertEqual(job.error, backup.failure_reason(sqlite3.OperationalError()))
        self.assertIn("تعذّرت النسخة التلقائية", job.lines[0])
        self.assertFalse(job.cancelled)


class WholeCopyTest(AutoBase):
    """The recorded SHA-256 proves the newest work-time copy is whole, once per file state and not on every look."""

    def _auto(self):
        self.operate(10)
        self.run_at(5)
        (made,) = autos()
        return made

    def test_a_damaged_body_with_the_same_size_and_header_is_found_and_never_shown_as_whole(self):
        made = self._auto()
        self.assertEqual(backup.auto_state(self.con), ("ok", ""))
        raw = bytearray(made.read_bytes())
        raw[len(raw) // 2] ^= 0xFF                                         # one byte inside the body; size and header stay
        made.write_bytes(bytes(raw))
        self.assertEqual(made.stat().st_size, backup.auto_last(self.con)["size"])
        level, text = backup.auto_state(self.con)
        self.assertEqual(level, "danger")
        self.assertIn(made.name, text)
        self.assertEqual(backup.health(self.con)[0], "danger")

    def test_a_flip_that_keeps_even_the_modification_time_is_found_at_the_next_recheck(self):
        made = self._auto()
        self.assertEqual(backup.auto_state(self.con), ("ok", ""))
        stamp = made.stat().st_mtime_ns
        raw = bytearray(made.read_bytes())
        raw[len(raw) // 2] ^= 0xFF
        made.write_bytes(bytes(raw))
        os.utime(made, ns=(stamp, stamp))                                  # silent bit-rot: nothing but the bytes changed
        real = backup.time.monotonic
        with mock.patch.object(backup.time, "monotonic", side_effect=lambda: real() + backup.RECHECK_SECONDS + 1):
            self.assertEqual(backup.auto_state(self.con)[0], "danger")

    def test_the_hash_is_read_once_for_an_unchanged_file_not_on_every_look(self):
        made = self._auto()
        backup._proven.clear()
        with mock.patch.object(backup, "_sha256", wraps=backup._sha256) as hashed:
            for _ in range(5):
                self.assertEqual(backup.auto_state(self.con), ("ok", ""))
        self.assertEqual(hashed.call_count, 1)
        self.assertTrue(made.exists())

    def test_a_copy_that_is_not_the_recorded_one_is_read_whole_with_the_key(self):
        self._auto()
        settings.put(self.con, backup.AUTO_LAST, "")                       # no record: the full read decides
        backup._proven.clear()
        newest = next(b for b in backup.list_backups() if b.kind == backup.AUTO)
        raw = bytearray(newest.path.read_bytes())
        raw[len(raw) // 2] ^= 0xFF
        newest.path.write_bytes(bytes(raw))
        self.assertEqual(backup.auto_state(self.con)[0], "danger")

    def test_a_damaged_newest_copy_is_replaced_by_a_new_one_without_any_new_work(self):
        made = self._auto()
        raw = bytearray(made.read_bytes())
        raw[len(raw) // 2] ^= 0xFF
        made.write_bytes(bytes(raw))
        self.assertEqual(backup_auto.due(self.con, NOW + timedelta(seconds=60)), "time")
        self.run_at(60)
        self.assertEqual(backup.auto_state(self.con), ("ok", ""))


class BackgroundLifecycleTest(AutoBase):
    """A slow or late copy blocks a new session, a second copy and any swap of the data until it has really ended."""

    def _held_seal(self, inside, release):
        real = vault.seal

        def slow(*args, **kw):
            inside.set()
            release.wait(30)
            return real(*args, **kw)

        return mock.patch.object(backup.vault, "seal", side_effect=slow)

    def test_a_slow_copy_outlives_the_wait_and_nothing_is_restored_or_started_beside_it(self):
        from morv.infra import backup_job
        db = self.dir / "morv_tires.db"
        daily = next(b for b in backup.list_backups() if b.kind == "daily")
        self.operate(10)
        inside, release = threading.Event(), threading.Event()
        with self._held_seal(inside, release):
            job = backup_job.AutoBackup("admin")
            job.start()
            self.assertTrue(inside.wait(20))
            self.assertTrue(backup.background_running())
            self.assertFalse(backup_job.stop_all_background(0.2))           # the wait ran out; the copy still lives
            self.assertTrue(backup.background_running())                    # so no new session may start
            with self.assertRaisesRegex(backup.BackupError, backup.COPY_RUNNING):
                backup.restore_file(db, daily.path, secret=PW, by=self.admin)   # and nothing is swapped under it
            with self.assertRaisesRegex(backup.BackupError, backup.AUTO_BUSY):
                backup.create_auto_backup(self.con)                          # nor a second copy
            release.set()
            self.assertTrue(backup_job.stop_all_background(20))             # it reached its safe point and ended
        self.assertFalse(backup.background_running())
        self.assertEqual(autos(), [])                                       # stopped before publishing: no half copy
        self.assertEqual([p for p in backup.paths.backups_dir().iterdir() if "snapshot" in p.name or ".part" in p.name], [])
        self.assertIsNone(job.error)
        self.con.close()
        self.assertIsNotNone(backup.restore_file(db, daily.path, secret=PW, by=self.admin))   # now it may

    def test_logout_then_login_then_restore_after_a_late_copy(self):
        from morv.infra import backup_job
        self.operate(10)
        inside, release = threading.Event(), threading.Event()
        with self._held_seal(inside, release):
            first = backup_job.AutoBackup("admin")
            first.start()
            self.assertTrue(inside.wait(20))
            self.assertFalse(backup_job.stop_all_background(0.1))           # logout's wait timed out
            self.assertTrue(backup.background_running())                    # the login gate keeps closed
            threading.Timer(0.3, release.set).start()
            self.assertTrue(backup.wait_background(20))                     # the gate's polling sees it end
        self.assertFalse(backup.background_running())
        second = backup_job.AutoBackup("admin")                             # the new session may now start its own
        second.start()
        self.assertTrue(second.wait(30))
        self.assertTrue(second.stop(1))
        self.assertIsNone(second.error)

    def test_the_closing_backup_thread_is_held_by_the_same_gate(self):
        from morv.infra import backup_job
        inside, release = threading.Event(), threading.Event()

        def slow(*args, **kw):
            inside.set()
            release.wait(20)
            return []

        with mock.patch.object(backup, "run_scheduled", side_effect=slow):
            closing = backup_job.ClosingBackup("admin", limit=0.2)
            closing.start()
            self.assertTrue(inside.wait(20))
            self.assertTrue(backup.background_running())                   # no session or swap beside it
            release.set()
            self.assertTrue(backup.wait_background(20))
        self.assertFalse(backup.background_running())

    def test_a_check_that_cannot_read_just_now_is_not_remembered_as_damage(self):
        self.operate(10)
        self.run_at(5)
        (made,) = autos()
        backup._proven.clear()
        with mock.patch.object(backup, "_sha256", side_effect=PermissionError("locked")):
            self.assertEqual(backup.auto_state(self.con)[0], "danger")      # not shown as healthy this time
        self.assertEqual(backup.auto_state(self.con), ("ok", ""))           # but the next look reads it again
        self.assertTrue(made.exists())


class BackupReviewTest(AutoBase):
    def flash(self):
        folder = self.dir / "usb"
        folder.mkdir()
        backup.set_usb_dir(self.con, self.admin, str(folder))
        return folder

    def test_a_missing_device_key_cannot_publish_an_unverified_copy(self):
        usb = self.flash()
        self.operate(10)
        self.run_at(5)
        made, = autos()
        with made.open("r+b") as stream:
            stream.truncate(made.stat().st_size - 100)
        with mock.patch.object(backup, "device_dek", return_value=None):
            self.assertIsNone(backup.newest_restorable(self.con))
            with self.assertRaisesRegex(backup.BackupError, "مفتاح الجهاز"):
                backup.copy_to_usb(self.con)
        self.assertFalse(list(usb.glob("*.mtb")))
        self.assertFalse(settings.get(self.con, "backup.last_usb_at", ""))

    def test_copying_old_content_today_does_not_renew_its_age(self):
        self.flash()
        old = datetime.now() - timedelta(days=40)
        daily = backup.list_backups()[0].path
        daily.rename(daily.with_name(old.strftime("morv_tires_%Y%m%d_%H%M%S_%f_daily.mtb")))
        self.operate(10)
        self.run_at(5)
        autos()[0].write_bytes(b"broken")
        with mock.patch.object(backup, "same_drive_as_data", return_value=False):
            result = backup.copy_to_usb(self.con)
            self.assertTrue(result.ok)
            self.assertEqual(backup.off_device_state(self.con)[0], "danger")
            self.assertIn(old.strftime("%Y-%m-%d"), result.detail)
            self.assertIn("أقدم", result.detail)
            self.assertTrue(settings.get(self.con, "backup.last_usb_at").startswith(datetime.now().date().isoformat()))

    def test_unreadable_listing_is_not_an_empty_healthy_folder(self):
        self.operate(10)
        self.run_at(5)
        with mock.patch.object(Path, "iterdir", side_effect=PermissionError("offline")):
            self.assertEqual(backup.auto_state(self.con)[0], "danger")
            self.assertEqual(backup.health(self.con)[0], "danger")

    def test_verified_manual_copy_clears_failure_but_plain_copy_does_not(self):
        self.operate(10)
        with mock.patch.object(backup, "_write_backup", side_effect=OSError("full")):
            self.run_at(5)
        backup.create_backup(self.con, "manual", plain=True)
        self.assertTrue(settings.get(self.con, backup.AUTO_ERROR))
        backup.create_backup(self.con, "manual")
        self.assertFalse(settings.get(self.con, backup.AUTO_ERROR))
        self.assertFalse(settings.get(self.con, backup.AUTO_ERROR_AT))
        self.assertEqual(self.run_at(3600), [])


def fake_auto(at: datetime, tag: int) -> Path:
    path = backup.paths.backups_dir() / f"morv_tires_{at:%Y%m%d_%H%M%S}_{tag:06d}_auto.mtb"
    path.write_bytes(b"x")
    return path


class FailureTextTest(AutoBase):
    def test_the_stored_and_shown_reason_has_no_exception_text_or_path(self):
        self.operate(10)
        error = PermissionError(13, "Permission denied", r"C:\Users\Fake\AppData\backups\x.part")
        with mock.patch.object(backup, "_write_backup", side_effect=error):
            lines = self.run_at(5)
        shown = " ".join([*lines, backup.health(self.con)[1], *backup.auto_summary(self.con)])
        for raw in ("Errno", "Permission denied", "Users", ".part"):
            self.assertNotIn(raw, shown)
        self.assertIn("لا توجد صلاحية", settings.get(self.con, backup.AUTO_ERROR, ""))
        self.assertNotIn("فشلت النسخة التلقائية: فشلت", shown)
        self.assertEqual(shown.count("فشلت النسخة التلقائية"), 1)               # only the log line carries the prefix

    def test_each_kind_of_failure_has_a_plain_arabic_reason(self):
        for error in (PermissionError("p"), OSError("o"), sqlite3.OperationalError("locked"), ValueError("v")):
            with self.subTest(type(error).__name__):
                self.assertNotRegex(backup.failure_reason(error), "[A-Za-z]")
        self.assertEqual(backup.failure_reason(OSError(28, "full")), backup.LOW_SPACE)
        self.assertEqual(backup.failure_reason(backup.BackupError("سبب")), "سبب")


class PublicationOrderTest(AutoBase):
    def test_copies_stamped_by_a_clock_that_ran_ahead_go_before_newer_ones(self):
        now = datetime.now().replace(microsecond=0)
        # Eight copies stamped by a fast clock (their time has since passed), then three after it was corrected
        stale = [fake_auto(now - timedelta(minutes=10 - i), i) for i in range(8)]
        for path in stale:
            backup._remember_order(path)
        newer = [fake_auto(now - timedelta(hours=2) + timedelta(minutes=i), 100 + i) for i in range(3)]
        for path in newer:
            backup._remember_order(path)
        backup.prune_auto()                    # alone: the daily prune must not be what hides a wrong order here
        self.assertEqual(set(autos()), set(stale[3:]) | set(newer))
        backup.prune()
        self.assertEqual(set(autos()), set(stale[3:]) | set(newer))

    def test_an_unreadable_list_neither_deletes_a_copy_nor_rewrites_the_list(self):
        now = datetime.now().replace(microsecond=0)
        made = [fake_auto(now - timedelta(minutes=20 - i), i) for i in range(10)]
        for path in made:
            backup._remember_order(path)
        listed = backup._auto_order(made[0].parent)
        self.operate(10)
        real = Path.read_text

        def held(path, *args, **kwargs):
            if path.name == backup._AUTO_ORDER:
                raise PermissionError("held")
            return real(path, *args, **kwargs)

        with mock.patch.object(Path, "read_text", held):
            lines = self.run_at(5)
            self.assertEqual(backup.prune_auto(), [])
            backup.prune()
        self.assertIn("لا توجد صلاحية", lines[0])
        self.assertEqual(set(autos()), set(made))
        self.assertEqual(backup._auto_order(made[0].parent), listed)

    def test_the_status_judges_the_last_published_copy_not_the_latest_stamp(self):
        self.operate(10)
        self.run_at(5)
        (last,) = autos()
        junk = fake_auto(datetime.now(), 999999)           # not a real copy, with the later name
        order = backup.paths.backups_dir() / backup._AUTO_ORDER
        order.write_text(f'["{junk.name}", "{last.name}"]', encoding="utf-8")
        self.assertEqual(backup.auto_state(self.con), ("ok", ""))

    def test_a_real_copy_is_entered_last_in_the_order(self):
        self.operate(10)
        self.run_at(5)
        self.assertEqual(backup._auto_order(backup.paths.backups_dir())[-1], autos()[0].name)

    def test_a_copy_is_listed_before_it_appears_so_no_prune_or_crash_meets_it_unlisted(self):
        folder, real, seen = backup.paths.backups_dir(), Path.replace, []

        def spy(source, target):
            if str(target).endswith("_auto.mtb"):
                seen.append(Path(target).name in backup._auto_order(folder))
            return real(source, target)

        self.operate(10)
        with mock.patch.object(Path, "replace", spy):
            self.run_at(5)
        self.assertEqual(seen, [True])

    def test_a_copy_that_cannot_be_listed_is_not_published_and_nothing_is_removed(self):
        old = fake_auto(datetime.now().replace(microsecond=0) - timedelta(minutes=2), 1)
        backup._remember_order(old)
        self.operate(10)
        with mock.patch.object(backup, "_remember_order", side_effect=PermissionError("held")):
            lines = self.run_at(5)
        self.assertEqual(autos(), [old])
        self.assertIn("لا توجد صلاحية", lines[0])

    def test_deleting_the_last_copy_is_reported_even_beside_an_older_one_with_a_later_stamp(self):
        self.operate(10)
        self.run_at(5)
        (last,) = autos()
        older = fake_auto(datetime.now(), 999999)          # its name sorts after the last copy's
        order = backup.paths.backups_dir() / backup._AUTO_ORDER
        order.write_text(f'["{older.name}", "{last.name}"]', encoding="utf-8")   # yet it was published first
        last.unlink()
        level, text = backup.auto_state(self.con)
        self.assertEqual(level, "danger")
        self.assertIn("مفقودة", text)

    def test_a_snapshot_that_fails_its_check_shows_no_database_wording(self):
        self.operate(10)
        with mock.patch.object(backup, "verify_db_file", return_value=(False, "file is not a database")):
            lines = self.run_at(5)
        self.assertNotIn("database", lines[0])
        self.assertIn("فحص السلامة", lines[0])


class GuardTest(AutoBase):
    def test_a_read_only_license_takes_no_automatic_copy(self):
        with mock.patch.object(backup, "license_readonly", return_value=True):
            with self.assertRaisesRegex(backup.BackupError, "القراءة فقط"):
                backup.create_auto_backup(self.con)
        self.assertEqual(autos(), [])

    def test_the_automatic_run_itself_keeps_eight_work_time_copies(self):
        now = datetime.now().replace(microsecond=0)
        for i in range(8):
            fake_auto(now - timedelta(hours=8 - i), i)
        self.operate(10)
        lines = self.run_at(5)
        self.assertEqual(len(autos()), 8)
        self.assertIn("حُذفت", " ".join(lines))
