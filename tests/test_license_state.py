"""Check device identity, independent license storage and offline clock checks."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from morv import APP_ID
from morv.core.licensing import LicenseError
from morv.infra import license_state
from tests.test_licensing import DAY, DEVICE, START, encode


class DeviceIdentityTest(unittest.TestCase):
    def test_native_device_code_is_stable(self):
        code = license_state.device_code()
        self.assertRegex(code, r"^[0-9a-f]{64}$")
        self.assertEqual(code, license_state.device_code())

    def test_platform_and_machine_identity_are_bound(self):
        with patch.object(license_state, "_os_identity", return_value=("linux", "a" * 32)):
            first = license_state.device_code()
        with patch.object(license_state, "_os_identity", return_value=("linux", "b" * 32)):
            self.assertNotEqual(first, license_state.device_code())
        with patch.object(license_state, "_os_identity", return_value=("windows", "a" * 32)):
            self.assertNotEqual(first, license_state.device_code())

    def test_missing_or_empty_identity_fails_closed(self):
        with patch.object(license_state, "_os_identity", side_effect=OSError):
            with self.assertRaises(LicenseError):
                license_state.device_code()
        for raw in ("", "0" * 32, "invalid"):
            with patch.object(license_state, "_os_identity", return_value=("linux", raw)):
                with self.assertRaises(LicenseError):
                    license_state.device_code()

    def test_storage_location_ignores_shop_data_override(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, {"LOCALAPPDATA": folder, "XDG_CONFIG_HOME": folder, "MORV_DATA_DIR": folder + "/shop"}):
            first = license_state.state_path()
            with patch.dict(os.environ, {"MORV_DATA_DIR": folder + "/another-shop"}):
                self.assertEqual(first, license_state.state_path())
            self.assertEqual(first, Path(folder) / "Morv Tires Licensing" / "activation.json")


class LicenseStateTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "license" / "activation.json"
        self.signer = Ed25519PrivateKey.generate()
        self.key = self.signer.public_key().public_bytes_raw()
        self.wall = START
        self.tick = 0
        self.store = self.new_store()

    def new_store(self):
        return license_state.LicenseStore(self.key, DEVICE, self.path,
                                          wall_clock=lambda: self.wall, monotonic_clock=lambda: self.tick)

    def token(self, *, days=10, permanent=False, start=START, device=DEVICE):
        claims = {"product": APP_ID, "id": "b" * 32, "device": device,
                  "kind": "permanent" if permanent else "trial", "starts_at": start,
                  "expires_at": None if permanent else start + days * DAY}
        body = "MORV1." + encode(json.dumps(claims, sort_keys=True, separators=(",", ":")).encode("ascii"))
        return body + "." + encode(self.signer.sign(body.encode("ascii")))

    def test_restart_and_reimport_do_not_extend_signed_trial(self):
        token = self.token(days=3)
        self.store.activate(token)
        self.wall = START + 3 * DAY - 1
        self.assertEqual(self.new_store().activate(token).state, "active")
        self.wall += 1
        self.assertEqual(self.new_store().check().state, "expired")
        with self.assertRaises(LicenseError):
            self.new_store().activate(token)
        self.assertEqual(self.new_store().check().state, "expired")

    def test_clock_rollback_after_restart_does_not_reopen_expired_trial(self):
        self.store.activate(self.token())
        self.wall = START + 10 * DAY
        self.assertEqual(self.new_store().check().state, "expired")
        self.wall = START + DAY
        status = self.new_store().check()
        self.assertEqual(status.state, "clock_rollback")
        self.assertGreaterEqual(status.effective_now, START + 10 * DAY)
        with self.assertRaises(LicenseError):
            self.new_store().activate(self.token())

    def test_deleting_activation_file_does_not_reset_clock_floor(self):
        token = self.token()
        self.store.activate(token)
        self.wall = START + 10 * DAY
        self.assertEqual(self.new_store().check().state, "expired")
        self.path.unlink()
        self.wall = START + DAY
        with self.assertRaises(LicenseError):
            self.new_store().activate(token)
        self.assertFalse(self.path.exists())

    def test_deleting_activation_file_with_correct_clock_still_reactivates(self):
        token = self.token()
        self.store.activate(token)
        self.path.unlink()
        self.wall += 60
        self.assertEqual(self.new_store().activate(token).state, "active")

    @unittest.skipIf(os.name == "nt", "POSIX permission bits")
    def test_witness_file_is_owner_only(self):
        self.store.activate(self.token())
        witness = self.path.with_name("activation.seen")
        self.assertTrue(witness.exists())
        self.assertEqual(witness.stat().st_mode & 0o077, 0)

    def test_corrupt_witness_is_ignored(self):
        token = self.token()
        self.store.activate(token)
        self.path.unlink()
        self.path.with_name("activation.seen").write_text("garbage", encoding="ascii")
        self.assertEqual(self.new_store().activate(token).state, "active")

    def test_monotonic_elapsed_prevents_frozen_clock_extending_trial(self):
        self.store.activate(self.token(days=1))
        self.wall = START + DAY - 30
        self.tick = (DAY - 30) * 1_000_000_000
        self.assertEqual(self.store.check().state, "active")
        self.tick += 30 * 1_000_000_000
        self.assertEqual(self.store.check().state, "expired")
        self.tick += 121 * 1_000_000_000
        self.assertEqual(self.store.check().state, "clock_rollback")

    def test_small_clock_correction_does_not_reduce_effective_time(self):
        self.store.activate(self.token())
        self.wall += 100
        self.assertEqual(self.store.check().effective_now, START + 100)
        self.wall -= 60
        self.assertEqual(self.new_store().check().effective_now, START + 100)

    def test_owner_can_replace_trial_with_permanent_license(self):
        self.store.activate(self.token(days=1))
        self.wall += DAY
        self.assertEqual(self.new_store().check().state, "expired")
        self.assertEqual(self.new_store().activate(self.token(permanent=True, start=self.wall)).state, "active")
        self.wall += 100 * 365 * DAY
        self.assertEqual(self.new_store().check().state, "active")

    def test_missing_corrupt_and_wrong_device_state_refused(self):
        with self.assertRaises(LicenseError):
            self.store.check()
        with self.assertRaises(LicenseError):
            self.store.activate(self.token(device="c" * 64))
        self.assertFalse(self.path.exists())
        self.store.activate(self.token())
        self.path.write_text('{"token":"wrong","last_seen":0}', encoding="ascii")
        with self.assertRaises(LicenseError):
            self.new_store().check()
        with self.assertRaises(LicenseError):
            self.new_store().activate(self.token())

    def test_failed_replacement_preserves_previous_state(self):
        token = self.token()
        self.store.activate(token)
        before = self.path.read_bytes()
        with patch.object(license_state.os, "replace", side_effect=OSError):
            with self.assertRaises(LicenseError):
                self.store.activate(self.token(permanent=True))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual({item.name for item in self.path.parent.iterdir()}, {"activation.json", "activation.seen"})
        self.assertEqual(self.new_store().check().license.kind, "trial")


    def test_verified_token_cache_does_not_cache_status_or_state_file(self):
        self.store.activate(self.token(days=1))
        store = self.new_store()
        with patch.object(license_state, "verify_token", wraps=license_state.verify_token) as verify:
            self.assertEqual(store.check().state, "active")
            self.assertEqual(store.check().state, "active")
            self.assertEqual(verify.call_count, 1)
            self.wall = START + DAY
            self.assertEqual(store.check().state, "expired")
            self.assertEqual(verify.call_count, 1)
            data = json.loads(self.path.read_text(encoding="ascii"))
            original = data["token"]
            body, signature = original.rsplit(".", 1)
            data["token"] = body + "." + ("B" if signature[0] == "A" else "A") + signature[1:]
            self.path.write_text(json.dumps(data), encoding="ascii")
            with self.assertRaises(LicenseError):
                store.check()
            self.assertEqual(verify.call_count, 2)
            self.path.unlink()
            with self.assertRaises(LicenseError):
                store.check()

    def test_replacement_token_reverified_and_invalid_time_still_refused(self):
        self.store.activate(self.token(days=1))
        self.assertEqual(self.store.check().license.kind, "trial")
        data = json.loads(self.path.read_text(encoding="ascii"))
        data["token"] = self.token(permanent=True)
        self.path.write_text(json.dumps(data), encoding="ascii")
        with patch.object(license_state, "verify_token", wraps=license_state.verify_token) as verify:
            self.assertEqual(self.store.check().license.kind, "permanent")
            self.assertEqual(verify.call_count, 1)
            data["last_seen"] = -1
            self.path.write_text(json.dumps(data), encoding="ascii")
            with self.assertRaises(LicenseError):
                self.store.check()

    def test_permanent_cannot_be_downgraded_by_a_trial(self):
        self.store.activate(self.token(permanent=True))
        before = self.path.read_bytes()
        with self.assertRaises(LicenseError):
            self.store.activate(self.token(days=30))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.store.check().license.kind, "permanent")

    def test_diagnoses_saved_state_without_leaking_or_replacing_it(self):
        token = self.token(permanent=True)
        self.store.activate(token)
        wrong = self.token(device="b" * 64)
        other = Ed25519PrivateKey.generate()
        with patch.object(self, "signer", other):
            bad_signature = self.token()
        for raw, reason in ((b"{", "تنسيق"), (b"x" * 8193, "حجم"), (b"{}", "مكتملة"),
                            (json.dumps(dict(token=token, last_seen=-1)).encode(), "توقيت"),
                            (json.dumps(dict(token=wrong, last_seen=START)).encode(), "آخر"),
                            (json.dumps(dict(token=bad_signature, last_seen=START)).encode(), "توقيع")):
            self.path.write_bytes(raw)
            with self.subTest(reason=reason), self.assertLogs("morv", level="WARNING") as logs:
                with self.assertRaisesRegex(LicenseError, reason) as caught:
                    self.new_store().activate(token)
                self.assertEqual(self.path.read_bytes(), raw)
                self.assertNotIn("MORV1.", str(caught.exception) + str(logs.output))
        with patch.object(Path, "open", side_effect=PermissionError(token)), self.assertLogs("morv") as logs:
            with self.assertRaisesRegex(LicenseError, "صلاحيات") as caught:
                self.new_store().activate(token)
            self.assertNotIn(token, str(caught.exception) + str(logs.output))
