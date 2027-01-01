"""The purchase views report what came back per invoice: a return adds to it, its reversal takes it away."""
from morv.infra import purchase_returns, purchase_view, purchasing, treasury
from morv.infra.purchase_returns import ReturnLine
from morv.infra.purchasing import PurchaseLine
from tests.test_purchase_input_vat import Base as VatBase
from tests.test_purchasing import Base


class PurchaseViewReturnsTest(Base):
    def line_id(self, item_id) -> int:
        return self.con.execute("SELECT id FROM purchase_lines WHERE item_id=? ORDER BY id DESC",
                                (item_id,)).fetchone()[0]

    def returned_in_list(self, invoice_id) -> int:
        rows = {r[0]: r[6] for r in purchase_view.list_invoices(self.con)}
        return rows[invoice_id]

    def test_an_untouched_invoice_shows_nothing_returned(self):
        inv = self.buy(self.tire, 4, 100000)
        self.assertEqual(0, self.returned_in_list(inv.id))
        self.assertEqual(0, purchase_view.get_invoice(self.con, inv.id).returned)

    def test_a_return_shows_its_value_against_its_own_invoice(self):
        inv = self.buy(self.tire, 4, 100000)
        purchase_returns.post_return(self.con, self.admin, request_key="vret-key-0001", supplier_id=self.sup,
                                     lines=[ReturnLine(self.line_id(self.tire), 3)], reason="عيب تصنيع",
                                     return_date="2026-11-10")
        self.assertEqual(300000, self.returned_in_list(inv.id))
        self.assertEqual(300000, purchase_view.get_invoice(self.con, inv.id).returned)

    def test_reversing_the_return_takes_it_back_off(self):
        inv = self.buy(self.tire, 4, 100000)
        r = purchase_returns.post_return(self.con, self.admin, request_key="vret-key-0002", supplier_id=self.sup,
                                         lines=[ReturnLine(self.line_id(self.tire), 3)], reason="عيب تصنيع",
                                         return_date="2026-11-10")
        purchase_returns.reverse_return(self.con, self.admin, request_key="vrev-key-0002", return_id=r.id,
                                        reason="المورد رفض الاستلام")
        self.assertEqual(0, self.returned_in_list(inv.id), "a reversed return must not keep counting")
        self.assertEqual(0, purchase_view.get_invoice(self.con, inv.id).returned)

    def test_a_return_counts_only_against_the_invoice_it_came_from(self):
        first = self.buy(self.tire, 4, 100000)
        line = self.line_id(self.tire)
        second = self.buy(self.tire, 2, 100000)
        purchase_returns.post_return(self.con, self.admin, request_key="vret-key-0003", supplier_id=self.sup,
                                     lines=[ReturnLine(line, 1)], reason="عيب تصنيع", return_date="2026-11-10")
        self.assertEqual(100000, self.returned_in_list(first.id))
        self.assertEqual(0, self.returned_in_list(second.id), "the other invoice of the same item is untouched")


