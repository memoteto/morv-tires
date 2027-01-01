"""Verify known audit display formats without interpreting arbitrary historical text."""
import ast
import itertools
import json
import unittest
from pathlib import Path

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

    def test_belated_closing_detail_shows_the_difference_in_money(self):
        late = "إقفال متأخر لتاريخ"
        for piasters, money in (("-5000", "-50.00"), ("0", "0.00"), ("1250", "12.50")):
            with self.subTest(difference=piasters):
                self.assertEqual(detail_text("cash.close", f"CC-2026-000003 · فرق {piasters} · {late} 2026-01-03"),
                                 f"{ltr('CC-2026-000003')} · الفرق: {ltr(money)} ج.م · {late} {ltr('2026-01-03')}")

    def test_only_the_closing_writes_a_belated_suffix_with_a_real_date(self):
        late = "إقفال متأخر لتاريخ"
        for action, detail in (("safe.count", f"SC-2026-000003 · فرق -5000 · {late} 2026-01-03"),
                               ("cash.close", f"CC-2026-000003 · فرق -5000 · {late} 3/1/2026"),
                               ("cash.close", "CC-2026-000003 · فرق -5000 · ملاحظة أخرى")):
            with self.subTest(action=action, detail=detail):
                self.assertEqual(detail_text(action, detail), detail)

    def test_unknown_and_malformed_payloads_are_preserved(self):
        for action, detail in (("unknown.event", "100000 · 2"), ("sale.post", "SI-000007 · unknown"),
                               ("journal.post", "legacy_source#3"), ("supplier.create", "مورد · 01000000000"),
                               ("stock.issue", "صنف 2 · 1"), ("sale.post", "تفاصيل حرة 100000")):
            with self.subTest(action=action, detail=detail):
                self.assertEqual(detail_text(action, detail), detail)


    def test_structured_quote_details_are_arabic_and_preserve_values(self):
        cases = (
            ("rfq.open", {"revision": 1, "reason": ""}, "الإصدار الأول"),
            ("rfq.cancelled", {"revision": 3, "reason": "طلب المالك"}, f"الإصدار: {ltr(3)} · السبب: طلب المالك"),
            ("rfq.quote.save", {"previous": None, "reason": ""}, "تسجيل عرض جديد"),
            ("rfq.quote.save", {"previous": 15, "reason": "تعديل السعر"},
             f"تحديث العرض · مرجع الإصدار السابق: {ltr(15)} · السبب: تعديل السعر"),
            ("rfq.award", {"request": 3, "method": "manual", "economic": 123450, "shortfalls": 2},
             f"رقم الطلب الداخلي: {ltr(3)} · اختيار يدوي · التكلفة الاقتصادية: {ltr('1,234.50')} ج.م"
             f" · بنود العجز: {ltr(2)}"),
            ("rfq.award.cancel", {"lines": 2, "reason": "إلغاء"},
             f"عدد البنود: {ltr(2)} · السبب: إلغاء"),
            ("rfq.purchase", {"invoice": 10, "quote": 4, "lines": 2},
             f"رقم فاتورة الشراء الداخلي: {ltr(10)} · رقم العرض الداخلي: {ltr(4)} · عدد بنود الاستلام: {ltr(2)}"),
            ("rfq.availability", {"mode": "balance", "quantity": 4, "reason": "تأكيد المورد"},
             f"تأكيد الرصيد المتاح · الكمية: {ltr(4)} · السبب: تأكيد المورد"),
            ("rfq.availability", {"mode": "add", "quantity": 5, "reason": "كمية إضافية"},
             f"إضافة كمية متاحة · الكمية: {ltr(5)} · السبب: كمية إضافية"),
            ("sale.quote.save", {"revision": 2, "reason": ""}, f"الإصدار: {ltr(2)}"),
        )
        for action, payload, expected in cases:
            with self.subTest(action=action, payload=payload):
                raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
                self.assertEqual(detail_text(action, raw), expected)
        for state in ("sent", "accepted", "rejected", "cancelled"):
            with self.subTest(state=state):
                self.assertEqual(detail_text("sale.quote." + state, '{"revision_id":7,"reason":"تجربة"}'),
                                 f"مرجع الإصدار: {ltr(7)} · السبب: تجربة")

    def test_quote_storage_details_keep_revision_event_and_reason(self):
        from morv.ui.audit_display import EXTRA_ACTIONS

        for action, label in (("archive", "أرشفة عرض السعر"), ("trash", "نقل عرض السعر إلى المحذوفات"),
                              ("restore", "استعادة عرض السعر")):
            with self.subTest(action=action):
                key = "sale.quote." + action
                self.assertEqual(EXTRA_ACTIONS[key], label)
                raw = '{"revision_id":7,"reason":"تجربة","storage_event_id":12}'
                self.assertEqual(detail_text(key, raw),
                                 f"مرجع الإصدار: {ltr(7)} · مرجع عملية النقل: {ltr(12)} · السبب: تجربة")
                invalid = '{"revision_id":7,"reason":"تجربة","storage_event_id":true}'
                self.assertEqual(detail_text(key, invalid), invalid)

    def test_whatsapp_attempt_keeps_reference_and_only_the_saved_phone_suffix(self):
        raw = '{"document_id":9,"reference":"IC-2026-000001 / 2","row_no":2,"phone_suffix":"0011"}'
        expected = (f"المرجع: {ltr('IC-2026-000001 / 2')} · رقم المستند الداخلي: {ltr(9)}"
                    f" · رقم القسط: {ltr(2)} · آخر أربعة أرقام من الهاتف: {ltr('0011')}")
        self.assertEqual(detail_text("whatsapp.contact.installment_reminder", raw), expected)
        raw = '{"document_id":4,"reference":"SI-000004","row_no":null,"phone_suffix":"0011"}'
        self.assertEqual(detail_text("whatsapp.contact.sale", raw),
                         f"المرجع: {ltr('SI-000004')} · رقم المستند الداخلي: {ltr(4)}"
                         f" · آخر أربعة أرقام من الهاتف: {ltr('0011')}")
        self.assertEqual(detail_text("whatsapp.consent.restore", "count=3"),
                         f"عدد الموافقات التي أُبطلت: {ltr(3)}")

    def test_tax_setting_values_are_labelled_without_losing_the_reason(self):
        raw = ("السبب: اختبار | توضيح السبب | tax.enabled: 0 ← 1 | tax.rate: 1400 ← 1200"
               " | tax.installment.enabled: 0 ← 1 | tax.installment.reference_rate: - ← 2700"
               " | tax.installment.reference_date: - ← 2026-11-01"
               " | tax.installment.base: before_tax ← after_tax | تأكيد صريح")
        self.assertEqual(detail_text("tax.settings.change", raw),
                         f"السبب: اختبار | توضيح السبب · ضريبة القيمة المضافة: من غير مفعّلة إلى مفعّلة"
                         f" · نسبة الضريبة: من {ltr('14%')} إلى {ltr('12%')}"
                         f" · ضريبة فوائد التقسيط: من غير مفعّلة إلى مفعّلة"
                         f" · سعر الائتمان والخصم: من غير محدد إلى {ltr('27%')}"
                         f" · تاريخ سريان سعر الخصم: من غير محدد إلى {ltr('2026-11-01')}"
                         " · أساس حساب الحد المعفى: من قبل الضريبة إلى بعد الضريبة · تأكيد صريح")

    def test_other_structured_details_use_the_stored_units(self):
        cases = (
            ("items.fields", "show=?, required=?, print=?, filter=?, show=1, required=0",
             "تعديل الإظهار · تعديل الإلزام · تعديل الطباعة · تعديل التصفية · إظهار الحقل · الحقل غير إلزامي"),
            ("profit.reserve", "1250", f"نسبة الاحتياطي: {ltr('12.5%')}"),
            ("inventory.defective.backfill", "2 · 150050",
             f"عدد البنود: {ltr(2)} · القيمة الدفترية: {ltr('1,500.50')} ج.م"),
            ("installment.interest_recognise", "IC-2026-000001 · 2026-11 · 150050",
             f"{ltr('IC-2026-000001')} · الفترة: {ltr('2026-11')} · الفوائد: {ltr('1,500.50')} ج.م"),
            ("installment.interest_reverse", "IC-2026-000001 · 2026-11 · 150050 · سبب العكس",
             f"{ltr('IC-2026-000001')} · الفترة: {ltr('2026-11')} · الفوائد: {ltr('1,500.50')} ج.م · سبب العكس"),
            ("partner.add", "شريك · 3101 · 3301",
             f"شريك · حساب رأس المال: {ltr('3101')} · الحساب الجاري: {ltr('3301')}"),
            ("customer.update", "عميل · حد الآجل 100000 → 200000",
             f"عميل · حد الآجل: من {ltr('1,000.00')} ج.م إلى {ltr('2,000.00')} ج.م"),
            ("customer.update", "عميل · الموبايل 01011112222 → 01099998888 · تغيير الرقم القومي"
             " · مدة السداد 0 → 30 · حد الآجل 100000 → 200000",
             "عميل · الموبايل 01011112222 → 01099998888 · تغيير الرقم القومي · مدة السداد 0 → 30"
             f" · حد الآجل: من {ltr('1,000.00')} ج.م إلى {ltr('2,000.00')} ج.م"),
            ("supplier.update", "مورد · مدة السداد 0 → 45 · تغيير بيانات التحويل · حد الائتمان 0 → 500000",
             f"مورد · مدة السداد 0 → 45 · تغيير بيانات التحويل · حد الائتمان: من {ltr('0.00')} ج.م"
             f" إلى {ltr('5,000.00')} ج.م"),
            ("customer.create", "عميل · 01000000001 · مدة السداد 0 → 30 · حد الآجل 0 → 200000",
             f"عميل · 01000000001 · مدة السداد 0 → 30 · حد الآجل: من {ltr('0.00')} ج.م إلى {ltr('2,000.00')} ج.م"),
            ("ui.preference", "ui.theme light → dark", "المظهر: من فاتح إلى داكن"),
            ("ui.preference", "ui.theme - → dark", "المظهر: من غير محدد إلى داكن"),
            ("ui.preference", "ui.sidebar_collapsed 0 → 1", "الشريط الجانبي: من مفتوح إلى مطوي"),
            ("ui.preference", "ui.font_family Cairo → Tajawal", "نوع الخط: من Cairo إلى Tajawal"),
            ("item.create", "TR-1 · Michelin · ضريبة المخرجات: standard/None",
             "TR-1 · Michelin · ضريبة المخرجات: خاضع للضريبة (دون نسبة مخصصة)"),
            ("item.update", "TR-1 · الأسعار 100000/90000/80000 → 110000/95000/85000"
             " · ضريبة المخرجات: standard/1400 → exempt/None",
             f"TR-1 · قطاعي: من {ltr('1,000.00')} ج.م إلى {ltr('1,100.00')} ج.م"
             f" · جملة: من {ltr('900.00')} ج.م إلى {ltr('950.00')} ج.م"
             f" · سوبر: من {ltr('800.00')} ج.م إلى {ltr('850.00')} ج.م"
             f" · ضريبة المخرجات: من خاضع للضريبة ({ltr('14%')}) إلى معفى من الضريبة (دون نسبة مخصصة)"),
        )
        for action, raw, expected in cases:
            with self.subTest(action=action):
                self.assertEqual(detail_text(action, raw), expected)

    def test_unverified_json_and_historical_data_remain_verbatim(self):
        for action, raw in (
            ("rfq.quote.save", '{"previous":null,"reason":"","new_field":42}'),
            ("rfq.quote.save", '{"previous":true,"reason":""}'),
            ("rfq.open", '{"revision":"1","reason":""}'),
            ("rfq.award", '{"request":1,"method":"future","economic":1,"shortfalls":0}'),
            ("rfq.open", "not valid JSON"),
            ("whatsapp.contact.sale", '{"document_id":1,"reference":"SI-1","row_no":null,"phone_suffix":"12345"}'),
            ("unknown.event", '{"revision":1,"reason":""}'),
            ("items.fields", "future=?"),
        ):
            with self.subTest(action=action, raw=raw):
                self.assertEqual(detail_text(action, raw), raw)


