"""Battery warranty UI: POS serial entry, post-hoc registration, search screen, return closing, layout."""
from unittest import mock

from PySide6.QtCore import Qt

from morv.core.sales_rules import Payment
from morv.core.text import norm_ar
from morv.infra import inventory, purchasing, sale_returns, sale_view, sales, suppliers, warranties
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn
from tests.qt_app import require_qt
from tests.test_ui_pos_customer_lookup import PosFixture

SIZES = ((1024, 640), (1366, 768), (1920, 1080))
TABLES = ("sales", "sale_lines", "sale_payments", "journal_entries", "journal_lines", "stock_issues",
          "stock_lots", "stock_movements", "cost_layers", "cost_allocations")


class WarrantyUiFixture(PosFixture):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch("morv.ui.pos_page.ask_forgotten_old_battery", return_value="none"))
        self.notified = []
        self.enterContext(mock.patch("morv.ui.pos_page.notify", side_effect=lambda *a, **k: self.notified.append(a)))
        self.ids = {}
        for code in ("BT-A", "BT-B", "BT-C"):
            self.ids[code] = self.item("battery", code, 200000)
        self.ids["SV"] = self.item("service", "SV-W", 25000)
        sup = suppliers.create(self.con, self.session.user, suppliers.Supplier(None, "مورد وهمي", "01012345678"))
        purchasing.post_invoice(
            self.con, self.session.user, request_key="warr-ui-buy-1", supplier_id=sup.id,
            supplier_invoice_no="S-W1", invoice_date="2026-11-01",
            lines=[purchasing.PurchaseLine(self.ids[c], 10, 120000) for c in ("BT-A", "BT-B", "BT-C")])
        self.customer = self.con.execute(
            "INSERT INTO customers (name, name_norm, mobile, credit_limit) "
            "VALUES ('عميل وهمي','عميل وهمي','01000000011',0) RETURNING id").fetchone()[0]

    def item(self, kind, code, price):
        return self.con.execute(
            "INSERT INTO items (kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES (?,?,?,?,?,?,?) RETURNING id", (kind, code, f"صنف {code}", norm_ar(f"صنف {code}"),
                                                     price, price, price)).fetchone()[0]

    def snapshot(self):
        return {t: self.con.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in TABLES}

    def shape(self, sale_id):
        """Accounting rows of one sale without surrogate ids, to compare two sales."""
        c = self.con
        entry = c.execute("SELECT journal_entry_id FROM sales WHERE id=?", (sale_id,)).fetchone()[0]
        return (c.execute("SELECT account_code, debit, credit FROM journal_lines WHERE entry_id=? ORDER BY id",
                          (entry,)).fetchall(),
                c.execute("SELECT item_id, qty, cost_total FROM stock_issues WHERE source_type='sale' "
                          "AND source_id=? ORDER BY id", (sale_id,)).fetchall())

    def add(self, form, code, qty=1):
        row = form._add_row(self.ids[code], "battery" if code.startswith("BT") else "service", f"صنف {code}",
                            qty=qty)
        form._on_row_changed()
        self.app.processEvents()
        return row

    def entry(self, serial, start="2026-12-26", end="2027-12-26", **extra):
        return {"serial": serial, "start": start, "end": end, "terms": "ضمان المصنع", "source": "manual", **extra}

    def pos_today(self):
        from datetime import date
        return date.today().isoformat()

    def entries_for(self, form, row, *serials):
        today = self.pos_today()
        form.set_row_warranty(row, [self.entry(s, today, f"{int(today[:4]) + 1}{today[4:]}") for s in serials])

    def post(self, form):
        due = form.total_minor()
        form.pay1_received.setText(f"{due // 100}.{due % 100:02d}")
        form.post_btn.click()
        self.app.processEvents()

    def sale_count(self):
        return self.con.execute("SELECT count(*) FROM sales").fetchone()[0]

    def warranty_rows(self):
        return self.con.execute(
            "SELECT w.serial, l.line_no, l.item_id, w.source, w.terms, w.replaces_id FROM battery_warranties w "
            "JOIN sale_lines l ON l.id=w.sale_line_id ORDER BY w.id").fetchall()

    def engine_sale(self, code="BT-A", qty=1, key="warr-eng-1", day="2026-12-01"):
        return sales.post_sale(self.con, self.session.user, request_key=key, customer_id=self.customer,
                               lines=[SaleLineIn(self.ids[code], qty, 200000)], sale_date=day,
                               payments=[Payment("cash", 200000 * qty, received=200000 * qty)])


