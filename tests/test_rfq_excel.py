"""RFQ quote workbook: template export, filled-file reading and every refusal path."""
import tempfile
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path

from openpyxl import load_workbook

from morv.core.rfq import RequestLine, RfqError
from morv.infra import rfq, rfq_excel, users
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import migrate


class RfqExcelTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.con = open_db(self.dir / "x.db", create=True)
        self.addCleanup(self.con.close)
        migrate(self.con)
        self.admin = users.create_user(self.con, None, "admin", "Admin", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        users.set_permission(self.con, self.admin, self.cashier.id, "purchases.rfq.view", False)
        supplier = self.con.execute("INSERT INTO suppliers(name,name_norm,mobile) VALUES('S','s','01000000001')").lastrowid
        self.items = [self.con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES('tire',?,?,?,100,100,100)", (f"T{i}", f"Tire {i}", f"tire {i}")).lastrowid for i in range(2)]
        today = date.today()
        self.request = rfq.save_request(
            self.con, self.admin, request_key="excel-req-0001", issued=today.isoformat(),
            expires=(today + timedelta(days=9)).isoformat(),
            lines=(RequestLine("a", self.items[0], 4, 2024), RequestLine("b", self.items[1], 6)),
            supplier_ids=(supplier,))
        self.path = self.dir / "t.xlsx"
        rfq_excel.export_template(self.con, self.admin, self.request.request_id, self.path)

    def fill(self, edit):
        book = load_workbook(self.path)
        edit(book["عرض السعر"])
        out = self.dir / "filled.xlsx"
        book.save(out)
        return out

    def read(self, path):
        return rfq_excel.read_quote(self.con, self.admin, self.request.request_id, path)

    def good(self, sheet):
        sheet["B5"], sheet["B6"], sheet["B7"], sheet["B8"] = "Q-1", "الأسعار غير شاملة", 125.5, 30
        sheet["E14"], sheet["F14"], sheet["G14"], sheet["H14"] = 4, 3250.5, 2324, "note"
        sheet["E15"], sheet["F15"] = 6, "10.05"

    def test_template_roundtrip_reads_exact_piasters_and_header(self):
        imported = self.read(self.fill(self.good))
        self.assertEqual(imported.header["reference"], "Q-1")
        self.assertEqual((imported.header["price_mode"], imported.header["freight"], imported.header["payment_days"]),
                         ("exclusive", 12550, 30))
        self.assertEqual([(ln.available_qty, ln.unit_price, ln.dot, ln.notes) for ln in imported.lines],
                         [(4, 325050, "2324", "note"), (6, 1005, None, "")])
        keys = {x["id"] for x in rfq.get_request(self.con, self.admin, self.request.request_id)["lines"]}
        self.assertEqual({ln.request_line_id for ln in imported.lines}, keys)
        self.assertEqual(len({ln.lot_key for ln in imported.lines}), 2)

    def test_item_name_that_looks_like_a_formula_is_exported_as_text(self):
        name = '=HYPERLINK("http://example.invalid","x")'
        item = self.con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES('tire','TF',?,?,100,100,100)", (name, name.lower())).lastrowid
        supplier = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        today = date.today()
        request = rfq.save_request(
            self.con, self.admin, request_key="excel-req-0002", issued=today.isoformat(),
            expires=(today + timedelta(days=9)).isoformat(), lines=(RequestLine("f", item, 1),),
            supplier_ids=(supplier,))
        path = self.dir / "formula.xlsx"
        rfq_excel.export_template(self.con, self.admin, request.request_id, path)
        cell = load_workbook(path)["عرض السعر"]["B14"]
        self.assertEqual(cell.value, name)
        self.assertNotEqual(cell.data_type, "f")

    def test_empty_quantity_row_is_skipped_but_price_without_quantity_is_refused(self):
        def one(sheet):
            sheet["E14"], sheet["F14"] = 4, 5
        imported = self.read(self.fill(one))
        self.assertEqual((len(imported.lines), imported.skipped), (1, 1))

        def orphan(sheet):
            self.good(sheet)
            sheet["E15"] = None
        with self.assertRaises(RfqError):
            self.read(self.fill(orphan))
        with self.assertRaises(RfqError):
            self.read(self.fill(lambda sheet: None))

    def test_bad_cells_are_refused(self):
        cases = {"formula": lambda s: s.__setitem__("H14", "=1+1"),
                 "three decimals": lambda s: s.__setitem__("F14", "1.005"),
                 "negative qty": lambda s: s.__setitem__("E14", -1),
                 "fraction qty": lambda s: s.__setitem__("E14", 1.5),
                 "bad dot": lambda s: s.__setitem__("G14", "99"),
                 "bad mode": lambda s: s.__setitem__("B6", "other"),
                 "unknown key": lambda s: s.__setitem__("I14", 999),
                 "duplicate key": lambda s: s.__setitem__("I15", s["I14"].value),
                 "bad days": lambda s: s.__setitem__("B8", "x")}
        for name, edit in cases.items():
            def change(sheet, edit=edit):
                self.good(sheet)
                edit(sheet)
            with self.subTest(name), self.assertRaises(RfqError):
                self.read(self.fill(change))

    def test_other_request_revision_permissions_and_non_workbooks_are_refused(self):
        stale = self.fill(self.good)
        rfq.save_request(self.con, self.admin, request_key="excel-req-0002", issued=date.today().isoformat(),
                         expires=(date.today() + timedelta(days=9)).isoformat(),
                         lines=(RequestLine("a", self.items[0], 5),), supplier_ids=(1,),
                         request_id=self.request.request_id, expected_revision=self.request.revision_id,
                         reason="changed")
        with self.assertRaises(RfqError):
            self.read(stale)
        fresh = self.dir / "fresh.xlsx"
        rfq_excel.export_template(self.con, self.admin, self.request.request_id, fresh)
        with self.assertRaises(RfqError):
            rfq_excel.read_quote(self.con, self.cashier, self.request.request_id, fresh)
        with self.assertRaises(RfqError):
            rfq_excel.export_template(self.con, self.cashier, self.request.request_id, self.dir / "n.xlsx")
        junk = self.dir / "junk.xlsx"
        junk.write_bytes(b"not a zip")
        with self.assertRaises(RfqError):
            self.read(junk)
        wrong = self.dir / "wrong.txt"
        wrong.write_bytes(b"x")
        with self.assertRaises(RfqError):
            self.read(wrong)
        broken = self.dir / "broken.xlsx"
        with zipfile.ZipFile(broken, "w") as archive:
            archive.writestr("[Content_Types].xml", "<broken")
        with self.assertRaises(RfqError):
            self.read(broken)
        big = self.dir / "big.xlsx"
        big.write_bytes(b"0" * (rfq_excel.MAX_BYTES + 1))
        with self.assertRaises(RfqError):
            self.read(big)
        plain = self.dir / "plain.xlsx"
        from openpyxl import Workbook
        Workbook().save(plain)
        with self.assertRaises(RfqError):
            self.read(plain)

    def test_cancelled_request_has_no_template_or_import(self):
        rfq.cancel_request(self.con, self.admin, request_id=self.request.request_id,
                           expected_revision=self.request.revision_id, request_key="excel-cancel-1", reason="cancelled")
        with self.assertRaises(RfqError):
            rfq_excel.export_template(self.con, self.admin, self.request.request_id, self.dir / "c.xlsx")
        with self.assertRaises(RfqError):
            self.read(self.path)

    def test_reading_writes_nothing(self):
        before = tuple(self.con.iterdump())
        self.read(self.fill(self.good))
        self.assertEqual(tuple(self.con.iterdump()), before)


if __name__ == "__main__":
    unittest.main()