def _action_values(node, domains):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.Name) and node.id in domains:
        return set(domains[node.id])
    if isinstance(node, ast.IfExp):
        return _action_values(node.body, domains) | _action_values(node.orelse, domains)
    if isinstance(node, ast.FormattedValue):
        return _action_values(node.value, domains)
    if isinstance(node, ast.JoinedStr):
        return {"".join(parts) for parts in itertools.product(*(_action_values(v, domains) for v in node.values))}
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return {a + b for a, b in itertools.product(_action_values(node.left, domains),
                                                    _action_values(node.right, domains))}
    raise AssertionError(f"Unreviewed audit action expression: {ast.unparse(node)}")


class AuditWriterCoverageTest(unittest.TestCase):
    def test_all_production_audit_writers_have_an_arabic_action(self):
        from morv.infra import customer_deposits, whatsapp_history
        from morv.ui.audit_display import EXTRA_ACTIONS

        root = Path(__file__).resolve().parent.parent / "morv"
        model = ast.parse((root / "ui/models.py").read_text(encoding="utf-8"))
        audit_model = next(n for n in model.body if isinstance(n, ast.ClassDef) and n.name == "AuditModel")
        mapping = next(n.value for n in audit_model.body if isinstance(n, ast.Assign)
                       and any(isinstance(t, ast.Name) and t.id == "ACTIONS" for t in n.targets))
        labels = {k.value: v.value for k, v in zip(mapping.keys, mapping.values, strict=True)
                  if isinstance(k, ast.Constant)}
        labels.update(EXTRA_ACTIONS)
        domains = {
            "customer_deposits.py": {"kind": tuple(customer_deposits.LABELS)},
            "defective_disposals.py": {"kind": ("impair", "recover")},
            "rfq.py": {"state": ("open", "cancelled")},
            "sale_quotes.py": {"state": ("sent", "accepted", "rejected", "cancelled")},
            "whatsapp_history.py": {"_PREFIX": (whatsapp_history._PREFIX,), "kind": tuple(whatsapp_history._KINDS),
                                    "status": whatsapp_history._OUTCOMES},
        }
        found = set()
        for path in sorted(root.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
                if name != "audit":
                    continue
                action = node.args[2] if len(node.args) >= 3 else next(
                    (k.value for k in node.keywords if k.arg == "action"), None)
                self.assertIsNotNone(action, f"{path}:{node.lineno}")
                for value in _action_values(action, domains.get(path.name, {})):
                    found.add(value)
                    with self.subTest(writer=str(path.relative_to(root)), line=node.lineno, action=value):
                        self.assertIn(value, labels)
                        self.assertRegex(labels[value], r"[\u0600-\u06ff]")
        self.assertTrue({"rfq.quote.save", "whatsapp.contact.sale", "sale.quote.save", "journal.post"} <= found)