@require_qt()
class PosWarrantyFlowTest(WarrantyUiFixture):
    def test_three_batteries_with_distinct_serials_post_and_record_against_their_lines(self):
        form = self.page()
        rows = [self.add(form, c) for c in ("BT-A", "BT-B", "BT-C")]
        for row, serial in zip(rows, ("sn-001", "sn-002", "sn-003"), strict=True):
            self.entries_for(form, row, serial)
        self.post(form)
        self.assertIsNotNone(form.posted, form.notice.text())
        self.assertEqual(self.warranty_rows(), [
            ("SN-001", 1, self.ids["BT-A"], "manual", "ضمان المصنع", None),
            ("SN-002", 2, self.ids["BT-B"], "manual", "ضمان المصنع", None),
            ("SN-003", 3, self.ids["BT-C"], "manual", "ضمان المصنع", None)])
        self.assertEqual({f.serial for f in warranties.for_sale(self.con, form.posted.id)},
                         {"SN-001", "SN-002", "SN-003"})
        self.assertEqual(form.notice.text(), "")

    def test_duplicate_serial_inside_the_invoice_is_refused_before_posting(self):
        form = self.page()
        first, second = self.add(form, "BT-A"), self.add(form, "BT-B")
        self.entries_for(form, first, "dup-1")
        self.entries_for(form, second, "DUP-1")
        before = self.snapshot()
        self.post(form)
        self.assertIsNone(form.posted)
        self.assertIn("مكرر", form.notice.text())
        self.assertIn("الصنف 2", form.notice.text())
        self.assertEqual((self.sale_count(), self.snapshot()), (0, before))
        self.assertEqual(self.warranty_rows(), [])
        self.entries_for(form, second, "dup-2")           # correcting the serial lets it post
        self.post(form)
        self.assertIsNotNone(form.posted, form.notice.text())
        self.assertEqual(len(self.warranty_rows()), 2)

    def test_active_serial_of_an_earlier_invoice_is_refused_before_posting(self):
        earlier = self.engine_sale()
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (earlier.id,)).fetchone()[0]
        warranties.record(self.con, self.session.user, sale_line_id=line, entries=[
            warranties.Entry("OLD-1", "2026-12-01", "2999-12-01")])
        form = self.page()
        row = self.add(form, "BT-A")
        self.entries_for(form, row, "old-1")
        self.post(form)
        self.assertIsNone(form.posted)
        self.assertIn("بضمان فعال", form.notice.text())
        self.assertEqual(self.sale_count(), 1)
        form.set_row_warranty(row, [])                    # clearing the serial lets the plain sale through
        self.post(form)
        self.assertIsNotNone(form.posted, form.notice.text())
        self.assertEqual(len(self.warranty_rows()), 1)

    def test_an_unticked_unit_posts_a_plain_sale_with_the_same_accounting_as_one_with_warranty(self):
        form = self.page()
        row = self.add(form, "BT-A")
        dialog = self.dialog_for(form, row)
        dialog.units[0].setChecked(False)
        dialog.save()
        self.assertEqual(dialog.entries, [])
        form.set_row_warranty(row, dialog.entries)
        self.post(form)
        plain = form.posted
        self.assertEqual(self.warranty_rows(), [])
        row = self.add(form, "BT-A")
        self.entries_for(form, row, "ACC-1")
        self.post(form)
        self.assertEqual(len(self.warranty_rows()), 1)
        self.assertEqual(self.shape(plain.id), self.shape(form.posted.id))
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_ticked_units_post_with_internal_numbers_searchable_and_printed_and_a_retry_adds_nothing(self):
        from morv.infra import sale_view
        from morv.ui import printing
        from morv.ui.warranty_dialogs import WarrantySearchDialog, record_posted
        form = self.page()
        row = self.add(form, "BT-A")
        row["qty_spin"].setValue(2)
        dialog = self.dialog_for(form, row)
        dialog.amount.setValue(12)
        dialog.serials[0].setText("maker-9")                      # the maker's serial is optional; unit 2 has none
        dialog.save()
        self.assertEqual([e["serial"] for e in dialog.entries], ["MAKER-9", ""])
        form.set_row_warranty(row, dialog.entries)
        key = form._request_key
        self.post(form)
        self.assertIsNotNone(form.posted, form.notice.text())
        numbers = self.con.execute("SELECT warranty_no, maker_serial FROM battery_warranties ORDER BY id").fetchall()
        self.assertEqual(numbers, [("WR-000001", "MAKER-9"), ("WR-000002", None)])
        plan = [(1, [warranties.Entry(e["serial"], e["start"], e["end"], e["terms"]) for e in dialog.entries])]
        self.assertIsNone(record_posted(self.session, form.posted.id, plan, key))      # same invoice key: no new rows
        self.assertEqual(self.con.execute("SELECT count(*) FROM battery_warranties").fetchone()[0], 2)
        search = WarrantySearchDialog(self.session, parent=form, query="wr-000002")
        self.addCleanup(search.deleteLater)
        self.assertEqual([f.warranty_no for f in search.model.rows], ["WR-000002"])
        doc = printing.sale_document(sale_view.get_sale(self.con, form.posted.id), shop=None)
        self.assertIn("WR-000001", doc.lines[0].detail)
        self.assertIn("WR-000002", doc.lines[0].detail)
        first = self.con.execute("SELECT id FROM battery_warranties WHERE warranty_no='WR-000001'").fetchone()[0]
        line_id = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (form.posted.id,)).fetchone()[0]
        sale_returns.post_return(self.con, self.session.user, request_key="ret-reprint-0001", sale_id=form.posted.id,
                                 reason="عيب", return_date=self.pos_today(), lines=[ReturnLineIn(line_id, 1, "sound")],
                                 close_warranties=(first,))
        again = printing.sale_document(sale_view.get_sale(self.con, form.posted.id), shop=None).lines[0].detail
        self.assertIn("WR-000001 (مرتجع)", again)                  # the original invoice keeps its history after a return
        self.assertIn("WR-000002", again)
        self.assertNotIn("WR-000002 (مرتجع)", again)

    def test_the_duration_drives_the_end_date_from_an_editable_invoice_start(self):
        form = self.page()
        row = self.add(form, "BT-A")
        dialog = self.dialog_for(form, row)
        today = self.pos_today()
        self.assertEqual(dialog.start.text(), today)                      # invoice date by default
        dialog.amount.setValue(6)                                         # month is the default unit
        self.assertEqual(dialog.end.text(), warranties.add_months(today, 6))
        dialog.unit.setCurrentIndex(dialog.unit.findData("year"))
        self.assertEqual(dialog.end.text(), warranties.end_for(today, 6, "year"))
        dialog.unit.setCurrentIndex(dialog.unit.findData("day"))
        dialog.amount.setValue(30)
        self.assertEqual(dialog.end.text(), warranties.end_for(today, 30, "day"))
        dialog.start.setText("2099-01-31")                                # the start stays editable
        dialog.unit.setCurrentIndex(dialog.unit.findData("month"))
        dialog.amount.setValue(1)
        self.assertEqual(dialog.end.text(), "2099-02-28")
        dialog.start.setText("2099-03-31")                                # a new start moves the end
        self.assertEqual(dialog.end.text(), "2099-04-30")

    def test_a_custom_period_keeps_both_dates_manual_and_typing_an_end_selects_it(self):
        form = self.page()
        dialog = self.dialog_for(form, self.add(form, "BT-A"))
        dialog.amount.setValue(3)
        dialog.end.setText("2099-05-05")                                  # by hand: becomes a custom period
        self.assertEqual(dialog.unit.currentData(), "custom")
        self.assertFalse(dialog.amount.isEnabled())
        dialog.start.setText("2099-01-01")
        self.assertEqual(dialog.end.text(), "2099-05-05")                 # nothing recalculates it
        dialog.serials[0].setText("cus-001")
        dialog.save()
        self.assertEqual((dialog.entries[0]["start"], dialog.entries[0]["end"]), ("2099-01-01", "2099-05-05"))

    def test_the_item_suggestion_still_applies_and_keeps_its_item_source(self):
        self.con.execute("INSERT INTO item_attrs (item_id, field_key, value) VALUES (?, 'war', '18')",
                         (self.ids["BT-A"],))
        form = self.page()
        dialog = self.dialog_for(form, self.add(form, "BT-A"))
        dialog.apply_suggestion()
        self.assertEqual((dialog.amount.value(), dialog.unit.currentData()), (18, "month"))
        dialog.serials[0].setText("sug-001")
        dialog.save()
        self.assertEqual(dialog.entries[0]["source"], "item")
        dialog.amount.setValue(20)                                        # changing the duration drops the item source
        dialog.save()
        self.assertEqual(dialog.entries[0]["source"], "manual")

    def test_clearing_the_duration_clears_the_end_date_and_nothing_stale_is_saved(self):
        form = self.page()
        dialog = self.dialog_for(form, self.add(form, "BT-A"))
        dialog.amount.setValue(6)
        self.assertNotEqual(dialog.end.text(), "")
        dialog.amount.setValue(0)
        self.assertEqual(dialog.end.text(), "")
        dialog.serials[0].setText("clr-001")
        dialog.save()
        self.assertIsNone(dialog.entries)
        self.assertIn("حدّد", dialog.notice.text())

    def test_a_long_saved_period_reopens_with_its_real_duration_and_follows_the_start(self):
        from morv.ui.warranty_dialogs import WarrantyEntryDialog
        form = self.page()
        saved = [self.entry("lng-001", "2026-03-15", "2037-03-15")]               # 11 years
        dialog = WarrantyEntryDialog(self.con, item_name="x", capacity=1, sale_day="2026-03-15", existing=saved,
                                     parent=form)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual((dialog.amount.value(), dialog.unit.currentData()), (11, "year"))
        dialog.start.setText("2026-03-20")
        self.assertEqual(dialog.end.text(), "2037-03-20")
        odd = [self.entry("lng-002", "2026-03-15", "2150-01-01")]                  # beyond any duration: custom
        other = WarrantyEntryDialog(self.con, item_name="x", capacity=1, sale_day="2026-03-15", existing=odd,
                                    parent=form)
        self.addCleanup(other.deleteLater)
        self.assertEqual(other.unit.currentData(), "custom")
        other.start.setText("2026-03-20")
        self.assertEqual(other.end.text(), "2150-01-01")

    def test_reopening_a_saved_period_shows_its_duration(self):
        from morv.ui.warranty_dialogs import WarrantyEntryDialog
        form = self.page()
        today = self.pos_today()
        saved = [self.entry("re-001", today, warranties.add_months(today, 24))]
        dialog = WarrantyEntryDialog(self.con, item_name="x", capacity=1, sale_day=today, existing=saved, parent=form)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual((dialog.amount.value(), dialog.unit.currentData()), (2, "year"))
        odd = [self.entry("re-002", today, warranties.end_for(today, 45, "day"))]
        other = WarrantyEntryDialog(self.con, item_name="x", capacity=1, sale_day=today, existing=odd, parent=form)
        self.addCleanup(other.deleteLater)
        self.assertEqual((other.amount.value(), other.unit.currentData()), (45, "day"))

    def dialog_for(self, form, row):
        from morv.ui.warranty_dialogs import WarrantyEntryDialog
        dialog = WarrantyEntryDialog(
            self.con, item_name=row["name"], capacity=row["qty_spin"].value(), sale_day=self.pos_today(),
            months=warranties.default_months(self.con, row["item_id"]), parent=form)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_the_items_recorded_months_are_only_a_suggestion_until_confirmed(self):
        self.con.execute("INSERT INTO item_attrs (item_id, field_key, value) VALUES (?, 'war', '12')",
                         (self.ids["BT-A"],))
        form = self.page()
        row = self.add(form, "BT-A")
        dialog = self.dialog_for(form, row)
        self.assertEqual((dialog.start.text(), dialog.end.text()), (self.pos_today(), ""))
        dialog.serials[0].setText("sug-1")
        dialog.save()
        self.assertIsNone(dialog.entries)
        self.assertIn("حدّد", dialog.notice.text())
        dialog.apply_suggestion()
        self.assertEqual(dialog.end.text(), warranties.add_months(self.pos_today(), 12))
        dialog.save()
        self.assertEqual([e["source"] for e in dialog.entries], ["item"])
        manual = self.dialog_for(form, row)
        manual.apply_suggestion()
        manual.serials[0].setText("sug-2")
        manual.end.setText(warranties.add_months(self.pos_today(), 24))
        manual.save()
        self.assertEqual([e["source"] for e in manual.entries], ["manual"])
        # An item with no recorded months offers nothing and fills nothing.
        other = self.dialog_for(form, self.add(form, "BT-B"))
        self.assertFalse(hasattr(other, "suggestion_btn"))
        self.assertEqual((other.start.text(), other.end.text()), (self.pos_today(), ""))

    def test_a_failure_after_posting_keeps_the_sale_and_tells_the_user(self):
        form = self.page()
        self.entries_for(form, self.add(form, "BT-A"), "fail-1")
        with mock.patch.object(warranties, "record_sale", side_effect=warranties.WarrantyError("عطل وهمي")):
            self.post(form)
        self.assertEqual(self.sale_count(), 1)
        self.assertEqual(self.warranty_rows(), [])
        self.assertIn("رُحِّلت الفاتورة", form.notice.text())
        self.assertIn("عطل وهمي", form.notice.text())
        self.assertEqual(form._rows, [])                  # the POS is cleared for the next sale
        self.assertFalse(self.con.in_transaction)

    def test_a_replacement_sale_links_the_closed_warranty_it_replaces(self):
        sale = self.engine_sale(qty=1)
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        old = warranties.record(self.con, self.session.user, sale_line_id=line, entries=[
            warranties.Entry("REP-OLD", "2026-12-01", "2999-12-01")])[0]
        sale_returns.post_return(self.con, self.session.user, request_key="warr-ret-rep1", sale_id=sale.id,
                                 lines=[ReturnLineIn(line, 1, "defective")], reason="عيب في الصنف",
                                 refund_method="cash", return_date="2026-12-02", close_warranties=(old,))
        from morv.ui.warranty_dialogs import WarrantyEntryDialog, replace_choices
        choices = replace_choices(self.con, self.customer)
        self.assertEqual([c[0] for c in choices], [old])
        self.assertEqual(replace_choices(self.con, None), [])
        form = self.page()
        row = self.add(form, "BT-A")
        dialog = WarrantyEntryDialog(self.con, item_name="x", capacity=1, sale_day=self.pos_today(),
                                     choices=choices, parent=form)
        self.addCleanup(dialog.deleteLater)
        dialog.serials[0].setText("rep-new")
        dialog.replaces[0].setCurrentIndex(1)
        dialog.start.setText(self.pos_today())
        dialog.end.setText(warranties.add_months(self.pos_today(), 6))
        dialog.save()
        self.assertEqual(dialog.entries[0]["replaces_id"], old)
        form.set_row_warranty(row, dialog.entries)
        form._pick_customer((self.customer, "عميل وهمي", "01000000011", "retail", "individual", "", 1))
        self.post(form)
        self.assertIsNotNone(form.posted, form.notice.text())
        self.assertEqual([r[5] for r in self.warranty_rows() if r[0] == "REP-NEW"], [old])


