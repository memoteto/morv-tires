"""Battery warranties: serial uniqueness while active, history through returns, no accounting side effects."""
import os
import sqlite3
import shutil
import tempfile
import unittest
from pathlib import Path

from morv.core.sales_rules import Payment
from morv.infra import purchasing, sale_returns, sales, users, warranties
from morv.infra.db.bootstrap import open_main_db
from morv.infra.purchasing import PurchaseLine
from morv.infra.sale_returns import ReturnError, ReturnLineIn
from morv.infra.sales import SaleLineIn
from morv.infra.warranties import Entry, WarrantyError


class WarrantiesTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "w.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cash1", "كاشير", "Cash12345", "cashier")
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد','مورد','01000000001')")
        sup = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        self.cust = self.con.execute("INSERT INTO customers (name, name_norm, mobile) "
                                     "VALUES ('عميل وهمي','عميل وهمي','01000000011') RETURNING id").fetchone()[0]
        self.battery = self.item("battery", "BT-1")
        self.tire = self.item("service", "SV-1")
        purchasing.post_invoice(self.con, self.admin, request_key="k-buy-0001", supplier_id=sup,
                                supplier_invoice_no="S1", invoice_date="2026-11-01",
                                lines=[PurchaseLine(self.battery, 10, 100000, None)])
        self.n = 0

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def item(self, kind, code):
        return self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES (?,?,?,?,?,?,?) RETURNING id", (kind, code, code, code.lower(), 200000, 180000, 160000)).fetchone()[0]

    def sell(self, qty=2, day="2026-11-10"):
        self.n += 1
        sale = sales.post_sale(self.con, self.admin, request_key=f"sale-key-{self.n:04d}", customer_id=self.cust,
                               lines=[SaleLineIn(self.battery, qty, 200000)], sale_date=day,
                               payments=[Payment("cash", 200000 * qty, received=200000 * qty)])
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        return sale, line

    def entry(self, serial, start="2026-11-10", end="2027-11-10", **kw):
        return Entry(serial, start, end, "ضمان المصنع", **kw)

    def accounting(self):
        return {t: self.con.execute(f"SELECT * FROM {t}").fetchall() for t in
                ("sales", "sale_lines", "journal_entries", "journal_lines", "stock_lots", "stock_movements",
                 "cost_layers")}

    def test_recording_links_serial_invoice_customer_and_changes_nothing_posted(self):
        sale, line = self.sell()
        before = self.accounting()
        ids = warranties.record(self.con, self.cashier, sale_line_id=line, entries=[self.entry(" ab-12 "), self.entry("ab-13")])
        self.assertEqual(len(ids), 2)
        found = warranties.search(self.con, "AB-12", today="2026-12-01")
        self.assertEqual((found[0].serial, found[0].invoice, found[0].customer, found[0].status),
                         ("AB-12", sale.number, "عميل وهمي", "active"))
        self.assertEqual({f.serial for f in warranties.search(self.con, "01000000011")}, {"AB-12", "AB-13"})
        self.assertEqual({f.serial for f in warranties.search(self.con, sale.number)}, {"AB-12", "AB-13"})
        self.assertEqual(len(warranties.for_sale(self.con, sale.id)), 2)
        self.assertEqual(self.accounting(), before)

    def test_serial_is_unique_while_active_within_and_across_invoices(self):
        sale, line = self.sell()
        with self.assertRaisesRegex(WarrantyError, "مكرر"):
            warranties.record(self.con, self.cashier, sale_line_id=line, entries=[self.entry("S-1"), self.entry("s-1")])
        self.assertEqual(self.con.execute("SELECT count(*) FROM battery_warranties").fetchone()[0], 0)
        warranties.record(self.con, self.cashier, sale_line_id=line, entries=[self.entry("S-1")])
        _, other = self.sell()
        with self.assertRaisesRegex(WarrantyError, "ضمان فعال"):
            warranties.record(self.con, self.cashier, sale_line_id=other, entries=[self.entry("S-1")])
        with self.assertRaises(sqlite3.DatabaseError):                   # the database holds the same line without the code
            self.con.execute("INSERT INTO battery_warranties (sale_line_id, serial, start_date, end_date, source) "
                             "VALUES (?, 'S-1', '2026-11-11', '2027-01-01', 'manual')", (other,))

    def test_optional_data_never_blocks_a_sale_and_fewer_serials_than_units_is_fine(self):
        sale, line = self.sell(qty=3)
        self.assertEqual(self.con.execute("SELECT count(*) FROM battery_warranties").fetchone()[0], 0)
        warranties.record(self.con, self.cashier, sale_line_id=line, entries=[self.entry("ONLY-1")])
        with self.assertRaisesRegex(WarrantyError, "أكبر من الكمية الصافية"):
            warranties.record(self.con, self.cashier, sale_line_id=line,
                              entries=[self.entry("X-2"), self.entry("X-3"), self.entry("X-4")])

    def test_a_returned_unit_keeps_its_history_and_may_be_resold_with_the_same_serial(self):
        sale, line = self.sell()
        one, two = warranties.record(self.con, self.cashier, sale_line_id=line,
                                     entries=[self.entry("R-1"), self.entry("R-2")])
        ret = sale_returns.post_return(
            self.con, self.admin, request_key="ret-key-0001", sale_id=sale.id, reason="عيب في البطارية",
            return_date="2026-11-12", lines=[ReturnLineIn(line, 1, "sound")], close_warranties=(one,))
        rows = {r[0]: r[1] for r in self.con.execute("SELECT id, closed_return_id FROM battery_warranties")}
        self.assertEqual((rows[one], rows[two]), (ret.id, None))
        self.assertEqual({f.serial: f.status for f in warranties.search(self.con, "R-", today="2026-12-01")},
                         {"R-1": "closed", "R-2": "active"})
        _, again = self.sell(qty=1, day="2026-11-20")
        warranties.record(self.con, self.cashier, sale_line_id=again,
                          entries=[self.entry("R-1", start="2026-11-20", end="2027-11-20", replaces_id=one)])
        self.assertEqual(self.con.execute("SELECT count(*) FROM battery_warranties WHERE serial='R-1'").fetchone()[0], 2)
        with self.assertRaises(sqlite3.DatabaseError):                   # a closed warranty is history: no reopen, no delete
            self.con.execute("UPDATE battery_warranties SET closed_return_id=NULL WHERE id=?", (one,))
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("DELETE FROM battery_warranties WHERE id=?", (one,))

    def test_return_cannot_close_more_than_it_returned_or_another_invoices_warranty(self):
        sale, line = self.sell()
        one, two = warranties.record(self.con, self.cashier, sale_line_id=line,
                                     entries=[self.entry("C-1"), self.entry("C-2")])
        with self.assertRaises(ReturnError):
            sale_returns.post_return(self.con, self.admin, request_key="ret-key-0002", sale_id=sale.id,
                                     reason="عيب في البطارية", return_date="2026-11-12",
                                     lines=[ReturnLineIn(line, 1, "sound")], close_warranties=(one, two))
        self.assertEqual(self.con.execute("SELECT count(*) FROM sale_returns").fetchone()[0], 0)   # all or nothing
        self.assertEqual(self.con.execute("SELECT count(*) FROM battery_warranties WHERE closed_return_id IS NOT NULL")
                         .fetchone()[0], 0)

    def test_an_expired_warranty_does_not_block_the_serial_and_shows_expired(self):
        sale, line = self.sell()
        warranties.record(self.con, self.cashier, sale_line_id=line,
                          entries=[Entry("E-1", "2026-11-10", "2026-11-30", "قصير", "manual")])
        self.assertEqual(warranties.search(self.con, "E-1", today="2026-12-05")[0].status, "expired")
        _, later = self.sell(day="2026-12-10")
        warranties.record(self.con, self.cashier, sale_line_id=later,
                          entries=[Entry("E-1", "2026-12-10", "2027-12-10", "", "manual")])

    def test_each_unit_gets_a_unique_internal_number_without_any_maker_serial(self):
        sale, line = self.sell(qty=3)
        before = self.accounting()
        ids = warranties.record(self.con, self.cashier, sale_line_id=line,
                                entries=[self.entry(""), self.entry("  "), self.entry("mk-77")])
        self.assertEqual(len(set(ids)), 3)
        rows = self.con.execute("SELECT warranty_no, maker_serial, serial FROM battery_warranties ORDER BY id").fetchall()
        self.assertEqual([r[0] for r in rows], ["WR-000001", "WR-000002", "WR-000003"])
        self.assertEqual([r[1] for r in rows], [None, None, "MK-77"])         # the maker's serial stays separate
        self.assertEqual([r[2] for r in rows], ["WR-000001", "WR-000002", "MK-77"])
        found = warranties.search(self.con, "wr-000002", today="2026-12-01")          # by internal number
        self.assertEqual((len(found), found[0].warranty_no, found[0].maker_serial), (1, "WR-000002", ""))
        by_maker = warranties.search(self.con, "mk-77", today="2026-12-01")           # by maker serial
        self.assertEqual((by_maker[0].warranty_no, by_maker[0].maker_serial), ("WR-000003", "MK-77"))
        self.assertEqual([f.warranty_no for f in warranties.for_sale(self.con, sale.id)],
                         ["WR-000001", "WR-000002", "WR-000003"])
        self.assertEqual(self.accounting(), before)
        self.assertEqual(self.con.execute("SELECT count(DISTINCT warranty_no) FROM battery_warranties").fetchone()[0], 3)

    def test_a_retried_posting_finds_its_own_rows_instead_of_recording_twice(self):
        sale, line = self.sell(qty=2)
        entries = [self.entry(""), self.entry("")]
        first = warranties.record_sale(self.con, self.cashier, sale_id=sale.id, per_line={1: entries}, record_key="k1")
        again = warranties.record_sale(self.con, self.cashier, sale_id=sale.id, per_line={1: entries}, record_key="k1")
        self.assertEqual(first, again)
        self.assertEqual(self.con.execute("SELECT count(*) FROM battery_warranties").fetchone()[0], 2)
        with self.assertRaises(WarrantyError):                     # another attempt cannot exceed the quantity
            warranties.record_sale(self.con, self.cashier, sale_id=sale.id, per_line={1: [self.entry("")]},
                                   record_key="k2")
        self.assertEqual(self.con.execute("SELECT count(*) FROM battery_warranties").fetchone()[0], 2)

    def test_a_repeated_maker_serial_is_still_refused_but_blank_ones_never_collide(self):
        _sale, line = self.sell(qty=3)
        with self.assertRaises(WarrantyError):
            warranties.record(self.con, self.cashier, sale_line_id=line, entries=[self.entry("dup-1"), self.entry("dup-1")])
        warranties.record(self.con, self.cashier, sale_line_id=line, entries=[self.entry(""), self.entry("")])
        self.assertEqual(self.con.execute("SELECT count(*) FROM battery_warranties").fetchone()[0], 2)

    def test_a_maker_serial_may_not_use_the_internal_number_shape_nor_steal_a_generated_one(self):
        _sale, line = self.sell(qty=2)
        for typed in ("WR-000002", "wr-000002", "WR000002"):       # would collide with the next generated number
            with self.assertRaises(WarrantyError):
                warranties.record(self.con, self.cashier, sale_line_id=line, entries=[self.entry(""), self.entry(typed)])
        self.assertEqual(self.con.execute("SELECT count(*) FROM battery_warranties").fetchone()[0], 0)
        # An older record may already hold such text as its serial: the generator skips it instead of repeating it.
        self.con.execute("INSERT INTO battery_warranties (sale_line_id, serial, start_date, end_date, source, warranty_no) "
                         "VALUES (?, 'WR-000002', '2026-11-10', '2027-11-10', 'manual', 'WR-000001')", (line,))
        (new,) = warranties.record(self.con, self.cashier, sale_line_id=line, entries=[self.entry("")])
        self.assertEqual(self.con.execute("SELECT warranty_no FROM battery_warranties WHERE id=?", (new,)).fetchone()[0],
                         "WR-000003")

    def test_numbers_cannot_be_changed_or_left_out_and_a_return_still_closes_by_number(self):
        _sale, line = self.sell(qty=1)
        (wid,) = warranties.record(self.con, self.cashier, sale_line_id=line, entries=[self.entry("")])
        for column, value in (("warranty_no", "WR-999999"), ("maker_serial", "X-1"), ("unit_no", 5)):
            with self.assertRaises(sqlite3.DatabaseError):
                self.con.execute(f"UPDATE battery_warranties SET {column}=?, closed_return_id=NULL WHERE id=?", (value, wid))
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("INSERT INTO battery_warranties (sale_line_id, serial, start_date, end_date, source) "
                             "VALUES (?, 'NO-NUM', '2026-11-10', '2027-11-10', 'manual')", (line,))
        self.assertEqual(warranties.open_for_lines(self.con, [line]), [(wid, line, "WR-000001", "")])

    def test_duration_rules_for_days_month_ends_and_leap_years(self):
        end = warranties.end_for
        self.assertEqual(end("2026-12-31", 1, "day"), "2027-01-01")          # days add exactly, across a year
        self.assertEqual(end("2028-02-28", 2, "day"), "2028-03-01")          # 2028 is a leap year
        self.assertEqual(end("2027-02-28", 2, "day"), "2027-03-02")
        self.assertEqual(end("2026-01-31", 1, "month"), "2026-02-28")        # clamped to the month's last day
        self.assertEqual(end("2028-01-31", 1, "month"), "2028-02-29")
        self.assertEqual(end("2026-08-31", 6, "month"), "2027-02-28")
        self.assertEqual(end("2026-03-15", 12, "month"), end("2026-03-15", 1, "year"))
        self.assertEqual(end("2028-02-29", 1, "year"), "2029-02-28")         # leap day lands on 28 Feb
        self.assertEqual(end("2028-02-29", 4, "year"), "2032-02-29")
        for bad in ((0, "day"), (-1, "month"), (1, "week")):
            with self.assertRaises(ValueError):
                end("2026-01-01", *bad)

    def test_a_stored_period_maps_back_to_its_duration_or_stays_custom(self):
        back = warranties.duration_of
        self.assertEqual(back("2026-01-15", "2027-01-15"), (1, "year"))
        self.assertEqual(back("2026-01-15", "2026-07-15"), (6, "month"))
        self.assertEqual(back("2026-01-31", "2026-02-28"), (1, "month"))
        self.assertEqual(back("2026-01-01", "2026-01-11"), (10, "day"))
        self.assertEqual(back("2026-03-15", "2037-03-15"), (11, "year"))                 # beyond ten years still maps
        self.assertIsNone(back("2026-03-15", "2150-03-16"))                               # past every limit: custom
        self.assertIsNone(back("2026-01-01", "2026-01-01"))
        self.assertIsNone(back("2026-01-02", "2026-01-01"))

    def test_defaults_are_only_suggestions_and_inputs_are_validated(self):
        sale, line = self.sell()
        self.assertIsNone(warranties.default_months(self.con, self.battery))
        self.con.execute("INSERT INTO item_attrs (item_id, field_key, value) VALUES (?, 'war', '12')", (self.battery,))
        self.assertEqual(warranties.default_months(self.con, self.battery), 12)
        self.assertEqual(warranties.add_months("2026-01-31", 1), "2026-02-28")
        self.assertEqual(warranties.add_months("2026-11-10", 14), "2028-01-10")

        for bad in (Entry("A", "2026-11-10", "2027-01-01"), Entry("OK-1", "2026-11-10", "2026-11-09"),
                    Entry("OK-1", "2026-13-10", "2027-01-01"), Entry("OK-1", "2026-11-10", "2027-01-01", source="x"),
                    Entry("OK-1", "2026-11-09", "2027-01-01"), Entry("OK-1", "2026-11-10", "2027-01-01", "ي" * 1001)):
            with self.assertRaises(WarrantyError):
                warranties.record(self.con, self.cashier, sale_line_id=line, entries=[bad])
        tire = sales.post_sale(self.con, self.admin, request_key="sale-tire-0001", customer_id=None,
                               lines=[SaleLineIn(self.tire, 1, 200000)], sale_date="2026-11-10",
                               payments=[Payment("cash", 200000, received=200000)])
        tire_line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (tire.id,)).fetchone()[0]
        with self.assertRaisesRegex(WarrantyError, "للبطاريات"):
            warranties.record(self.con, self.cashier, sale_line_id=tire_line, entries=[self.entry("T-1")])

    def post_return(self, sale, line, qty, key, ids=(), unnumbered=None, **kw):
        return sale_returns.post_return(
            self.con, self.admin, request_key=key, sale_id=sale.id, reason="عيب في البطارية",
            return_date="2026-11-12", lines=[ReturnLineIn(line, qty, "sound")], close_warranties=tuple(ids),
            unnumbered_warranty_units=unnumbered, **kw)

    def open_serials(self):
        return {r[0] for r in self.con.execute("SELECT serial FROM battery_warranties WHERE closed_return_id IS NULL")}

    def test_registration_counts_units_still_held_after_returns(self):
        sale, line = self.sell(qty=3)
        self.post_return(sale, line, 1, "ret-key-1001")
        before = self.accounting()
        with self.assertRaisesRegex(WarrantyError, "الكمية الصافية"):
            warranties.record(self.con, self.cashier, sale_line_id=line,
                              entries=[self.entry("N-1"), self.entry("N-2"), self.entry("N-3")])
        self.assertEqual(self.con.execute("SELECT count(*) FROM battery_warranties").fetchone()[0], 0)
        warranties.record(self.con, self.cashier, sale_line_id=line, entries=[self.entry("N-1"), self.entry("N-2")])
        self.assertEqual(warranties.net_qty(self.con, line), 2)
        self.assertEqual([(b.qty, b.held) for b in warranties.battery_lines(self.con, sale.id)], [(2, 2)])
        self.assertEqual(self.accounting()["sales"], before["sales"])

    def test_a_returned_unit_cannot_be_registered_again_on_its_own_line_but_may_be_sold_again(self):
        sale, line = self.sell(qty=2)
        one, _ = warranties.record(self.con, self.cashier, sale_line_id=line,
                                   entries=[self.entry("U-1"), self.entry("U-2")])
        self.post_return(sale, line, 1, "ret-key-1002", ids=(one,))
        with self.assertRaisesRegex(WarrantyError, "سبق إرجاعه"):
            warranties.record(self.con, self.cashier, sale_line_id=line, entries=[self.entry("U-1")])
        _, again = self.sell(qty=1, day="2026-11-20")
        warranties.record(self.con, self.cashier, sale_line_id=again,
                          entries=[self.entry("U-1", start="2026-11-20", end="2027-11-20", replaces_id=one)])
        self.assertEqual(self.open_serials(), {"U-1", "U-2"})

    def test_a_full_return_closes_every_open_warranty_of_the_line_in_the_same_transaction(self):
        sale, line = self.sell(qty=2)
        warranties.record(self.con, self.cashier, sale_line_id=line, entries=[self.entry("F-1"), self.entry("F-2")])
        ret = self.post_return(sale, line, 2, "ret-key-1003")                  # no serial named: all are certainly back
        self.assertEqual(self.open_serials(), set())
        self.assertEqual({r[0] for r in self.con.execute("SELECT closed_return_id FROM battery_warranties")}, {ret.id})
        self.assertEqual(self.con.execute("SELECT count(*) FROM audit_log WHERE action='warranty.close'").fetchone()[0], 2)

    def test_two_partial_returns_that_empty_the_line_close_the_rest(self):
        sale, line = self.sell(qty=2)
        one, _ = warranties.record(self.con, self.cashier, sale_line_id=line, entries=[self.entry("P-1"), self.entry("P-2")])
        self.post_return(sale, line, 1, "ret-key-1004", ids=(one,))
        self.assertEqual(self.open_serials(), {"P-2"})
        self.post_return(sale, line, 1, "ret-key-1005")
        self.assertEqual(self.open_serials(), set())

    def test_a_partial_return_must_name_the_serials_when_they_cannot_be_certain(self):
        sale, line = self.sell(qty=2)
        one, two = warranties.record(self.con, self.cashier, sale_line_id=line,
                                     entries=[self.entry("A-1"), self.entry("A-2")])
        before = {t: self.con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                  for t in ("sale_returns", "journal_entries", "stock_movements")}
        with self.assertRaisesRegex(ReturnError, "حدّد الأرقام التسلسلية"):
            self.post_return(sale, line, 1, "ret-key-1006")
        self.assertEqual(before, {t: self.con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                                  for t in ("sale_returns", "journal_entries", "stock_movements")})
        self.assertEqual(self.open_serials(), {"A-1", "A-2"})
        self.post_return(sale, line, 1, "ret-key-1006", ids=(two,))
        self.assertEqual(self.open_serials(), {"A-1"})

    def test_a_partial_return_with_unrecorded_units_needs_the_user_to_confirm_them(self):
        sale, line = self.sell(qty=4)
        one, two = warranties.record(self.con, self.cashier, sale_line_id=line,
                                     entries=[self.entry("Q-1"), self.entry("Q-2")])
        counts = lambda: [self.con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]    # noqa: E731
                          for t in ("sale_returns", "journal_entries", "stock_movements")]
        before = counts()
        with self.assertRaisesRegex(ReturnError, "أكّد"):                     # nothing named, nothing confirmed
            self.post_return(sale, line, 1, "ret-key-1007")
        with self.assertRaisesRegex(ReturnError, "أكّد"):                     # the count must match the returned quantity
            self.post_return(sale, line, 2, "ret-key-1007", ids=(one,))
        with self.assertRaisesRegex(ReturnError, "أكّد"):
            self.post_return(sale, line, 1, "ret-key-1007", ids=(one,), unnumbered={line: 1})
        with self.assertRaisesRegex(ReturnError, "غير صالح"):
            self.post_return(sale, line, 1, "ret-key-1007", unnumbered={line: 2})
        self.assertEqual((counts(), self.open_serials()), (before, {"Q-1", "Q-2"}))
        self.post_return(sale, line, 1, "ret-key-1007", unnumbered={line: 1})   # the unit had no recorded serial
        self.assertEqual(self.open_serials(), {"Q-1", "Q-2"})
        self.post_return(sale, line, 2, "ret-key-1010", ids=(two,), unnumbered={line: 1})   # one named, one unnumbered
        self.assertEqual(self.open_serials(), {"Q-1"})

    def test_units_cannot_be_confirmed_unnumbered_when_every_unit_has_a_serial(self):
        sale, line = self.sell(qty=2)
        warranties.record(self.con, self.cashier, sale_line_id=line, entries=[self.entry("Z-1"), self.entry("Z-2")])
        with self.assertRaisesRegex(ReturnError, "بلا ضمان مسجّل"):
            self.post_return(sale, line, 1, "ret-key-1011", unnumbered={line: 1})
        self.assertEqual(self.open_serials(), {"Z-1", "Z-2"})

    def test_a_full_return_of_a_mixed_line_closes_all_its_warranties(self):
        sale, line = self.sell(qty=3)
        warranties.record(self.con, self.cashier, sale_line_id=line, entries=[self.entry("X-1"), self.entry("X-2")])
        ret = self.post_return(sale, line, 3, "ret-key-1012")
        self.assertEqual((self.open_serials(), {r[0] for r in self.con.execute(
            "SELECT closed_return_id FROM battery_warranties")}), (set(), {ret.id}))

    def test_a_replacement_continues_one_returned_warranty_of_the_same_customer_once(self):
        sale, line = self.sell(qty=2)
        one, two = warranties.record(self.con, self.cashier, sale_line_id=line,
                                     entries=[self.entry("B-1"), self.entry("B-2")])
        _, later = self.sell(qty=1, day="2026-11-20")
        late = dict(start="2026-11-20", end="2027-11-20")
        with self.assertRaisesRegex(WarrantyError, "غير مغلق"):
            warranties.record(self.con, self.cashier, sale_line_id=later, entries=[self.entry("B-3", replaces_id=one, **late)])
        self.post_return(sale, line, 1, "ret-key-1013", ids=(one,))
        with self.assertRaisesRegex(WarrantyError, "غير موجود"):
            warranties.record(self.con, self.cashier, sale_line_id=later, entries=[self.entry("B-3", replaces_id=999, **late)])
        warranties.record(self.con, self.cashier, sale_line_id=later, entries=[self.entry("B-3", replaces_id=one, **late)])
        _, again = self.sell(qty=1, day="2026-11-21")
        with self.assertRaisesRegex(WarrantyError, "سبق استبداله"):
            warranties.record(self.con, self.cashier, sale_line_id=again,
                              entries=[self.entry("B-4", start="2026-11-21", end="2027-11-21", replaces_id=one)])
        self.assertEqual(self.open_serials(), {"B-2", "B-3"})

    def test_a_replacement_for_another_customer_or_a_cash_sale_is_refused(self):
        sale, line = self.sell(qty=1)
        one, = warranties.record(self.con, self.cashier, sale_line_id=line, entries=[self.entry("C-1")])
        self.post_return(sale, line, 1, "ret-key-1014")
        stranger = self.con.execute("INSERT INTO customers (name, name_norm, mobile) "
                                    "VALUES ('آخر','اخر','01000000022') RETURNING id").fetchone()[0]
        for who in (stranger, None):
            self.n += 1
            other = sales.post_sale(self.con, self.admin, request_key=f"sale-key-9{self.n:03d}", customer_id=who,
                                    lines=[SaleLineIn(self.battery, 1, 200000)], sale_date="2026-11-20",
                                    payments=[Payment("cash", 200000, received=200000)])
            line_id = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (other.id,)).fetchone()[0]
            with self.assertRaisesRegex(WarrantyError, "عميل آخر"):
                warranties.record(self.con, self.cashier, sale_line_id=line_id,
                                  entries=[self.entry("C-2", start="2026-11-20", end="2027-11-20", replaces_id=one)])
        self.assertEqual(self.open_serials(), set())

    def test_closing_keeps_who_registered_the_warranty_and_when(self):
        sale, line = self.sell(qty=1)
        one, = warranties.record(self.con, self.cashier, sale_line_id=line, entries=[self.entry("D-1")])
        ret = self.post_return(sale, line, 1, "ret-key-1015")
        for column, value in (("user_id", self.admin.id), ("at", "2020-01-01 00:00:00")):
            with self.assertRaises(sqlite3.DatabaseError):
                self.con.execute(f"UPDATE battery_warranties SET {column}=?, closed_return_id=? WHERE id=?",
                                 (value, ret.id, one))
        self.assertEqual(self.con.execute("SELECT user_id FROM battery_warranties WHERE id=?", (one,)).fetchone()[0],
                         self.cashier.id)

    def test_a_return_never_closes_another_invoices_or_another_lines_warranty(self):
        sale, line = self.sell(qty=2)
        other_sale, other = self.sell(qty=1, day="2026-11-11")
        a, = warranties.record(self.con, self.cashier, sale_line_id=other, entries=[self.entry("O-1", start="2026-11-11")])
        warranties.record(self.con, self.cashier, sale_line_id=line, entries=[self.entry("M-1"), self.entry("M-2")])
        with self.assertRaisesRegex(ReturnError, "لا يخص"):
            self.post_return(sale, line, 1, "ret-key-1008", ids=(a,))
        self.assertEqual(other_sale.id != sale.id and self.open_serials(), {"O-1", "M-1", "M-2"})

    def test_retrying_a_return_with_the_same_key_replays_and_never_closes_a_different_warranty(self):
        sale, line = self.sell(qty=2)
        one, two = warranties.record(self.con, self.cashier, sale_line_id=line,
                                     entries=[self.entry("K-1"), self.entry("K-2")])
        first = self.post_return(sale, line, 1, "ret-key-1009", ids=(one,))
        again = self.post_return(sale, line, 1, "ret-key-1009", ids=(one,))
        self.assertEqual((again.id, again.replayed), (first.id, True))
        for other in ((), (two,), (one, two)):
            with self.assertRaisesRegex(ReturnError, "أرقام تسلسلية مختلفة"):
                self.post_return(sale, line, 1, "ret-key-1009", ids=other)
        self.assertEqual(self.open_serials(), {"K-2"})
        self.assertEqual(self.con.execute("SELECT count(*) FROM sale_returns").fetchone()[0], 1)

    def test_a_full_return_retry_may_name_none_or_all_and_an_old_return_replays_with_an_empty_list(self):
        sale, line = self.sell(qty=2)
        one, two = warranties.record(self.con, self.cashier, sale_line_id=line,
                                     entries=[self.entry("L-1"), self.entry("L-2")])
        first = self.post_return(sale, line, 2, "ret-key-1016")
        for ids in ((), (one, two), (one,)):
            self.assertEqual(self.post_return(sale, line, 2, "ret-key-1016", ids=ids).id, first.id)
        sale2, line2 = self.sell(qty=1, day="2026-11-11")
        old = self.post_return(sale2, line2, 1, "ret-key-1017")              # a return that never touched warranties
        self.assertTrue(self.post_return(sale2, line2, 1, "ret-key-1017").replayed and old.id)
        with self.assertRaisesRegex(ReturnError, "أرقام تسلسلية مختلفة"):
            self.post_return(sale2, line2, 1, "ret-key-1017", ids=(one,))

    def test_battery_lines_reflects_a_quantity_correction_same_as_net_qty(self):
        # net_qty and battery_lines must agree: both read the corrected (effective), not the originally recorded, qty.
        from morv.infra import quantity_corrections as sqc
        sale, line = self.sell(qty=2)
        self.assertEqual(warranties.net_qty(self.con, line), 2)
        self.assertEqual([bl.qty for bl in warranties.battery_lines(self.con, sale.id)], [2])
        p = sqc.preview_direct(self.con, line, 3, posting_date="2026-11-10")
        posted = sqc.post_direct_correction(
            self.con, self.admin, request_key="corr-key-01", sale_line_id=line, target_qty=3,
            reason="تصحيح اختبار", expected_amount=p.amount, expected_direction=p.direction,
            expected_effective_before=p.effective_before, expected_entry_lines=p.entry_lines,
            posting_date="2026-11-10")
        self.assertEqual(warranties.net_qty(self.con, line), 3)
        self.assertEqual([bl.qty for bl in warranties.battery_lines(self.con, sale.id)], [3])
        p = sqc.direct_reversal_preview(self.con, posted.id, posting_date="2026-11-10")
        sqc.reverse_direct_correction(self.con, self.admin, request_key="corr-key-02", correction_id=posted.id,
                                      reason="عكس اختبار", expected_effective_after=p.effective_after,
                                      posting_date="2026-11-10")
        self.assertEqual(warranties.net_qty(self.con, line), 2)
        self.assertEqual([bl.qty for bl in warranties.battery_lines(self.con, sale.id)], [2])

    def test_recording_needs_the_sales_right(self):
        sale, line = self.sell()
        plain = users.create_user(self.con, self.admin, "plain", "بلا صلاحية", "Plain12345", "cashier")
        self.con.execute("DELETE FROM user_permissions WHERE user_id=?", (plain.id,))
        self.assertEqual(warranties.search(self.con, ""), [])
        with self.assertRaises(WarrantyError):
            warranties.record(self.con, None, sale_line_id=line, entries=[self.entry("P-1")])


if __name__ == "__main__":
    unittest.main()
