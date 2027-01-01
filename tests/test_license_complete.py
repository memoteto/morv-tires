"""Exercise authenticated expired access, backup and the mandatory commercial launcher."""
import sqlite3
import unittest
from contextlib import closing, contextmanager
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from morv.core import security
from morv.core.licensing import LicenseError
from morv.core.sales_rules import Payment
from morv.infra import backup, inventory, settings, users, vault
from morv.infra.db.connection import bind_live_license, open_db
from morv.infra.license_gate import LicenseGate
from morv.infra.sales import SaleLineIn
from morv.ui.session import Session
from tests import test_license_state, test_sales
from tests.qt_app import get_app, own_widget, require_qt
from tests.test_licensing import DAY, START


class _ExpiredFixture:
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
        backup.setup_encryption(self.shop.con, "Backup-Test-2026", self.recovery)
        self.forced = users.create_user(self.shop.con, self.shop.admin, "forced", "موظف وهمي",
                                        "TempPass12345", "cashier", must_change_pw=True)
        self.shop.con.close()
        bound = bind_live_license(self.path, self.gate)
        bound.__enter__()
        self.addCleanup(bound.__exit__, None, None, None)
        self.shop.con = open_db(self.path)
        self.con = self.shop.con
        self.shop.post([SaleLineIn(self.shop.tire, 1, 200000)], [Payment("cash", 200000, received=200000)])
        self.clock.wall = START + DAY
        self.clock.tick = DAY * 1_000_000_000


class ExpiredAccessTest(_ExpiredFixture, unittest.TestCase):
    def test_expired_login_preserves_lockout_audit_and_own_password(self):
        name = self.shop.admin.username
        for _ in range(security.MAX_LOGIN_FAILURES):
            with self.assertRaises(users.AuthError):
                users.login(self.con, name, "invalid-password")
        with self.assertRaises(users.AuthError):
            users.login(self.con, name, "Admin12345")
        with patch.object(users, "_now", return_value=users._now() + timedelta(minutes=security.LOCK_MINUTES + 1)):
            actor = users.login(self.con, name, "Admin12345")
        users.change_own_password(self.con, actor, "Admin12345", "NewAdmin12345")
        self.assertEqual(users.login(self.con, name, "NewAdmin12345").id, actor.id)
        self.assertEqual(self.con.execute("SELECT count(*) FROM audit_log WHERE action='login.failed'").fetchone()[0],
                         security.MAX_LOGIN_FAILURES)
        forced = users.login(self.con, self.forced.username, "TempPass12345")
        self.assertTrue(forced.must_change_pw)
        users.change_own_password(self.con, forced, "TempPass12345", "ChangedPass12345")
        self.assertFalse(users.login(self.con, forced.username, "ChangedPass12345").must_change_pw)
        with self.assertRaises(sqlite3.DatabaseError):
            users.set_password(self.con, actor, self.shop.cashier.id, "Unauthorized12345")
        with self.assertRaises(sqlite3.DatabaseError):
            users.set_role(self.con, actor, self.shop.cashier.id, "manager")
        self.assertEqual(users.get_user(self.con, self.shop.cashier.id).role, "cashier")

    def test_existing_read_permissions_survive_but_writes_remain_denied(self):
        actor = users.login(self.con, self.shop.admin.username, "Admin12345")
        session = Session(self.con, actor, license_gate=self.gate)
        self.assertTrue(session.readonly)
        self.assertTrue(session.can("reports.view"))
        self.assertTrue(session.can_read("sales.post"))
        self.assertFalse(session.can("sales.post"))
        self.assertFalse(session.can("backup.restore"))
        cashier = Session(self.con, self.shop.cashier, license_gate=self.gate)
        self.assertFalse(cashier.can("reports.view"))
        self.assertTrue(cashier.can_read("sales.post"))
        self.assertFalse(cashier.can("sales.post"))
        before = list(self.con.iterdump())
        with closing(open_db(self.path)) as worker:
            with self.assertRaises(sqlite3.DatabaseError):
                worker.execute("UPDATE items SET price_retail=0")
            self.assertTrue(worker.execute("SELECT count(*) FROM sales").fetchone()[0])
        with self.assertRaises(LicenseError):
            open_db(self.path, license_gate=LicenseGate(self.clock.new_store()))
        with self.assertRaises(sqlite3.DatabaseError):
            self.shop.post([SaleLineIn(self.shop.tire, 1, 200000)], [Payment("cash", 200000, received=200000)])
        self.assertEqual(list(self.con.iterdump()), before)
        self.assertEqual(inventory.reconcile(self.con), [])
        self.assertEqual(self.con.execute("SELECT sum(debit-credit) FROM journal_lines").fetchone()[0], 0)
        settings.put_preference(self.con, "ui.theme", "dark", by=self.shop.admin)
        self.assertEqual(self.con.execute("SELECT detail FROM audit_log WHERE action='ui.preference'").fetchall(),
                         [("ui.theme - → dark",)])
        with self.assertRaises(ValueError):
            settings.put_preference(self.con, "tax.enabled", "0")
        with self.assertRaises(sqlite3.DatabaseError):
            settings.put(self.con, "tax.enabled", "0")

    def test_expired_backup_and_restore_refusal_with_implicit_gate(self):
        before = self.shop.counts()
        result = backup.create_backup(self.con, username=self.shop.admin.username)
        self.assertTrue(result.ok and result.path.suffix == vault.EXT)
        self.assertTrue(settings.get(self.con, "backup.last_ok_at"))
        self.assertTrue(backup.restore_test(self.con, result.path).ok)
        self.assertTrue(backup.backup_with_secret(self.con, self.recovery).ok)
        with self.assertRaises(backup.BackupError):
            backup.restore_file(self.path, result.path, secret="Backup-Test-2026")
        with self.assertRaises(backup.BackupError):
            backup.create_backup(self.con, plain=True)
        with self.assertRaises(backup.BackupError):
            backup.change_backup_password(self.con, self.recovery, "AnotherBackup123")
        self.assertEqual(self.shop.counts(), before)
        self.assertEqual(inventory.reconcile(self.con), [])
        self.gate.activate(self.clock.token(permanent=True, start=self.clock.wall))
        self.shop.post([SaleLineIn(self.shop.tire, 1, 200000)], [Payment("cash", 200000, received=200000)])
        self.assertEqual(self.shop.counts()[0], before[0] + 1)


