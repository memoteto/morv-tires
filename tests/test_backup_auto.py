"""Work-time backup: when it is due, one at a time, honest failures, retention, and a real restore."""
import sqlite3
import threading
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

    def test_the_first_look_only_records_where_the_books_stand(self):
        self.operate(20)
        settings.put(self.con, backup.AUTO_MARK, "")
        self.assertEqual(backup_auto.due(self.con, NOW), "baseline")
        self.assertEqual(self.run_at(10), [])
        self.assertEqual(autos(), [])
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
                          "stock_movements", "journal_entries"):
                self.assertGreater(copy.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0, table)
            self.assertEqual(copy.execute("SELECT coalesce(sum(debit) - sum(credit), 0) FROM journal_lines").fetchone()[0], 0)
        finally:
            copy.close()