class PurchaseViewSettlementTest(Base):
    """Returned and net figures follow what the supplier actually credited, with the gap to book value shown."""

    def line_id(self, item_id) -> int:
        return self.con.execute("SELECT id FROM purchase_lines WHERE item_id=? ORDER BY id DESC",
                                (item_id,)).fetchone()[0]

    def figures(self, invoice_id):
        row = next(r for r in purchase_view.list_invoices(self.con) if r[0] == invoice_id)
        view = purchase_view.get_invoice(self.con, invoice_id)
        table = purchase_view.invoice_document(self.con, invoice_id, include_returns=True)[2]
        doc = {c[0]: c[-1] for _k, c in table.rows}
        self.assertEqual(row[6], view.returned)
        return view, doc

    def test_a_short_settlement_is_shown_as_its_own_difference_and_the_net_matches_what_is_owed(self):
        inv = self.buy(self.tire, 10, 100000)
        purchase_returns.post_return(self.con, self.admin, request_key="vset-key-0001", supplier_id=self.sup,
                                     lines=[ReturnLine(self.line_id(self.tire), 5)], reason="عيب تصنيع",
                                     return_date="2026-11-10", settlement_amount=400000,
                                     settlement_reason="خصم متفق عليه")
        view, doc = self.figures(inv.id)
        owed = treasury.supplier_owed(self.con, self.sup)
        self.assertEqual(owed, 600000)
        self.assertEqual((view.returned, view.returned_book, view.settlement_difference), (400000, 500000, -100000))
        self.assertEqual(view.total - view.returned, owed)
        self.assertEqual(doc["إجمالي المرتجعات المثبتة"], 500000)
        self.assertEqual(doc["فرق التسوية عن القيمة الدفترية"], -100000)
        self.assertEqual(doc["اعتماد المورد الفعلي"], 400000)
        self.assertEqual(doc["الصافي بعد المرتجعات"], owed)

    def test_a_return_at_book_value_adds_no_difference_rows(self):
        inv = self.buy(self.tire, 4, 100000)
        purchase_returns.post_return(self.con, self.admin, request_key="vset-key-0002", supplier_id=self.sup,
                                     lines=[ReturnLine(self.line_id(self.tire), 3)], reason="عيب تصنيع",
                                     return_date="2026-11-10")
        view, doc = self.figures(inv.id)
        self.assertEqual((view.returned, view.returned_book, view.settlement_difference), (300000, 300000, 0))
        self.assertNotIn("فرق التسوية عن القيمة الدفترية", doc)
        self.assertEqual(doc["الصافي بعد المرتجعات"], treasury.supplier_owed(self.con, self.sup))

    def test_a_zero_settlement_still_shows_the_return_and_leaves_the_whole_invoice_owed(self):
        inv = self.buy(self.tire, 4, 100000)
        purchase_returns.post_return(self.con, self.admin, request_key="vset-key-0003", supplier_id=self.sup,
                                     lines=[ReturnLine(self.line_id(self.tire), 2)], reason="عيب تصنيع",
                                     return_date="2026-11-10", settlement_amount=0, settlement_reason="لا اعتماد")
        view, doc = self.figures(inv.id)
        self.assertEqual((view.returned, view.returned_book), (0, 200000))
        self.assertEqual(doc["الصافي بعد المرتجعات"], treasury.supplier_owed(self.con, self.sup))
        self.assertEqual(doc["فرق التسوية عن القيمة الدفترية"], -200000)

    def test_reversing_a_short_settlement_return_clears_every_figure(self):
        inv = self.buy(self.tire, 10, 100000)
        r = purchase_returns.post_return(self.con, self.admin, request_key="vset-key-0004", supplier_id=self.sup,
                                         lines=[ReturnLine(self.line_id(self.tire), 5)], reason="عيب تصنيع",
                                         return_date="2026-11-10", settlement_amount=400000,
                                         settlement_reason="خصم متفق عليه")
        purchase_returns.reverse_return(self.con, self.admin, request_key="vset-rev-0004", return_id=r.id,
                                        reason="رفض المورد")
        view = purchase_view.get_invoice(self.con, inv.id)
        self.assertEqual((view.returned, view.returned_book, view.settlement_difference), (0, 0, 0))

    def test_a_return_over_two_invoices_never_splits_its_settlement_gap(self):
        first = self.buy(self.tire, 3, 100000)
        line_a = self.line_id(self.tire)
        second = self.buy(self.tire, 4, 100000)
        line_b = self.line_id(self.tire)
        r = purchase_returns.post_return(self.con, self.admin, request_key="vset-key-0005", supplier_id=self.sup,
                                         lines=[ReturnLine(line_a, 1), ReturnLine(line_b, 2)], reason="عيب تصنيع",
                                         return_date="2026-11-10", settlement_amount=299999,
                                         settlement_reason="خصم متفق عليه")
        a, b = (purchase_view.get_invoice(self.con, i.id) for i in (first, second))
        # at book value, with the unallocated gap of the whole return named, never an estimated share of it
        self.assertEqual((a.returned, a.returned_book, a.settlement_difference), (100000, 100000, 0))
        self.assertEqual((b.returned, b.returned_book, b.settlement_difference), (200000, 200000, 0))
        self.assertEqual((a.unallocated_difference, b.unallocated_difference), (-1, -1))
        table = purchase_view.invoice_document(self.con, first.id, include_returns=True)[2]
        self.assertTrue(any("غير موزع" in c[0] for _k, c in table.rows))
        row = next(x for x in purchase_view.list_invoices(self.con) if x[0] == first.id)
        self.assertEqual((row[6], row[7], row[8]), (100000, 100000, -1))
        purchase_returns.reverse_return(self.con, self.admin, request_key="vset-rev-0005", return_id=r.id,
                                        reason="رفض المورد")
        self.assertEqual(purchase_view.get_invoice(self.con, first.id).unallocated_difference, 0)

    def test_a_single_invoice_return_has_nothing_unallocated(self):
        inv = self.buy(self.tire, 10, 100000)
        purchase_returns.post_return(self.con, self.admin, request_key="vset-key-0006", supplier_id=self.sup,
                                     lines=[ReturnLine(self.line_id(self.tire), 5)], reason="عيب تصنيع",
                                     return_date="2026-11-10", settlement_amount=400000,
                                     settlement_reason="خصم متفق عليه")
        self.assertEqual(purchase_view.get_invoice(self.con, inv.id).unallocated_difference, 0)


