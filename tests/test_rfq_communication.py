"""Verify supplier consent migration without changing existing business data."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from morv.infra import users, whatsapp_consents as consents
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import applied, load_migrations, migrate


class SupplierDocumentUpgradeTest(unittest.TestCase):
    def test_0069_preserves_grants_sequence_and_unrelated_database(self):
        with tempfile.TemporaryDirectory() as folder, closing(open_db(Path(folder) / "old.db", create=True)) as con:
            migrations = load_migrations()
            self.assertEqual((migrations[68].version, migrations[68].name), (69, "whatsapp_supplier_documents"))
            migrate(con, migrations[:68])
            by = users.create_user(con, None, "admin", "Admin", "Admin12345", "manager")
            sid = con.execute("INSERT INTO suppliers(name,name_norm,mobile) VALUES('Supplier','supplier','01000000042')"
                              ).lastrowid
            cid = con.execute("INSERT INTO customers(name,name_norm,mobile) VALUES('Customer','customer','01000000043')"
                              ).lastrowid
            consents.grant(con, by, "supplier", sid, "supplier_rfq", "01000000042", confirmed=True, expected=None)
            first = consents.grant(con, by, "customer", cid, "sale", "01000000043", confirmed=True, expected=None)
            revoked = consents.revoke(con, by, "customer", cid, "sale", "01000000043", expected=first)
            last = consents.grant(con, by, "customer", cid, "sale", "01000000043", confirmed=True, expected=revoked)
            con.execute("DELETE FROM whatsapp_consents WHERE id=?", (last.id,))
            grants = con.execute("SELECT * FROM whatsapp_consents ORDER BY id").fetchall()

            def business():
                return tuple(line for line in con.iterdump() if not any(key in line for key in (
                    "whatsapp_consents", "whatsapp_customer_consent", "whatsapp_supplier_consent",
                    "schema_migrations", "sqlite_sequence")))

            before = business()
            previous = applied(con)
            with self.assertRaises(sqlite3.IntegrityError):
                con.execute("INSERT INTO whatsapp_consents(supplier_id,phone,purpose,granted_by) VALUES(?,?,?,?)",
                            (sid, "+201000000042", "supplier_offer", by.id))
            self.assertEqual(migrate(con, migrations[:69]), [69])
            self.assertEqual(business(), before)
            self.assertEqual(con.execute("SELECT * FROM whatsapp_consents ORDER BY id").fetchall(), grants)
            self.assertEqual({k: v for k, v in applied(con).items() if k < 69}, previous)
            for kind in ("supplier_offer", "supplier_award"):
                self.assertIsNone(consents.status(con, by, "supplier", sid, kind, "01000000042"))
                new = consents.grant(con, by, "supplier", sid, kind, "01000000042", confirmed=True, expected=None)
                self.assertGreater(new.id, last.id)
                with self.assertRaises(sqlite3.IntegrityError):
                    con.execute("INSERT INTO whatsapp_consents(customer_id,phone,purpose,granted_by) VALUES(?,?,?,?)",
                                (cid, "+201000000043", kind, by.id))
            con.execute("UPDATE suppliers SET mobile='01000000044' WHERE id=?", (sid,))
            self.assertEqual(con.execute("SELECT count(*) FROM whatsapp_consents WHERE supplier_id=? "
                                         "AND revoked_at IS NULL", (sid,)).fetchone()[0], 0)
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(migrate(con, migrations[:69]), [])