@require_qt()
class ExpiredUiTest(_ExpiredFixture, unittest.TestCase):
    def test_login_sales_reports_and_backup_use_existing_widgets(self):
        from morv.ui.login import LoginDialog
        from morv.ui.reports_page import ReportsPage
        from morv.ui.sales_page import SalesPage
        from morv.ui.settings_page import BackupTab

        get_app()
        login = own_widget(self, LoginDialog(self.con))
        login.combo.setCurrentIndex(login.combo.findData(self.shop.admin.id))
        login.password.edit.setText("Admin12345")
        login.try_login()
        self.assertEqual(login.user.id, self.shop.admin.id)
        session = Session(self.con, login.user, license_gate=self.gate)
        sales = own_widget(self, SalesPage(session))
        self.assertTrue(sales.can_view())
        self.assertFalse(sales.can_return())
        self.assertEqual(sales.model.rowCount(), 1)
        sales.show_preview_id(sales.model.rows[0][0])
        self.assertFalse(sales.preview.isHidden())
        reports = own_widget(self, ReportsPage(session))
        reports.report_combo.setCurrentIndex(reports.report_combo.findData("trial"))
        self.assertEqual(reports.table.key, "trial")
        pdf = self.shop.dir / "expired-report.pdf"
        reports.export_pdf_to(str(pdf))
        self.assertTrue(pdf.read_bytes().startswith(b"%PDF"))
        tab = own_widget(self, BackupTab(session))
        self.assertTrue(tab.restore_btn.isHidden())
        tab.backup_now()
        self.assertTrue(backup.list_backups()[0].encrypted)
        self.assertEqual(inventory.reconcile(self.con), [])