class PurchaseViewVatSettlementTest(VatBase):
    def test_a_fully_returned_vat_invoice_shows_net_zero_like_the_ledger(self):
        self.enable_tax()
        inv = self.buy(self.item(), 10, 100000, rate=1400, deductible=True)
        line = self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (inv.id,)).fetchone()[0]
        purchase_returns.post_return(self.con, self.admin, request_key="vvat-key-0001", supplier_id=self.sup,
                                     lines=[ReturnLine(line, 10)], reason="مرتجع كامل", return_date="2026-11-28")
        view = purchase_view.get_invoice(self.con, inv.id)
        self.assertEqual(inv.total, 1140000)
        self.assertEqual(treasury.supplier_owed(self.con, self.sup), 0)
        self.assertEqual((view.returned, view.returned_book, view.total - view.returned), (1140000, 1140000, 0))
        self.assertEqual(next(r for r in purchase_view.list_invoices(self.con) if r[0] == inv.id)[6], 1140000)
        doc = {c[0]: c[-1] for _k, c in purchase_view.invoice_document(self.con, inv.id, include_returns=True)[2].rows}
        self.assertEqual((doc["إجمالي المرتجعات المثبتة"], doc["الصافي بعد المرتجعات"]), (1140000, 0))


class PurchaseViewGapCountedOncePerReturnTest(Base):
    """A return's settlement gap belongs to its document once, however many lines the document has."""

    def two_item_invoice(self, qty=(1, 1)):
        self.n += 1
        inv = purchasing.post_invoice(
            self.con, self.admin, request_key=f"gap-buy-{self.n:04d}", supplier_id=self.sup,
            supplier_invoice_no=f"G-{self.n}", invoice_date="2026-11-01",
            lines=[PurchaseLine(self.tire, qty[0], 100000, "2324"), PurchaseLine(self.tire2, qty[1], 100000, "2324")])
        lines = [r[0] for r in self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=? ORDER BY line_no",
                                                (inv.id,))]
        return inv, lines

    def send(self, lines, qtys, settlement=None, key="gap-ret"):
        self.n += 1
        extra = {} if settlement is None else dict(settlement_amount=settlement, settlement_reason="خصم متفق عليه")
        return purchase_returns.post_return(
            self.con, self.admin, request_key=f"{key}-{self.n:04d}", supplier_id=self.sup,
            lines=[ReturnLine(line, q) for line, q in zip(lines, qtys, strict=True)], reason="عيب تصنيع",
            return_date="2026-11-10", **extra)

    def owed(self):
        return treasury.supplier_owed(self.con, self.sup)

    def test_two_item_invoice_settled_at_1800_of_2000_has_net_200(self):
        inv, lines = self.two_item_invoice()
        self.send(lines, (1, 1), settlement=180000)
        v = purchase_view.get_invoice(self.con, inv.id)
        self.assertEqual((v.returned, v.returned_book, v.settlement_difference), (180000, 200000, -20000))
        self.assertEqual((v.total - v.returned, self.owed()), (20000, 20000))
        row = next(r for r in purchase_view.list_invoices(self.con) if r[0] == inv.id)
        self.assertEqual((row[6], row[7], row[8]), (180000, 200000, 0))

    def test_partial_returns_of_three_lines_and_several_returns_count_each_gap_once(self):
        inv, lines = self.two_item_invoice(qty=(4, 3))
        third = self.buy(self.battery, 2, 50000)
        lines3 = lines + [self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (third.id,)).fetchone()[0]]
        first = self.send(lines3[:2], (2, 1), settlement=299000)      # book 300000, gap -1000
        self.send(lines3[:2], (1, 1), settlement=200500)              # book 200000, gap +500
        self.send(lines3[:1], (1,), settlement=100000)                # at book
        v = purchase_view.get_invoice(self.con, inv.id)
        self.assertEqual((v.returned_book, v.settlement_difference), (600000, -500))
        self.assertEqual(v.total - v.returned, 700000 - 599500)
        self.assertEqual(self.owed() - (third.total), v.total - v.returned)
        purchase_returns.reverse_return(self.con, self.admin, request_key="gap-rev-0001", return_id=first.id,
                                        reason="رفض المورد")
        v = purchase_view.get_invoice(self.con, inv.id)
        self.assertEqual((v.returned_book, v.settlement_difference), (300000, 500))
        self.assertEqual(self.owed() - third.total, v.total - v.returned)

    def test_reversing_the_only_return_restores_the_invoice_view(self):
        inv, lines = self.two_item_invoice()
        r = self.send(lines, (1, 1), settlement=180000)
        purchase_returns.reverse_return(self.con, self.admin, request_key="gap-rev-0002", return_id=r.id,
                                        reason="رفض المورد")
        v = purchase_view.get_invoice(self.con, inv.id)
        self.assertEqual((v.returned, v.returned_book, v.unallocated_difference, v.total - v.returned),
                         (0, 0, 0, 200000))
        self.assertEqual(self.owed(), 200000)

    def test_a_return_over_two_invoices_keeps_the_ledger_reconciled_through_the_unallocated_gap(self):
        first, lines_a = self.two_item_invoice()
        second, lines_b = self.two_item_invoice()
        r = self.send([lines_a[0], lines_a[1], lines_b[0]], (1, 1, 1), settlement=270000)   # book 300000
        a, b = (purchase_view.get_invoice(self.con, i.id) for i in (first, second))
        self.assertEqual((a.returned, b.returned), (200000, 100000))
        self.assertEqual((a.unallocated_difference, b.unallocated_difference), (-30000, -30000))
        # nets are at book value; owed = nets minus the one return's gap (credit minus book value), counted once
        self.assertEqual((a.total - a.returned) + (b.total - b.returned) - a.unallocated_difference, self.owed())
        purchase_returns.reverse_return(self.con, self.admin, request_key="gap-rev-0003", return_id=r.id,
                                        reason="رفض المورد")
        a, b = (purchase_view.get_invoice(self.con, i.id) for i in (first, second))
        self.assertEqual((a.returned, a.unallocated_difference, b.returned, b.unallocated_difference), (0, 0, 0, 0))
        self.assertEqual((a.total - a.returned) + (b.total - b.returned), self.owed())


