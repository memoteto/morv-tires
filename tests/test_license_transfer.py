"""Test offline request and license files with independent owner and client state."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from morv.core.licensing import LicenseError
from morv.infra import license_transfer as transfer
from morv.infra.license_gate import LicenseGate
from morv.infra.license_state import LicenseStore
from tests.qt_app import get_app, own_widget, require_qt
from tools.license_manager_store import OwnerHistory

PASSWORD = "Fake-Owner-Password-123"
DEVICE = "d" * 64
OTHER = "e" * 64
START = 1760000000
DAY = 86400


class OfflineTransferTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.owner = OwnerHistory(self.root / "owner")
        self.public = self.owner.generate_key(PASSWORD)
        self.clock = [START, 0]

    def gate(self, device=DEVICE, name="client"):
        return LicenseGate(LicenseStore(self.public, device, self.root / name / "activation.json",
                                        wall_clock=lambda: self.clock[0], monotonic_clock=lambda: self.clock[1]))

    def test_offline_exchange_expiry_and_permanent_renewal(self):
        request = transfer.write_device(self.root / "request", DEVICE)
        self.assertEqual(request.suffix, transfer.DEVICE_SUFFIX)
        record = self.owner.issue(PASSWORD, "Fake", "", transfer.read_device(request), 1, now=START)
        file = transfer.write_license(self.root / "trial", record.token)
        self.assertEqual(file.read_text(encoding="ascii").strip(), record.token)
        self.assertNotIn(PASSWORD.encode(), file.read_bytes())
        gate = self.gate()
        self.assertEqual(gate.activate(transfer.read_license(file)).state, "active")
        self.assertTrue(self.gate().can_write())
        with self.assertRaises(LicenseError):
            self.gate(OTHER, "other").activate(transfer.read_license(file))
        self.assertFalse((self.root / "other" / "activation.json").exists())
        self.clock[:] = [START + DAY, DAY * 1_000_000_000]
        self.assertFalse(gate.can_write())
        with self.assertRaises(LicenseError):
            gate.activate(transfer.read_license(file))
        permanent = self.owner.issue(PASSWORD, "Fake", "", DEVICE, None, now=self.clock[0])
        renewal = transfer.write_license(self.root / "renewal", permanent.token)
        self.assertEqual(gate.activate(transfer.read_license(renewal)).license.kind, "permanent")
        self.assertTrue(self.gate().can_write())
        state = self.root / "client" / "activation.json"
        before = state.read_bytes()
        tampered = self.root / "tampered.morvlicense"
        prefix, body, sig = permanent.token.split(".")
        tampered.write_text(".".join((prefix, body, ("A" if sig[0] != "A" else "B") + sig[1:])), encoding="ascii")
        with self.assertRaises(LicenseError):
            gate.activate(transfer.read_license(tampered))
        self.assertEqual(state.read_bytes(), before)

    def test_malformed_large_wrong_type_and_existing_files(self):
        path = transfer.write_device(self.root / "request", DEVICE)
        before = path.read_bytes()
        with self.assertRaises(LicenseError):
            transfer.write_device(path, OTHER)
        self.assertEqual(path.read_bytes(), before)
        with self.assertRaises(LicenseError):
            transfer.read_license(path)
        with self.assertRaises(LicenseError):
            transfer.write_device(self.root / "invalid.txt", DEVICE)
        for data in (b"x" * 5000, b"\xff", b"a" * 63, b"a" * 64 + b"\n\n", b"A" * 64):
            invalid = self.root / "invalid.morvdevice"
            invalid.write_bytes(data)
            with self.assertRaises(LicenseError):
                transfer.read_device(invalid)
        crlf = self.root / "windows.morvdevice"
        crlf.write_bytes(DEVICE.encode() + b"\r\n")
        self.assertEqual(transfer.read_device(crlf), DEVICE)
        with self.assertRaises(LicenseError):
            transfer.write_license(self.root / "invalid", "not-a-token")


@require_qt()
class OfflineTransferUITest(unittest.TestCase):
    def test_real_dialog_actions_and_signed_file_exchange(self):
        from PySide6.QtWidgets import QDialog

        from morv.ui.license_dialog import LicenseDialog
        from tools.license_manager import IssueDialog, LicenseManager

        get_app()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        owner = OwnerHistory(root / "owner")
        public = owner.generate_key(PASSWORD)
        import time
        now = int(time.time())
        gate = LicenseGate(LicenseStore(public, DEVICE, root / "client" / "activation.json",
                                        wall_clock=lambda: now, monotonic_clock=lambda: 0))
        request = root / "request.morvdevice"
        license_file = root / "license.morvlicense"
        client = own_widget(self, LicenseDialog(gate))
        with patch("morv.ui.license_dialog.QFileDialog.getSaveFileName", return_value=(str(request), "")):
            client.export_device_button.click()
        self.assertEqual(transfer.read_device(request), DEVICE)
        manager = own_widget(self, LicenseManager(owner))
        issue = own_widget(self, IssueDialog(owner, manager))
        with patch("tools.license_manager.QFileDialog.getOpenFileName", return_value=(str(request), "")):
            issue.import_device_button.click()
        self.assertEqual(issue.device.text(), DEVICE)
        issue.customer.setText("Fake")
        issue.password.setText(PASSWORD)
        with patch("tools.license_manager_store.time.time", return_value=now):
            issue.submit()
        self.assertEqual(issue.result(), QDialog.DialogCode.Accepted)
        manager.refresh()
        manager._select_token(issue.record.token)
        self.assertTrue(manager.export_button.isEnabled())
        with patch("tools.license_manager.QFileDialog.getSaveFileName", return_value=(str(license_file), "")):
            manager.export_button.click()
        self.assertEqual(transfer.read_license(license_file), issue.record.token)
        with patch("morv.ui.license_dialog.QFileDialog.getOpenFileName", return_value=("", "")):
            client.import_license_button.click()
        self.assertFalse(gate.can_write())
        wrong = root / "wrong.morvlicense"
        transfer.write_license(wrong, owner.issue(PASSWORD, "Other", "", OTHER, 7, now=now).token)
        with patch("morv.ui.license_dialog.QFileDialog.getOpenFileName", return_value=(str(wrong), "")):
            client.import_license_button.click()
        self.assertFalse(gate.can_write())
        self.assertFalse((root / "client" / "activation.json").exists())
        with patch("morv.ui.license_dialog.QFileDialog.getOpenFileName", return_value=(str(license_file), "")):
            client.import_license_button.click()
        self.assertEqual(client.result(), QDialog.DialogCode.Accepted)
        self.assertTrue(gate.can_write())