@require_qt()
class RegisterAndSearchTest(WarrantyUiFixture):
    def setUp(self):
        super().setUp()
        self.seen = []

    def fake_exec(self, serial):
        def run(dialog):
            dialog.serials[0].setText(serial)
            for unit in dialog.units[1:]:
                unit.setChecked(False)
            dialog.start.setText(dialog.sale_day)
            dialog.end.setText(warranties.add_months(dialog.sale_day, 12))
            dialog.save()
            self.seen.append(dialog.notice.text())
            return dialog.result()
        return run

    def test_registering_on_an_existing_invoice_changes_no_accounting_or_stock(self):
        from morv.ui.warranty_dialogs import WarrantyEntryDialog, register_for_sale
        sale = self.engine_sale(qty=2)
        before = self.snapshot()
        with mock.patch.object(WarrantyEntryDialog, "exec", self.fake_exec("late-1")):
            done = register_for_sale(None, self.session, sale.id)
        self.assertEqual(done, 1)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual([r[0] for r in self.warranty_rows()], ["LATE-1"])
        line = warranties.battery_lines(self.con, sale.id)[0]
        self.assertEqual((line.qty, line.held), (2, 1))
        with mock.patch.object(WarrantyEntryDialog, "exec", self.fake_exec("late-1")), \
                mock.patch("morv.ui.widgets.info"):
            self.assertEqual(register_for_sale(None, self.session, sale.id), 0)
        self.assertIn("بضمان فعال", self.seen[-1])
        self.assertEqual(len(self.warranty_rows()), 1)

    def test_search_by_invoice_serial_and_mobile_shows_status(self):
        from morv.ui.warranty_dialogs import STATUS_LABELS, WarrantySearchDialog
        sale = self.engine_sale(qty=3)
        lines = {f"{ln.line_no}": ln for ln in warranties.battery_lines(self.con, sale.id)}
        line_id = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        ids = warranties.record(self.con, self.session.user, sale_line_id=line_id, entries=[
            warranties.Entry("S-ACT", "2026-12-01", "2999-01-01"), warranties.Entry("S-EXP", "2026-12-01", "2026-12-10"),
            warranties.Entry("S-CLO", "2026-12-01", "2999-01-01")])
        self.assertEqual(len(lines), 1)
        sale_returns.post_return(self.con, self.session.user, request_key="warr-ret-srch", sale_id=sale.id,
                                 lines=[ReturnLineIn(line_id, 1, "sound")], reason="طلب العميل",
                                 refund_method="cash", return_date="2026-12-12", close_warranties=(ids[2],))
        dialog = WarrantySearchDialog(self.session)
        self.addCleanup(dialog.deleteLater)
        statuses = {}
        for query in (sale.number, "s-act", "01000000011", "عميل وهمي"):
            dialog.search.setText(query)
            dialog.run()
            statuses = {f.serial: STATUS_LABELS[f.status] for f in dialog.model.rows}
            self.assertTrue(statuses, query)
        dialog.search.setText(sale.number)
        dialog.run()
        statuses = {f.serial: STATUS_LABELS[f.status] for f in dialog.model.rows}
        self.assertEqual(statuses, {"S-ACT": "ساري", "S-EXP": "منتهٍ", "S-CLO": "مغلق بمرتجع"})
        dialog.search.setText("S-ACT")
        dialog.run()
        self.assertEqual([f.serial for f in dialog.model.rows], ["S-ACT"])
        dialog.view.setCurrentIndex(dialog.model.index(0, 0))      # selectRow needs a laid-out header
        self.assertFalse(dialog.status_chip.isHidden())
        self.assertIn("ساري", dialog.status_chip.text())
        dialog.search.setText("ZZZ-none")
        dialog.run()
        self.assertEqual(dialog.model.rows, [])
        self.assertIn("لا توجد ضمانات", dialog.note.text())

    def test_sales_page_registers_the_warranty_screen_and_the_invoice_action(self):
        from morv.ui.sales_page import SalesPage
        from morv.ui.widgets import dispose
        page = SalesPage(self.session)
        self.addCleanup(dispose, page, self.app)
        page.show()
        self.assertTrue(page.warranty_btn.isEnabled())
        with mock.patch("morv.ui.warranty_dialogs.WarrantySearchDialog") as dialog:
            page.warranty_btn.click()
        dialog.assert_called_once()
        sale = self.engine_sale()
        page.reload(keep_id=sale.id)
        page.show_preview_id(sale.id)
        self.app.processEvents()
        from PySide6.QtWidgets import QMenu
        texts = [a.text() for menu in page.findChildren(QMenu) for a in menu.actions()]
        self.assertTrue(any("تسجيل الضمان" in t for t in texts), texts)


