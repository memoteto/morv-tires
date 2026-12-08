"""UX01 guidance messages: facts and next step in refusals, with outcomes unchanged."""
import tempfile
import unittest
from pathlib import Path

from morv.core import costing, guidance
from morv.core.sales_rules import Payment
from morv.infra import ledger, purchasing, sales, treasury, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import transaction
from morv.infra.purchasing import PurchaseLine
from morv.infra.sales import SaleError, SaleLineIn
from morv.infra.treasury import FundingRequired, NeedsConfirmation


class GuidanceDataTest(unittest.TestCase):
    def test_kind_and_layout_are_validated(self):
        with self.assertRaises(ValueError):
            guidance.Guidance("fatal", "ن", "ع")
        with self.assertRaises(ValueError):
            guidance.Guidance("error", "ن", "ع", facts_layout="grid")

    def test_text_keeps_headline_subject_facts_and_action(self):
        g = guidance.Guidance("error", "ن", "العنوان", subject="صنف", facts=(guidance.Fact("أ", "1"),),
                              action="افعل")
        self.assertEqual(g.text(), "العنوان — صنف\nأ: 1\nالإجراء: افعل")


class GuidanceFormatTest(unittest.TestCase):
    def test_title_facts_and_action_are_one_line_each(self):
        text = guidance.guidance("العنوان", ["أ: 1", "ب: 2"], "افعل كذا")
        self.assertEqual(text, "العنوان\nأ: 1\nب: 2\nالإجراء: افعل كذا")

    def test_facts_and_action_are_optional(self):
        self.assertEqual(guidance.guidance("العنوان"), "العنوان")


class CostingShortfallTest(unittest.TestCase):
    def test_fifo_shortfall_carries_requested_and_available(self):
        with self.assertRaises(costing.InsufficientStock) as ctx:
            costing.plan_fifo([(1, 2, 200), (2, 2, 240)], 99)
        self.assertEqual((ctx.exception.requested, ctx.exception.available), (99, 4))

    def test_lot_shortfall_carries_requested_and_available(self):
        with self.assertRaises(costing.InsufficientStock) as ctx:
            costing.plan_lots([(1, 2), (2, 2)], 5)
        self.assertEqual((ctx.exception.requested, ctx.exception.available), (5, 4))


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.con = open_main_db(Path(self.tmp.name) / "g.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.n = 0


class StockShortageMessageTest(_Base):
    def setUp(self):
        super().setUp()
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        sup = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        self.tire = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('tire','TR-1','إطار اختبار','إطار اختبار',20000,18000,16000) RETURNING id").fetchone()[0]
        purchasing.post_invoice(self.con, self.admin, request_key="g-buy-0001", supplier_id=sup,
                                supplier_invoice_no="S-1", invoice_date="2026-11-01",
                                lines=[PurchaseLine(self.tire, 4, 100000, "2024")])

    def counts(self):
        return tuple(self.con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                     for t in ("sales", "sale_lines", "journal_entries", "stock_issues"))

    def test_a_short_sale_says_which_item_how_much_and_what_to_do(self):
        before = self.counts()
        with self.assertRaises(SaleError) as ctx:
            sales.post_sale(self.con, self.admin, request_key="g-sale-0001", customer_id=None,
                            lines=[SaleLineIn(self.tire, 99, 20000)],
                            payments=[Payment("cash", 99 * 20000, received=99 * 20000)], sale_date="2026-11-10")
        text = str(ctx.exception)
        for part in ("السطر 1", "الكمية المتاحة غير كافية", "إطار اختبار", "المتاح: 4", "المطلوب: 99", "العجز: 95", "الإجراء:"):
            self.assertIn(part, text)
        self.assertEqual(self.counts(), before, "the refusal must still write nothing")
        detail = ctx.exception.guidance
        self.assertEqual((detail.kind, detail.window_title, detail.line, detail.item_id),
                         ("error", "تعذّر اعتماد الفاتورة", 1, self.tire))
        self.assertEqual([(f.label, f.value, f.emphasis) for f in detail.facts],
                         [("المتاح", "4", False), ("المطلوب", "99", False), ("العجز", "95", True)])
        self.assertEqual((detail.subject, detail.primary_label), ("إطار اختبار", "مراجعة الكمية"))
        self.assertIn("خفّض الكمية إلى 4", detail.action)


class TreasuryBalanceWarningTest(_Base):
    def setUp(self):
        super().setUp()
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, "2026-11-01", "sale", 901, "رصيد افتتاحي وهمي",
                              [("1110", 350_000, 0), ("4110", 0, 350_000)])

    def move(self, by, **kw):
        self.n += 1
        base = dict(request_key=f"g-move-{self.n:04d}", memo="بيان", money_account="1110", kind="transfer",
                    amount=500_000, other_account="1210")
        base.update(kw)
        return treasury.post_movement(self.con, by, **base)

    def test_the_refusal_names_the_account_balance_request_and_shortfall(self):
        with self.assertRaises(FundingRequired) as ctx:
            self.move(self.admin)
        warning = str(ctx.exception)
        self.assertIn("رصيد الحساب الدافع لا يكفي", warning)
        for part in ("3,500.00", "5,000.00", "1,500.00"):
            self.assertIn(part, warning)
        self.assertEqual(self.con.execute("SELECT count(*) FROM treasury_movements").fetchone()[0], 0)
        detail = ctx.exception.guidance
        self.assertEqual((detail.kind, detail.headline, detail.proceed_label),
                         ("error", "رصيد الصندوق غير كافٍ", ""))
        self.assertEqual([(f.label, f.value, f.emphasis) for f in detail.facts],
                         [("الرصيد المتاح", "3,500.00 ج.م", False), ("المبلغ المطلوب", "5,000.00 ج.م", False),
                          ("العجز", "1,500.00 ج.م", True)])
        with self.assertRaises(FundingRequired):
            self.move(self.admin, confirmed=True)
        self.assertEqual(ledger.account_balance(self.con, "1110"), 350_000)

    def test_other_warnings_travel_with_the_short_cash_guidance(self):
        bank = dict(money_account="1210", other_account="1110")
        self.move(self.admin, confirmed=True, **bank)
        with self.assertRaises(NeedsConfirmation) as ctx:
            self.move(self.admin, **bank)
        self.assertEqual(len(ctx.exception.warnings), 2)
        detail, = ctx.exception.guidances
        self.assertEqual(detail.notes, (ctx.exception.warnings[1],))
        self.assertIn("مماثلة", detail.notes[0])

    def test_a_user_without_treasury_view_gets_no_balance_figures(self):
        helper = users.create_user(self.con, self.admin, "helper", "مساعد", "Helper12345", "cashier")
        users.set_permission(self.con, self.admin, helper.id, "treasury.manage", True)
        with self.assertRaises(FundingRequired) as ctx:
            self.move(helper)
        warning = str(ctx.exception)
        self.assertIn("رصيد الحساب الدافع لا يكفي", warning)
        for figure in ("3,500.00", "1,500.00"):
            self.assertNotIn(figure, warning)
        detail = ctx.exception.guidance
        self.assertEqual(detail.facts, ())
        self.assertEqual(detail.proceed_label, "")
        self.assertNotIn("3,500.00", detail.text())


if __name__ == "__main__":
    unittest.main()
