"""Original purchase attachment validation, atomicity, replay and encrypted backup coverage."""
import io
import os
import sqlite3
from contextlib import closing
from unittest import mock

from PIL import Image

from morv.core.security import new_recovery_key
from morv.infra import backup, inventory, ledger, purchase_originals, purchasing, settings, users, vault
from morv.infra.db.bootstrap import open_main_db
from morv.infra.purchase_payment import post_invoice_with_payment
from morv.infra.purchasing import PurchaseError, PurchaseLine
from tests.test_purchasing import Base


def document(fmt="PNG"):
    stream = io.BytesIO()
    Image.new("RGB", (16, 16), "white").save(stream, format=fmt)
    return stream.getvalue()


class PurchaseOriginalTest(Base):
    def request(self):
        self.n += 1
        return purchasing.PurchaseRequest(
            f"original-{self.n:06d}", self.sup, f"OR-{self.n}", "2026-11-01",
            [PurchaseLine(self.tire, 2, 10000, "2324")])

    def original(self):
        return purchase_originals.validate("invoice.png", document())

    def test_validation(self):
        purchase_originals.validate("invoice.pdf", document("PDF"))
        purchase_originals.validate("invoice.jpg", document("JPEG"))
        for name, content in (("x.pdf", b"bad"), ("x.pdf", document()),
                              ("x.jpg", document()), ("x.png", b"bad"),
                              ("../x.png", document()), ("x.png", b"x" * (purchase_originals.MAX_BYTES + 1))):
            with self.subTest(name=name), self.assertRaises(PurchaseError):
                purchase_originals.validate(name, content)

    def test_atomic_replay_and_permissions(self):
        request = self.request()
        original = self.original()
        before = self.counts()
        with mock.patch.object(users, "audit", side_effect=RuntimeError("fixture")):
            with self.assertRaises(RuntimeError):
                post_invoice_with_payment(self.con, self.admin, request, original=original)
        self.assertEqual(before, self.counts())
        self.assertEqual(self.con.execute("SELECT count(*) FROM purchase_originals").fetchone()[0], 0)
        with self.assertRaises(PurchaseError):
            post_invoice_with_payment(self.con, self.admin, request, original=original, paid=30000,
                                      money_account="1130")
        self.assertEqual(before, self.counts())
        done = post_invoice_with_payment(self.con, self.admin, request, original=original)
        saved = self.counts()
        again = post_invoice_with_payment(self.con, self.admin, request, original=original)
        self.assertTrue(again.invoice.replayed)
        self.assertEqual(done.invoice.id, again.invoice.id)
        self.assertEqual(saved, self.counts())
        self.assertEqual(purchase_originals.read(self.con, self.admin, done.invoice.id), original)
        with self.assertRaises(PurchaseError):
            post_invoice_with_payment(self.con, self.admin, request)
        with self.assertRaises(PurchaseError):
            purchase_originals.read(self.con, self.cashier, done.invoice.id)
        self.assertEqual(saved, self.counts())
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertReconciled()
        for sql in ("UPDATE purchase_originals SET filename='x.png'",
                    "DELETE FROM purchase_originals"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.con.execute(sql)

    def test_optional_and_encrypted_round_trip(self):
        absent = post_invoice_with_payment(self.con, self.admin, self.request()).invoice
        self.assertFalse(purchase_originals.exists(self.con, self.admin, absent.id))
        original = self.original()
        done = post_invoice_with_payment(self.con, self.admin, self.request(), original=original)
        plain = backup.create_backup(self.con, "manual", plain=True)
        self.assertTrue(plain.ok, plain.detail)
        key, ring = vault.new_keyring("Morv-Tires-2026", new_recovery_key())
        sealed = self.dir / "original.mtb"
        vault.seal(plain.path, sealed, key, ring)
        restored = self.dir / "restored.db"
        vault.open_vault(sealed, restored, dek=key)
        self.assertTrue(backup.verify_db_file(restored)[0])
        with closing(sqlite3.connect(restored)) as con:
            self.assertEqual(purchase_originals.read(con, self.admin, done.invoice.id), original)
            self.assertFalse(purchase_originals.exists(con, self.admin, absent.id))

    def test_encrypted_restore_via_application(self):
        password = "Morv-Tires-2026"
        recovery = new_recovery_key()
        settings.put(self.con, "shop.name", "Morv Tires")
        backup.setup_encryption(self.con, password, recovery)
        absent = post_invoice_with_payment(self.con, self.admin, self.request()).invoice
        expected = {}
        for name, fmt in (("invoice.png", "PNG"), ("invoice.jpg", "JPEG"), ("invoice.pdf", "PDF")):
            original = purchase_originals.validate(name, document(fmt))
            invoice = post_invoice_with_payment(self.con, self.admin, self.request(), original=original).invoice
            expected[invoice.id] = original
        result = backup.create_backup(self.con, "manual")
        self.assertTrue(result.ok, result.detail)
        self.assertEqual(result.path.suffix, vault.EXT)
        try:
            for index, secret in enumerate((password, recovery)):
                with self.subTest(credential=index):
                    target = self.dir / f"restored-{index}"
                    target.mkdir()
                    os.environ["MORV_DATA_DIR"] = str(target)
                    db = target / "morv_tires.db"
                    open_main_db(db).close()
                    self.assertIsNone(backup.restore_file(db, result.path, secret=secret))
                    self.assertTrue(backup.verify_db_file(db)[0])
                    with closing(open_main_db(db)) as con:
                        admin = users.login(con, "admin", "Admin12345")
                        for invoice_id, original in expected.items():
                            self.assertEqual(purchase_originals.read(con, admin, invoice_id), original)
                        self.assertFalse(purchase_originals.exists(con, admin, absent.id))
                        self.assertEqual(ledger.unbalanced_entries(con), [])
                        self.assertEqual(inventory.reconcile(con), [])
        finally:
            os.environ["MORV_DATA_DIR"] = str(self.dir)
