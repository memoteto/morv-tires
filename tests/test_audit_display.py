"""Verify known audit display formats without interpreting arbitrary historical text."""
import unittest

from morv.core.text import ltr
from morv.ui.audit_display import detail_text


class AuditDisplayTest(unittest.TestCase):
    def test_journal_references_are_not_money(self):
        for source, label in (("sale", "فاتورة بيع"), ("sale_return", "مرتجع بيع"),
                              ("customer_receipt", "سند قبض عميل"), ("installment_payment", "تحصيل قسط")):
            with self.subTest(source=source):
                self.assertEqual(detail_text("journal.post", f"{source}#123456"),
                                 f"{label} — الرقم الداخلي {ltr('123456')}")

    def test_money_and_quantities_are_distinct(self):
        self.assertEqual(detail_text("installment.contract", "IC-2026-000001 · 644000 · 10"),
                         f"{ltr('IC-2026-000001')} · إجمالي العقد: {ltr('6,440.00')} ج.م · عدد الشهور: {ltr('10')}")
        self.assertEqual(detail_text("cash.close", "CC-2026-000001 · فرق -125"),
                         f"{ltr('CC-2026-000001')} · الفرق: {ltr('-1.25')} ج.م")
        self.assertEqual(detail_text("sale.return", "SR-000001 · 130000 · طلب العميل · 11111"),
                         f"{ltr('SR-000001')} · إجمالي المرتجع: {ltr('1,300.00')} ج.م · طلب العميل · 11111")

    def test_unknown_and_malformed_payloads_are_preserved(self):
        for action, detail in (("unknown.event", "100000 · 2"), ("sale.post", "SI-000007 · unknown"),
                               ("journal.post", "legacy_source#3"), ("supplier.create", "مورد · 01000000000"),
                               ("stock.issue", "صنف 2 · 1"), ("sale.post", "تفاصيل حرة 100000")):
            with self.subTest(action=action, detail=detail):
                self.assertEqual(detail_text(action, detail), detail)
