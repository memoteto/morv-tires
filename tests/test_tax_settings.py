"""Tax settings: manager-only saves, reason and audit, installment tax locked, nothing posted changes."""
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from morv.infra import ledger, settings, tax_settings, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import transaction
from morv.infra.tax_settings import TaxSettings, TaxSettingsError


class TaxSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.con = open_main_db(Path(self.tmp.name) / "morv_tires.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "karim", "كريم", "Karim12345", "cashier")

    def audit_rows(self):
        return self.con.execute("SELECT username, detail FROM audit_log WHERE action = 'tax.settings.change'").fetchall()

    def test_defaults_are_off_and_installment_tax_has_no_reference_rate(self):
        s = tax_settings.load(self.con)
        self.assertEqual((s.enabled, s.rate_bp, s.installment_enabled), (False, 1400, False))
        self.assertEqual((s.reference_rate_bp, s.reference_date), (None, None))
        self.assertFalse(tax_settings.installment_tax_active(self.con))

    def test_manager_saves_with_reason_and_audit_keeps_old_and_new_values(self):
        saved = tax_settings.save(self.con, self.admin, TaxSettings(enabled=True, rate_bp=1500), "اختبار على قاعدة تجريبية")
        self.assertEqual((saved.enabled, saved.rate_bp), (True, 1500))
        self.assertEqual(settings.get(self.con, "tax.rate"), "1500")
        (user, detail), = self.audit_rows()
        self.assertEqual(user, "admin")
        for part in ("اختبار على قاعدة تجريبية", "tax.enabled: 0 ← 1", "tax.rate: 1400 ← 1500"):
            self.assertIn(part, detail)
        self.assertNotIn("tax.installment", detail)

    def test_only_the_manager_can_save_and_a_refusal_leaves_no_trace(self):
        for who in (self.cashier, None):
            with self.assertRaises(TaxSettingsError):
                tax_settings.save(self.con, who, TaxSettings(enabled=True), "سبب كافٍ")
        self.assertFalse(tax_settings.load(self.con).enabled)
        self.assertEqual(self.audit_rows(), [])

    def test_a_cashier_granted_the_permission_is_still_refused(self):
        users.set_permission(self.con, self.admin, self.cashier.id, "tax.settings", True)
        with self.assertRaises(TaxSettingsError):
            tax_settings.save(self.con, self.cashier, TaxSettings(enabled=True), "سبب كافٍ")

    def test_reason_is_required_and_an_unchanged_save_is_refused(self):
        for reason in ("", "  ", "ab"):
            with self.assertRaises(TaxSettingsError):
                tax_settings.save(self.con, self.admin, TaxSettings(enabled=True), reason)
        with self.assertRaises(TaxSettingsError):
            tax_settings.save(self.con, self.admin, tax_settings.load(self.con), "لا شيء تغيّر")
        self.assertEqual(self.audit_rows(), [])

    def test_installment_tax_cannot_be_enabled_while_the_engine_flag_is_off(self):
        wanted = replace(tax_settings.load(self.con), enabled=True, installment_enabled=True,
                         reference_rate_bp=2725, reference_date="2026-11-01")
        with patch.object(tax_settings, "INSTALLMENT_TAX_ENGINE_READY", False):
            with self.assertRaises(TaxSettingsError) as ctx:
                tax_settings.save(self.con, self.admin, wanted, "محاولة تفعيل مبكر")
            self.assertIn("المحرك", str(ctx.exception))
            self.assertFalse(tax_settings.load(self.con).installment_enabled)
            settings.put(self.con, "tax.enabled", "1")
            settings.put(self.con, "tax.installment.enabled", "1")      # even a forced value never switches it on
            self.assertFalse(tax_settings.installment_tax_active(self.con))
        self.assertTrue(tax_settings.installment_tax_active(self.con))

    def test_installment_tax_also_needs_general_vat_on(self):
        settings.put(self.con, "tax.installment.enabled", "1")
        self.assertFalse(tax_settings.installment_tax_active(self.con))           # general VAT is still off
        settings.put(self.con, "tax.enabled", "1")
        self.assertTrue(tax_settings.installment_tax_active(self.con))
        settings.put(self.con, "tax.enabled", "0")
        self.assertFalse(tax_settings.installment_tax_active(self.con))

    def test_enabling_installment_tax_needs_general_vat_and_reference_data(self):
        off = tax_settings.load(self.con)
        with self.assertRaises(TaxSettingsError) as ctx:
            tax_settings.save(self.con, self.admin, replace(off, installment_enabled=True), "سبب كافٍ")
        self.assertIn("ضريبة القيمة المضافة العامة", str(ctx.exception))
        with self.assertRaises(TaxSettingsError) as ctx:
            tax_settings.save(self.con, self.admin, replace(off, enabled=True, installment_enabled=True), "سبب كافٍ")
        self.assertIn("سعر الائتمان والخصم", str(ctx.exception))
        full = replace(off, enabled=True, installment_enabled=True, reference_rate_bp=2725, reference_date="2026-11-01")
        on = tax_settings.save(self.con, self.admin, full, "سبب كافٍ")
        self.assertEqual((on.installment_enabled, on.installment_base), (True, "before_tax"))
        with self.assertRaises(TaxSettingsError):                                  # cannot drop VAT under it
            tax_settings.save(self.con, self.admin, replace(on, enabled=False), "سبب كافٍ", confirmed=True)
        with self.assertRaises(TaxSettingsError):
            tax_settings.save(self.con, self.admin, replace(on, installment_base="other"), "سبب كافٍ")
        after = tax_settings.save(self.con, self.admin, replace(on, installment_base="after_tax"), "سبب كافٍ")
        self.assertEqual(after.installment_base, "after_tax")

    def test_switching_vat_off_or_lowering_its_rate_needs_explicit_confirmation(self):
        on = tax_settings.save(self.con, self.admin, TaxSettings(enabled=True, rate_bp=1400), "تفعيل تجريبي")
        for wanted in (replace(on, enabled=False), replace(on, rate_bp=1200)):
            with self.subTest(wanted=wanted):
                self.assertTrue(tax_settings.needs_confirmation(on, wanted))
                with self.assertRaises(TaxSettingsError) as ctx:
                    tax_settings.save(self.con, self.admin, wanted, "سبب كافٍ")
                self.assertIn("تأكيدًا صريحًا", str(ctx.exception))
                self.assertEqual(tax_settings.load(self.con), on)
        saved = tax_settings.save(self.con, self.admin, replace(on, rate_bp=1200), "تخفيض تجريبي", confirmed=True)
        self.assertEqual(saved.rate_bp, 1200)
        self.assertIn("تأكيد صريح", self.audit_rows()[-1][1])
        off = tax_settings.save(self.con, self.admin, replace(saved, enabled=False), "إيقاف تجريبي", confirmed=True)
        self.assertFalse(off.enabled)

    def test_raising_the_rate_or_turning_vat_on_needs_no_confirmation(self):
        base = tax_settings.load(self.con)
        self.assertFalse(tax_settings.needs_confirmation(base, replace(base, enabled=True)))
        self.assertFalse(tax_settings.needs_confirmation(base, replace(base, rate_bp=1500)))
        saved = tax_settings.save(self.con, self.admin, replace(base, enabled=True, rate_bp=1500), "رفع تجريبي")
        self.assertEqual((saved.enabled, saved.rate_bp), (True, 1500))
        self.assertNotIn("تأكيد صريح", self.audit_rows()[-1][1])

    def test_reference_rate_and_date_go_together_and_are_validated(self):
        base = tax_settings.load(self.con)
        bad = (replace(base, reference_rate_bp=2500), replace(base, reference_date="2026-11-01"),
               replace(base, reference_rate_bp=2500, reference_date="2026-13-01"),
               replace(base, reference_rate_bp=0, reference_date="2026-11-01"),
               replace(base, reference_rate_bp=10_001, reference_date="2026-11-01"),
               replace(base, rate_bp=0), replace(base, rate_bp=10_001))
        for wanted in bad:
            with self.subTest(wanted=wanted), self.assertRaises(TaxSettingsError):
                tax_settings.save(self.con, self.admin, wanted, "سبب كافٍ")
        ok = tax_settings.save(self.con, self.admin, replace(base, reference_rate_bp=2725, reference_date="2026-11-01"),
                               "إدخال المعدل المرجعي")
        self.assertEqual((ok.reference_rate_bp, ok.reference_date), (2725, "2026-11-01"))
        cleared = tax_settings.save(self.con, self.admin, replace(ok, reference_rate_bp=None, reference_date=None),
                                    "إلغاء المعدل")
        self.assertEqual((cleared.reference_rate_bp, cleared.reference_date), (None, None))

    def test_a_failing_audit_rolls_the_settings_back(self):
        with patch.object(tax_settings, "audit", side_effect=RuntimeError("disk")):
            with self.assertRaises(RuntimeError):
                tax_settings.save(self.con, self.admin, TaxSettings(enabled=True, rate_bp=1500), "سبب كافٍ")
        self.assertEqual(settings.get(self.con, "tax.rate"), "1400")
        self.assertFalse(self.con.in_transaction)

    def test_changing_the_settings_never_touches_posted_documents(self):
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, "2026-11-02", "sale", 1, "بيع",
                              [("1110", 11_400, 0), ("4110", 0, 10_000), ("2350", 0, 1_400)])
        snapshot = lambda: (self.con.execute("SELECT * FROM journal_entries").fetchall(),   # noqa: E731
                            self.con.execute("SELECT * FROM journal_lines").fetchall())
        before = snapshot()
        on = tax_settings.save(self.con, self.admin, TaxSettings(enabled=True, rate_bp=1500), "تفعيل تجريبي")
        tax_settings.save(self.con, self.admin, replace(on, enabled=False), "إيقاف تجريبي", confirmed=True)
        self.assertEqual(snapshot(), before)


if __name__ == "__main__":
    unittest.main()