class PurchaseViewVatGapOnceTest(VatBase):
    def test_vat_two_line_return_short_by_a_credit_note_gap_is_counted_once(self):
        self.enable_tax()
        items = [self.item(), self.item()]
        inv = purchasing.post_invoice(
            self.con, self.admin, request_key="gapvat-buy-01", supplier_id=self.sup, supplier_invoice_no="V-1",
            invoice_date="2026-11-01", lines=[PurchaseLine(i, 1, 100000, "2324", input_tax_rate=1400,
                                                           input_tax_deductible=True) for i in items])
        lines = [r[0] for r in self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=? ORDER BY line_no",
                                                (inv.id,))]
        purchase_returns.post_return(
            self.con, self.admin, request_key="gapvat-ret-01", supplier_id=self.sup,
            lines=[ReturnLine(line, 1, 14000) for line in lines], reason="عيب تصنيع", return_date="2026-11-10",
            settlement_amount=220000, settlement_reason="خصم متفق عليه", credit_note_ref="CN-1")
        v = purchase_view.get_invoice(self.con, inv.id)
        self.assertEqual((inv.total, v.returned_book, v.returned, v.settlement_difference),
                         (228000, 228000, 220000, -8000))
        self.assertEqual((v.total - v.returned, treasury.supplier_owed(self.con, self.sup)), (8000, 8000))


class PurchaseDocumentRowsTest(Base):
    """The supplier-statement document separates line amount from discount and drops empty optional rows."""

    def test_the_line_amount_is_its_own_column_and_zero_optional_rows_are_dropped(self):
        inv = self.buy(self.tire, 4, 100000)
        table = purchase_view.invoice_document(self.con, inv.id)[2]
        self.assertEqual(("الصنف / البيان", "DOT", "الكمية", "سعر الوحدة", "الخصم", "المبلغ"), table.headers)
        kind, line = table.rows[0]
        self.assertEqual("line", kind)
        self.assertEqual((400000, None), (line[5], line[4]), "a zero discount is blank, never the line amount")
        labels = [cells[0] for _k, cells in table.rows]
        for label in ("خصم الأصناف", "خصم الفاتورة", "الشحن المثبت", "ضريبة الفاتورة"):
            self.assertNotIn(label, labels)
        self.assertEqual(["إجمالي الأصناف قبل الخصم", "إجمالي المستند المرحّل"], labels[1:])
        self.assertEqual(400000, table.rows[-1][1][-1])
        self.assertEqual((1, 2, 3), table.centered, "DOT, quantity and unit price print centred")
