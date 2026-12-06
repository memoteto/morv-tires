"""Exercise signed trial duration, permanent licenses and refusal of tampered licenses."""
import base64
import json
import unittest
from dataclasses import FrozenInstanceError

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from morv import APP_ID
from morv.core.licensing import LicenseError, verify_token

START = 1796515200
DAY = 86400
DEVICE = "a" * 64


def encode(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


class SignedLicenseTest(unittest.TestCase):
    def setUp(self):
        self.signer = Ed25519PrivateKey.generate()
        self.public = self.signer.public_key().public_bytes_raw()
        self.payload = {"product": APP_ID, "id": "b" * 32, "device": DEVICE,
                        "kind": "trial", "starts_at": START, "expires_at": START + 10 * DAY}

    def raw_token(self, raw):
        body = "MORV1." + encode(raw)
        return body + "." + encode(self.signer.sign(body.encode("ascii")))

    def token(self, **changes):
        payload = dict(self.payload, **changes)
        return self.raw_token(json.dumps(payload, sort_keys=True, separators=(",", ":"),
                                        ensure_ascii=True).encode("ascii"))

    def verify(self, **changes):
        return verify_token(self.token(**changes), self.public, DEVICE)

    def test_owner_sets_trial_days_and_exact_expiration(self):
        for days in (1, 3, 10, 30, 90, 365, 1000):
            with self.subTest(days=days):
                end = START + days * DAY
                lic = self.verify(expires_at=end)
                self.assertEqual(lic.state_at(START - 1), "not_started")
                self.assertEqual(lic.state_at(START), "active")
                self.assertEqual(lic.state_at(end - 1), "active")
                self.assertEqual(lic.state_at(end), "expired")
                self.assertEqual(lic.state_at(end + DAY), "expired")
                self.assertEqual((lic.expires_at - lic.starts_at) // DAY, days)

    def test_permanent_requires_no_expiry(self):
        lic = self.verify(kind="permanent", expires_at=None)
        self.assertEqual(lic.state_at(START - 1), "not_started")
        self.assertEqual(lic.state_at(START), "active")
        self.assertEqual(lic.state_at(START + 100 * 365 * DAY), "active")
        with self.assertRaises(LicenseError):
            self.verify(kind="permanent")

    def test_trial_cannot_be_promoted_or_extended_by_editing(self):
        token = self.token()
        for changes in ({"kind": "permanent", "expires_at": None}, {"expires_at": START + 365 * DAY},
                        {"device": "c" * 64}, {"starts_at": START - DAY}):
            with self.subTest(changes=changes):
                replacement = self.token(**changes).rsplit(".", 1)[0]
                tampered = replacement + "." + token.rsplit(".", 1)[1]
                with self.assertRaises(LicenseError):
                    verify_token(tampered, self.public, DEVICE)

    def test_other_issuer_cannot_sign_with_its_own_key(self):
        other = Ed25519PrivateKey.generate().public_key().public_bytes_raw()
        with self.assertRaises(LicenseError):
            verify_token(self.token(), other, DEVICE)
        with self.assertRaises(LicenseError):
            verify_token(self.token(), b"invalid", DEVICE)

    def test_device_binding_and_product_binding(self):
        with self.assertRaises(LicenseError):
            verify_token(self.token(), self.public, "c" * 64)
        with self.assertRaises(LicenseError):
            self.verify(product="another_product")
        with self.assertRaises(LicenseError):
            self.verify(device="short")

    def test_signed_invalid_claims_are_refused(self):
        for changes in ({"expires_at": None}, {"expires_at": START}, {"expires_at": START - DAY},
                        {"expires_at": START + 1}, {"expires_at": True}, {"expires_at": float(START + DAY)},
                        {"starts_at": True}, {"starts_at": -1}, {"starts_at": 253402300800},
                        {"id": "bad"}, {"kind": "unlimited"}, {"kind": []}, {"extra": "unexpected"}):
            with self.subTest(changes=changes), self.assertRaises(LicenseError):
                self.verify(**changes)

    def test_malformed_token_and_noncanonical_claims(self):
        for token in ("", "MORV2.a.b", "MORV1.a.b", "MORV1.!.a", "MORV1.a=.b", "x" * 4097):
            with self.subTest(token=token[:30]), self.assertRaises(LicenseError):
                verify_token(token, self.public, DEVICE)
        canonical = json.dumps(self.payload, sort_keys=True, separators=(",", ":"))
        for raw in (b"[]", b"{", canonical.replace('"kind":"trial"', '"kind":"trial","kind":"trial"').encode(),
                    json.dumps(self.payload).encode()):
            with self.subTest(raw=raw[:30]), self.assertRaises(LicenseError):
                verify_token(self.raw_token(raw), self.public, DEVICE)

    def test_invalid_clock_and_immutable_result(self):
        lic = self.verify()
        for now in (True, -1, None, float(START), 253402300800):
            with self.subTest(now=now), self.assertRaises(LicenseError):
                lic.state_at(now)
        with self.assertRaises(FrozenInstanceError):
            lic.kind = "permanent"

    def test_owner_can_issue_replacement_permanent_license(self):
        self.assertEqual(self.verify().state_at(START + 10 * DAY), "expired")
        permanent = self.verify(id="c" * 32, kind="permanent", starts_at=START + 10 * DAY, expires_at=None)
        self.assertEqual(permanent.state_at(START + 10 * DAY), "active")
        self.assertEqual(permanent.device, DEVICE)