@require_qt()
class ReturnWarrantyTest(WarrantyUiFixture):
    def setUp(self):
        super().setUp()
        self.sale = self.engine_sale(qty=3, day="2026-12-01")
        self.line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (self.sale.id,)).fetchone()[0]
        self.ids_w = warranties.record(self.con, self.session.user, sale_line_id=self.line, entries=[
            warranties.Entry("RT-1", "2026-12-01", "2999-01-01"), warranties.Entry("RT-2", "2026-12-01", "2999-01-01"),
            warranties.Entry("RT-3", "2026-12-01", "2999-01-01")])

    def dialog(self, size=None):
        from morv.ui.sale_return_dialog import SaleReturnDialog
        dlg = SaleReturnDialog(self.session, sale_view.get_sale(self.con, self.sale.id),
                               sale_view.returnable_lines(self.con, self.sale.id),
                               sale_view.refund_methods(self.con, self.sale.id))
        self.addCleanup(dlg.deleteLater)
        dlg.return_date.setText("2026-12-05")
        dlg.reason.setCurrentText("طلب العميل")
        return dlg

    def open_state(self):
        return {r[0]: r[1] for r in self.con.execute("SELECT serial, closed_return_id FROM battery_warranties")}

    def test_only_the_ticked_serials_close_and_a_closed_serial_can_be_sold_again(self):
        dlg = self.dialog()
        self.assertTrue(dlg.warranties.isHidden())
        dlg.model.setData(dlg.model.index(0, dlg.model.QTY), 1)
        self.assertFalse(dlg.warranties.isHidden())
        self.assertEqual(dlg.warranties.selected(), ())               # partial return: nothing ticked
        tick = Qt.ItemDataRole.CheckStateRole
        dlg.warranties.model.setData(dlg.warranties.model.index(1, 0), Qt.CheckState.Checked, tick)
        self.assertEqual(dlg.warranties.selected(), (self.ids_w[1],))
        before = self.snapshot()
        dlg.post()
        self.assertIsNotNone(dlg.posted, dlg.notice.text())
        state = self.open_state()
        self.assertIsNone(state["RT-1"])
        self.assertIsNotNone(state["RT-2"])
        self.assertIsNone(state["RT-3"])
        self.assertEqual(self.snapshot()["sales"], before["sales"])
        warranties.check(self.con, [warranties.Entry("RT-2", "2026-12-06", "2999-01-01")])
        with self.assertRaises(warranties.WarrantyError):
            warranties.check(self.con, [warranties.Entry("RT-1", "2026-12-06", "2999-01-01")])

    def test_returning_the_whole_line_ticks_every_serial_and_too_many_ticks_are_refused(self):
        dlg = self.dialog()
        dlg.model.select_all()
        self.assertEqual(dlg.warranties.selected(), tuple(self.ids_w))
        dlg.model.setData(dlg.model.index(0, dlg.model.QTY), 1)
        self.assertEqual(dlg.warranties.selected(), ())                # no longer a whole-line return
        for row in range(3):
            dlg.warranties.model.setData(dlg.warranties.model.index(row, 0), Qt.CheckState.Checked,
                                         Qt.ItemDataRole.CheckStateRole)
        self.assertEqual(dlg.warranties.selected(), tuple(self.ids_w))
        self.assertIn("أكبر من كمية المرتجع", dlg.warranties.problem())
        dlg.post()
        self.assertIsNone(dlg.posted)
        self.assertEqual(self.open_state(), dict.fromkeys(("RT-1", "RT-2", "RT-3")))
        dlg.model.select_all()
        self.assertEqual(dlg.warranties.selected(), tuple(self.ids_w))
        dlg.post()
        self.assertIsNotNone(dlg.posted, dlg.notice.text())
        self.assertTrue(all(v is not None for v in self.open_state().values()))

    def test_a_partial_return_of_unrecorded_units_waits_for_the_users_confirmation(self):
        mixed = self.engine_sale(key="warr-eng-mixed", qty=3, day="2026-12-02")
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (mixed.id,)).fetchone()[0]
        warranties.record(self.con, self.session.user, sale_line_id=line,
                          entries=[warranties.Entry("MX-1", "2026-12-02", "2999-01-01")])
        from morv.ui.sale_return_dialog import SaleReturnDialog
        dlg = SaleReturnDialog(self.session, sale_view.get_sale(self.con, mixed.id),
                               sale_view.returnable_lines(self.con, mixed.id),
                               sale_view.refund_methods(self.con, mixed.id))
        self.addCleanup(dlg.deleteLater)
        dlg.return_date.setText("2026-12-05")
        dlg.reason.setCurrentText("طلب العميل")
        dlg.model.setData(dlg.model.index(0, dlg.model.QTY), 1)
        box = dlg.warranties._confirm[line]
        self.assertTrue(box.isVisibleTo(dlg.warranties) and not box.isChecked())
        self.assertIn("أكّد", dlg.warranties.problem())
        before = self.snapshot()
        dlg.post()
        self.assertIsNone(dlg.posted)
        self.assertEqual(self.snapshot(), before)
        box.setChecked(True)
        self.assertEqual((dlg.warranties.unnumbered(), dlg.warranties.selected()), ({line: 1}, ()))
        dlg.post()
        self.assertIsNotNone(dlg.posted, dlg.notice.text())
        self.assertIsNone(self.open_state()["MX-1"])        # nothing was closed by assumption

    def test_a_return_without_serial_warranties_posts_exactly_as_before(self):
        plain = self.engine_sale(key="warr-eng-plain", day="2026-12-02")
        from morv.ui.sale_return_dialog import SaleReturnDialog
        dlg = SaleReturnDialog(self.session, sale_view.get_sale(self.con, plain.id),
                               sale_view.returnable_lines(self.con, plain.id),
                               sale_view.refund_methods(self.con, plain.id))
        self.addCleanup(dlg.deleteLater)
        dlg.return_date.setText("2026-12-05")
        dlg.reason.setCurrentText("طلب العميل")
        dlg.model.select_all()
        self.assertTrue(dlg.warranties.isHidden())
        dlg.post()
        self.assertIsNotNone(dlg.posted, dlg.notice.text())
        self.assertEqual(set(self.open_state().values()), {None})