class CommercialLauncherTest(unittest.TestCase):
    def test_launcher_requires_pinned_key_and_keeps_owned_gate(self):
        from morv.app import main as app_main

        gate = object()
        calls = []

        @contextmanager
        def owned(key, *, wait):
            calls.append((key, wait))
            yield gate

        key = bytes(range(32))
        with patch("morv.infra.license_gate.owned_gate", side_effect=owned), patch.object(
                app_main, "main", return_value=0) as launched:
            self.assertEqual(app_main.commercial_main(key, ["morv"]), 0)
            launched.assert_called_once_with(["morv"], license_gate=gate)
        self.assertEqual(calls, [(key, 4.0)])
        with patch.object(app_main, "_startup_error", return_value=1), patch.object(app_main, "main") as launched:
            self.assertEqual(app_main.commercial_main(b"", ["morv"]), 1)
            launched.assert_not_called()

    def test_commercial_startup_opens_existing_expired_shop_and_denies_new_shop(self):
        from morv.app import main as app_main
        from morv.infra.db.connection import connection_gate

        clock = test_license_state.LicenseStateTest()
        clock.setUp()
        self.addCleanup(clock.doCleanups)
        gate = LicenseGate(clock.store)
        gate.activate(clock.token(days=1))
        shop = test_sales.SalesTest()
        shop.setUp()
        self.addCleanup(shop.tearDown)
        path = shop.dir / "s.db"
        clock.wall = START + DAY
        clock.tick = DAY * 1_000_000_000

        @contextmanager
        def owned(key, *, wait):
            self.assertEqual(key, clock.key)
            yield gate

        def inspect_shop(argv, con, paths):
            self.assertIs(connection_gate(con), gate)
            self.assertEqual(users.login(con, "admin", "Admin12345").id, shop.admin.id)
            with self.assertRaises(sqlite3.DatabaseError):
                settings.put(con, "tax.enabled", "0")
            with closing(open_db(path)) as worker:
                self.assertIs(connection_gate(worker), gate)
                with self.assertRaises(sqlite3.DatabaseError):
                    worker.execute("UPDATE items SET price_retail=0")
            self.assertEqual(inventory.reconcile(con), [])
            return 0

        with patch("morv.infra.license_gate.owned_gate", side_effect=owned), patch(
                "morv.infra.instance_lock.acquire", return_value=True), patch(
                "morv.infra.logs.setup_logging"), patch(
                "morv.infra.whatsapp_attachments.cleanup_abandoned_pdfs", return_value=0), patch(
                "morv.infra.paths.db_path", return_value=path), patch.object(
                app_main, "_selfcheck", side_effect=inspect_shop) as checked:
            self.assertEqual(app_main.commercial_main(clock.key, ["morv", "--selfcheck"]), 0)
            checked.assert_called_once()

        missing = shop.dir / "new.db"
        with patch("morv.infra.license_gate.owned_gate", side_effect=owned), patch(
                "morv.infra.instance_lock.acquire", return_value=True), patch(
                "morv.infra.logs.setup_logging"), patch(
                "morv.infra.whatsapp_attachments.cleanup_abandoned_pdfs", return_value=0), patch(
                "morv.infra.paths.db_path", return_value=missing), patch.object(
                app_main, "_activation_prompt", return_value=(None, False)) as denied:
            self.assertEqual(app_main.commercial_main(clock.key, ["morv"]), 0)
            denied.assert_called_once_with(["morv"], gate, False)
            self.assertFalse(missing.exists())

    def test_build_pins_only_the_public_key(self):
        import tempfile
        from tools.build_exe import _commercial_entry

        with tempfile.TemporaryDirectory() as folder:
            key = bytes(range(32)).hex()
            entry = _commercial_entry(Path(folder), key)
            source = entry.read_text(encoding="utf-8")
            compile(source, str(entry), "exec")
            self.assertIn(key, source)
            self.assertIn("commercial_main", source)
            with self.assertRaises(ValueError):
                _commercial_entry(Path(folder), "00")
