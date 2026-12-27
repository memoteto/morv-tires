"""Migration 0083 adds drafts and warranties without touching posted data; both survive backup and restore."""
import tempfile
import unittest
import uuid
from pathlib import Path

from morv.core.sales_rules import Payment
from morv.infra import backup, drafts, keystore, ledger, purchasing, sales, users, warranties
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import current_version, load_migrations, migrate
from morv.infra.purchasing import PurchaseLine
from morv.infra.sales import SaleLineIn
from tests import test_backup_crypto
from tests.test_backup_crypto import PW


def buy_and_sell(con, admin, suffix="1"):
    con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد','مورد','01000000001')")
    battery = con.execute(
        "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
        "VALUES ('battery', 'MG-BT', 'بطارية', 'بطاريه', 200000, 200000, 200000) RETURNING id").fetchone()[0]
    purchasing.post_invoice(con, admin, request_key=f"mg-buy-000{suffix}", supplier_id=1, supplier_invoice_no="S-1",
                            invoice_date="2026-11-01", lines=[PurchaseLine(battery, 5, 100000, None)])
    sale = sales.post_sale(con, admin, request_key=f"mg-sale-000{suffix}", customer_id=None,
                           lines=[SaleLineIn(battery, 2, 200000)], sale_date="2026-11-02",
                           payments=[Payment("cash", 400000, received=400000)])
    return sale, con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]


def key() -> str:
    return uuid.uuid4().hex


class UpgradeTest(unittest.TestCase):
    def test_upgrade_adds_two_tables_and_leaves_posted_data_untouched(self):
        temp = tempfile.TemporaryDirectory(prefix="morv_mig83_")
        self.addCleanup(temp.cleanup)
        con = open_db(Path(temp.name) / "old.db", create=True)
        self.addCleanup(con.close)
        migrations = load_migrations()
        target = next(m for m in migrations if m.name == "drafts_and_battery_warranties")
        migrate(con, [m for m in migrations if m.version < target.version])
        self.assertEqual(current_version(con), target.version - 1)
        admin = users.create_user(con, None, "mg_admin", "مدير", "Admin12345", "manager")
        buy_and_sell(con, admin)
        tables = ("sales", "sale_lines", "journal_entries", "journal_lines", "stock_lots", "stock_movements",
                  "cost_layers", "audit_log")
        before = {t: tuple(con.execute(f"SELECT * FROM {t} ORDER BY id")) for t in tables}
        names = lambda: {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}  # noqa: E731
        self.assertFalse({"document_drafts", "battery_warranties"} & names())
        through = [m for m in migrations if m.version <= target.version]
        self.assertEqual(migrate(con, through), [target.version])
        self.assertEqual(migrate(con, through), [])
        self.assertTrue({"document_drafts", "battery_warranties"} <= names())
        self.assertEqual({t: tuple(con.execute(f"SELECT * FROM {t} ORDER BY id")) for t in tables}, before)
        self.assertEqual(ledger.unbalanced_entries(con), [])
        self.assertEqual(con.execute("SELECT count(*) FROM document_drafts").fetchone()[0], 0)


class BackupRestoreTest(test_backup_crypto._Device):
    def test_drafts_and_warranties_come_back_with_a_restore(self):
        sale, line = buy_and_sell(self.con, self.admin)
        kept = drafts.save(self.con, self.admin, kind="sale", payload={"schema": 1, "note": "قبل النسخة"}, title="محفوظة", request_key=key())
        warranties.record(self.con, self.admin, sale_line_id=line, entries=[
            warranties.Entry("RS-1", "2026-11-02", "2027-11-02", "شروط", "manual")])
        source = backup.create_backup(self.con, "manual").path
        drafts.delete(self.con, self.admin, kept.id, "sale", kept.version)
        drafts.save(self.con, self.admin, kind="sale", payload={"schema": 1}, title="بعد النسخة", request_key=key())
        warranties.record(self.con, self.admin, sale_line_id=line, entries=[
            warranties.Entry("RS-2", "2026-11-02", "2027-11-02", "", "manual")])
        self.con.close()
        live = self.dir / "morv_tires.db"
        backup.restore_file(live, source, secret=PW, by=self.admin)
        self.assertTrue(keystore.load_dek())
        con = open_db(live)
        self.addCleanup(con.close)
        admin = users.login(con, "admin", "Admin12345")
        self.assertEqual([d.title for d in drafts.list_mine(con, admin, "sale")], ["محفوظة"])
        self.assertEqual([w.serial for w in warranties.search(con, "RS-")], ["RS-1"])


if __name__ == "__main__":
    unittest.main()


class WarrantyNumbersUpgradeTest(unittest.TestCase):
    def test_existing_warranties_get_numbers_and_keep_their_serial_as_the_maker_serial(self):
        temp = tempfile.TemporaryDirectory(prefix="morv_mig85_")
        self.addCleanup(temp.cleanup)
        con = open_db(Path(temp.name) / "old.db", create=True)
        self.addCleanup(con.close)
        migrations = load_migrations()
        target = next(m for m in migrations if m.name == "warranty_numbers")
        migrate(con, [m for m in migrations if m.version < target.version])
        admin = users.create_user(con, None, "mg_admin", "مدير", "Admin12345", "manager")
        _sale, line = buy_and_sell(con, admin)
        con.execute("INSERT INTO battery_warranties (sale_line_id, serial, start_date, end_date, source, user_id) "
                    "VALUES (?, 'OLD-001', '2026-11-02', '2027-11-02', 'manual', ?)", (line, admin.id))
        con.execute("INSERT INTO battery_warranties (sale_line_id, serial, start_date, end_date, source, user_id) "
                    "VALUES (?, 'OLD-002', '2026-11-02', '2027-11-02', 'manual', ?)", (line, admin.id))
        self.assertEqual(migrate(con, [m for m in migrations if m.version <= target.version]), [target.version])
        rows = con.execute("SELECT warranty_no, maker_serial, serial FROM battery_warranties ORDER BY id").fetchall()
        self.assertEqual(rows, [("WR-000001", "OLD-001", "OLD-001"), ("WR-000002", "OLD-002", "OLD-002")])
        found = warranties.search(con, "wr-000002")
        self.assertEqual((found[0].warranty_no, found[0].maker_serial), ("WR-000002", "OLD-002"))