@require_qt()
class WarrantyLayoutTest(WarrantyUiFixture):
    def fits(self, dlg, width, height, info):
        from PySide6.QtCore import QRect
        from unittest.mock import Mock
        from tools.ui_audit import _settle
        screen = Mock()
        screen.availableGeometry.return_value = QRect(0, 0, width, height)
        dlg.show()
        dlg._apply_screen_limits(screen)
        _settle(self.app)
        self.assertLessEqual(dlg.width(), width - 40, info)
        self.assertLessEqual(dlg.height(), height - 60, info)
        if dlg.scroll is not None:
            self.assertLessEqual(dlg.scroll.widget().width(), dlg.scroll.viewport().width(), info)
            self.assertFalse(dlg.scroll.horizontalScrollBar().isVisible(), info)
        footer = dlg.footer.mapTo(dlg, dlg.footer.rect().bottomLeft()).y()
        self.assertLessEqual(footer, dlg.height(), info)
        self.assertTrue(dlg.footer.isVisibleTo(dlg), info)

    def test_dialogs_fit_every_screen_size_in_both_themes(self):
        from morv.ui import theme
        from morv.ui.sale_return_dialog import SaleReturnDialog
        from morv.ui.warranty_dialogs import WarrantyEntryDialog, WarrantySearchDialog
        self.con.execute("INSERT INTO item_attrs (item_id, field_key, value) VALUES (?, 'war', '12')",
                         (self.ids["BT-A"],))
        sale = self.engine_sale(qty=3, day="2026-12-01")
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        warranties.record(self.con, self.session.user, sale_line_id=line, entries=[
            warranties.Entry(f"LY-{i}", "2026-12-01", "2999-01-01") for i in range(3)])
        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            for width, height in SIZES:
                info = (dark, width, height)
                with self.subTest(dialog="entry", info=info):
                    dlg = WarrantyEntryDialog(self.con, item_name="بطارية بيانات طويلة للاختبار 70 أمبير",
                                              capacity=6, sale_day="2026-12-01", months=12,
                                              choices=[(1, "LY-0 — S-1")])
                    self.addCleanup(dlg.deleteLater)
                    self.fits(dlg, width, height, info)
                with self.subTest(dialog="search", info=info):
                    dlg = WarrantySearchDialog(self.session, query="LY-")
                    self.addCleanup(dlg.deleteLater)
                    self.assertEqual(len(dlg.model.rows), 3)
                    self.fits(dlg, width, height, info)
                with self.subTest(dialog="return", info=info):
                    dlg = SaleReturnDialog(self.session, sale_view.get_sale(self.con, sale.id),
                                           sale_view.returnable_lines(self.con, sale.id),
                                           sale_view.refund_methods(self.con, sale.id))
                    self.addCleanup(dlg.deleteLater)
                    dlg.model.setData(dlg.model.index(0, dlg.model.QTY), 1)
                    self.assertFalse(dlg.warranties.isHidden())
                    self.fits(dlg, width, height, info)
                    table = dlg.view
                    self.assertGreater(table.height(), 0, info)
                    self.assertTrue(dlg.post_btn.isVisibleTo(dlg), info)
        theme.apply(self.app, dark=False)

    def test_the_warranty_button_lives_in_the_dot_cell_and_never_hides_the_name_or_the_dot(self):
        for width in (1100, 1500):
            with self.subTest(width=width):
                form = self.page(width, 700)
                battery = self.add(form, "BT-A")
                form.show()
                self.app.processEvents()
                cell = battery["widget"]._invoice_cells[2]
                button, dot = battery["warranty_btn"], battery["dot_btn"]
                self.assertIs(button.parentWidget(), cell)
                self.assertTrue(button.isVisibleTo(form))
                self.assertFalse(dot.isVisibleTo(form), "no usable DOT: the cell shows the warranty alone")
                self.assertTrue(battery["name_lbl"].isVisibleTo(form))
                self.assertNotIn(button.text(), battery["name_lbl"].text())
                form._show_dot(battery, 1, True, "2424")          # a real DOT: both stay available, not clipped
                self.app.processEvents()
                self.app.processEvents()
                self.assertTrue(dot.isVisibleTo(form) and button.isVisibleTo(form))
                self.assertGreaterEqual(cell.width(), max(dot.sizeHint().width(), button.sizeHint().width()))
                self.assertFalse(dot.geometry().intersects(button.geometry()), (dot.geometry(), button.geometry(), cell.size()))

    def test_the_pos_row_button_exists_only_for_batteries_and_fits_the_row(self):
        form = self.page(1024, 640)
        battery, service = self.add(form, "BT-A"), self.add(form, "SV")
        self.assertIn("warranty_btn", battery)
        self.assertNotIn("warranty_btn", service)
        self.assertEqual(battery["warranty"], [])
        self.entries_for(form, battery, "px-1", "px-2")
        self.assertIn("2", battery["warranty_btn"].text())
        self.assertTrue(self.inside_page(form, battery["warranty_btn"]))
        self.assertGreater(battery["warranty_btn"].width(), 0)
