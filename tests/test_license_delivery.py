"""Test owner issuance, activation dialogs, isolated samples and installer release admission."""
import os
import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

from morv.core import security
from morv.core.licensing import LicenseError, verify_token
from morv.infra import inventory, license_state, paths, setup, trial_examples
from morv.infra.db.bootstrap import open_main_db
from morv.infra.license_gate import LicenseGate
from tests import test_license_state
from tests.qt_app import get_app, own_widget, require_qt
from tests.test_licensing import DAY, DEVICE, START
from tools import build_installer, license_owner


class OwnerIssuanceTest(unittest.TestCase):
    def test_encrypted_key_roundtrip_and_trial_permanent_tokens(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "owner.pem"
            password = "Only-A-Fake-Passphrase"
            public = license_owner.generate_key(path, password)
            self.assertTrue(path.read_bytes().startswith(b"-----BEGIN ENCRYPTED PRIVATE KEY-----"))
            before = path.read_bytes()
            with self.assertRaises(FileExistsError):
                license_owner.generate_key(path, password)
            self.assertEqual(path.read_bytes(), before)
            with self.assertRaises(ValueError):
                license_owner.load_key(path, "Wrong-Password-123")
            key = license_owner.load_key(path, password)
            self.assertEqual(public, key.public_key().public_bytes_raw())
            trial = license_owner.issue_token(key, DEVICE, starts_at=START, days=17)
            decoded = verify_token(trial, public, DEVICE)
            self.assertEqual(decoded.expires_at, START + 17 * DAY)
            self.assertEqual(decoded.state_at(START + 17 * DAY), "expired")
            permanent = license_owner.issue_token(key, DEVICE, starts_at=START, days=None)
            self.assertEqual(verify_token(permanent, public, DEVICE).kind, "permanent")
            self.assertNotEqual(decoded.id, verify_token(permanent, public, DEVICE).id)
            with self.assertRaises(LicenseError):
                verify_token(trial, public, "f" * 64)
            for days in (0, -1, True):
                with self.assertRaises(ValueError):
                    license_owner.issue_token(key, DEVICE, starts_at=START, days=days)
            with self.assertRaises(ValueError):
                license_owner.issue_token(key, "invalid", starts_at=START, days=1)

    def test_refuses_private_key_inside_repository(self):
        with self.assertRaises(ValueError):
            license_owner.generate_key(license_owner.ROOT / "must-not-exist.pem", "Fake-Password-123")


class InstallerAdmissionTest(unittest.TestCase):
    def test_build_marker_and_owner_key_are_required(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            package = root / "dist" / "MorvTires"
            package.mkdir(parents=True)
            mode = package / "BUILD_MODE.txt"
            mode.write_text("development - not for distribution", encoding="utf-8")
            with self.assertRaises(ValueError):
                build_installer.command("ISCC", test=True, root=root)
            mode.write_text("commercial", encoding="utf-8")
            key = "ab" * 32
            (package / "PUBLIC_KEY.txt").write_text(key, encoding="ascii")
            self.assertNotIn("/DReleaseBuild", build_installer.command("ISCC", test=True, root=root))
            with self.assertRaises(ValueError):
                build_installer.command("ISCC", test=False, owner_public_key="cd" * 32, root=root)
            self.assertIn("/DReleaseBuild",
                          build_installer.command("ISCC", test=False, owner_public_key=key, root=root))


class TrialShopTest(unittest.TestCase):
    def test_samples_only_in_the_licensed_dedicated_shop(self):
        clock = test_license_state.LicenseStateTest()
        clock.setUp()
        self.addCleanup(clock.doCleanups)
        gate = LicenseGate(clock.store)
        gate.activate(clock.token(days=1))
        with patch.object(license_state, "state_path", return_value=clock.path):
            demo = license_state.trial_data_dir()
            normal = clock.path.parent / "normal-shop"
            with patch.dict(os.environ, {"MORV_DATA_DIR": str(normal)}), closing(open_main_db()) as con:
                before = list(con.iterdump())
                with self.assertRaises(ValueError):
                    trial_examples.seed(con, None)
                self.assertEqual(list(con.iterdump()), before)
            with patch.dict(os.environ, {"MORV_DATA_DIR": str(demo)}):
                with closing(open_main_db(license_gate=gate)) as con:
                    admin = setup.run_first_setup(
                        con, shop_name="محل تجريبي", shop_phone="01000000000", shop_address="",
                        admin_username="trialadmin", admin_name="مدير تجريبي", admin_password="TrialAdmin123",
                        backup_password="TrialBackup12345", recovery_key=security.new_recovery_key())
                    trial_examples.seed(con, admin)
                    self.assertEqual(con.execute("SELECT count(*) FROM purchase_invoices").fetchone()[0], 1)
                    self.assertEqual(con.execute("SELECT count(*) FROM sales").fetchone()[0], 1)
                    self.assertEqual(con.execute("SELECT sum(qty_on_hand) FROM stock_lots").fetchone()[0], 10)
                    self.assertEqual(inventory.reconcile(con), [])
                    self.assertEqual(con.execute("SELECT sum(debit-credit) FROM journal_lines").fetchone()[0], 0)
                    seeded = list(con.iterdump())
                    with self.assertRaises(ValueError):
                        trial_examples.seed(con, admin)
                    self.assertEqual(list(con.iterdump()), seeded)
                    from morv.ui.session import Session
                    session = Session(con, admin, license_gate=gate, trial_demo=True)
                    self.assertFalse(session.can("backup.restore"))
                    self.assertFalse(session.can("whatsapp.communicate"))
                    self.assertFalse(session.can("email.communicate"))
            with patch.dict(os.environ, {"MORV_DATA_DIR": str(normal)}), closing(open_main_db()) as con:
                self.assertEqual(list(con.iterdump()), before)

    def test_commercial_demo_entry_overrides_and_restores_data_folder(self):
        from morv.app import main as app_main

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            gate = object()

            @contextmanager
            def owned(key, *, wait):
                yield gate

            def launched(argv, *, license_gate):
                self.assertEqual(argv, ["morv", "--selfcheck"])
                self.assertIs(license_gate, gate)
                self.assertEqual(paths.data_dir(), root / "trial-shop")
                return 0

            normal = root / "normal"
            with patch.dict(os.environ, {"MORV_DATA_DIR": str(normal)}), patch.object(
                    license_state, "state_path", return_value=root / "activation.json"), patch(
                    "morv.infra.license_gate.owned_gate", side_effect=owned), patch.object(
                    app_main, "main", side_effect=launched):
                self.assertEqual(app_main.commercial_main(bytes(32), ["morv", "--trial-demo", "--selfcheck"]), 0)
                self.assertEqual(os.environ["MORV_DATA_DIR"], str(normal))
                self.assertFalse(normal.exists())


@require_qt()
class ActivationDialogTest(unittest.TestCase):
    def test_real_signed_activation_wrong_device_and_permanent_renewal(self):
        from PySide6.QtWidgets import QDialog

        from morv.ui.license_dialog import LicenseDialog, license_summary

        get_app()
        clock = test_license_state.LicenseStateTest()
        clock.setUp()
        self.addCleanup(clock.doCleanups)
        gate = LicenseGate(clock.store)
        dlg = own_widget(self, LicenseDialog(gate))
        self.assertEqual(dlg.device.text(), DEVICE)
        dlg.code.setText(clock.token(device="f" * 64))
        dlg.activate()
        self.assertFalse(clock.path.exists())
        dlg.code.setText(clock.token(days=7))
        dlg.activate()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)
        self.assertIn("7", license_summary(gate))
        clock.wall = START + 7 * DAY
        clock.tick = 7 * DAY * 1_000_000_000
        self.assertIn("انتهت التجربة", license_summary(gate))
        readonly = own_widget(self, LicenseDialog(gate, allow_continue=True))
        readonly.read_only()
        self.assertTrue(readonly.continue_readonly)
        self.assertFalse(gate.can_write())
        renewal = own_widget(self, LicenseDialog(gate))
        renewal.code.setText(clock.token(permanent=True, start=clock.wall))
        renewal.activate()
        self.assertEqual(renewal.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(license_summary(gate), "ترخيص دائم")
