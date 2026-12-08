"""WhatsApp policy tests for strict configuration, field allowlists and recipient refusal."""
import unittest
from dataclasses import replace

from morv.core.whatsapp import WhatsAppError
from morv.core.whatsapp_policy import (DEFAULT_TEMPLATES, WhatsAppConfig, configured_message,
                                       confirmed_phone, parse_reminder_offsets, preview_fields, preview_template,
                                       require_reminder_consent, validate_config, validate_template)


class WhatsAppPolicyTest(unittest.TestCase):
    def test_default_configuration_is_disabled_and_copies_templates(self):
        config = WhatsAppConfig()
        validate_config(config)
        self.assertFalse(config.enabled)
        self.assertEqual(config.enabled_types, ())
        self.assertEqual(config.reminder_offsets, (-7, -3, 0, 3, 7))
        config.templates["sale"] = "Custom"
        self.assertEqual(WhatsAppConfig().templates, DEFAULT_TEMPLATES)
        with self.assertRaises(WhatsAppError):
            configured_message(config, "sale", {})

    def test_type_enable_and_safe_render(self):
        config = replace(WhatsAppConfig(), enabled=True, enabled_types=("sale",))
        values = {"اسم_العميل": "Test", "رقم_الفاتورة": "S-1",
                  "التاريخ": "2026-12-01", "اسم_المحل": "Shop"}
        self.assertIn("S-1", configured_message(config, "sale", values))
        for kind, inputs in (("supplier_statement", {}), ("sale", {}),
                             ("sale", dict(values, national_id="secret"))):
            with self.subTest(kind=kind), self.assertRaises(WhatsAppError):
                configured_message(config, kind, inputs)

    def test_cross_party_sensitive_and_malformed_template_fields_are_refused(self):
        for template in ("{اسم_المورد}", "{الرقم_القومي}", "{اسم_العميل.__class__}",
                         "{{اسم_العميل}}", "", "x" * 2001):
            with self.subTest(template=template[:50]), self.assertRaises(WhatsAppError):
                validate_template("sale", template)
        for kind, template in DEFAULT_TEMPLATES.items():
            validate_template(kind, template)

    def test_invalid_configuration_is_not_coerced(self):
        config = WhatsAppConfig()
        for invalid in (replace(config, enabled="false"),
                        replace(config, enabled_types=("unknown",)),
                        replace(config, enabled_types=("sale", "sale")),
                        replace(config, templates={}),
                        replace(config, reminder_offsets=(3, -7)),
                        replace(config, reminder_offsets=(0, 0)),
                        replace(config, reminder_offsets=(True,)),
                        replace(config, reminder_offsets=(366,))):
            with self.subTest(config=invalid), self.assertRaises(WhatsAppError):
                validate_config(invalid)

    def test_number_must_be_explicitly_selected_from_current_record(self):
        self.assertEqual(confirmed_phone("01000000011", "01100000022", "٠١١٠٠٠٠٠٠٢٢"),
                         "+201100000022")
        self.assertEqual(confirmed_phone("", "01100000022", "+201100000022"), "+201100000022")
        for selected in ("", "01200000033", "010"):
            with self.subTest(selected=selected), self.assertRaises(WhatsAppError):
                confirmed_phone("01000000011", "01100000022", selected)
        with self.assertRaises(WhatsAppError):
            confirmed_phone("01000000099", "", "01000000011")

    def test_reminder_consent_refuses_every_missing_or_revoked_flag(self):
        require_reminder_consent(True, True, True)
        for flags in ((False, True, True), (True, False, True), (True, True, False),
                      (True, None, True), (True, "false", True), (True, True, 1)):
            with self.subTest(flags=flags), self.assertRaises(WhatsAppError):
                require_reminder_consent(*flags)

    def test_offsets_accept_arabic_digits_without_silently_reordering_or_deduplicating(self):
        self.assertEqual(parse_reminder_offsets("−٧، -٣، ٠، +٣، ٧"), (-7, -3, 0, 3, 7))
        self.assertEqual(parse_reminder_offsets(""), ())
        for invalid in ("0,0", "7,-3", "366", "0,", "1_0", "3.5", "1,,2", "x"):
            with self.subTest(invalid=invalid), self.assertRaises(WhatsAppError):
                parse_reminder_offsets(invalid)

    def test_preview_uses_only_synthetic_fields_available_for_each_type(self):
        for kind, template in DEFAULT_TEMPLATES.items():
            self.assertTrue(preview_template(kind, template))
            for name in preview_fields(kind):
                self.assertTrue(preview_template(kind, "{" + name + "}"))
        self.assertIn("S-2026-000001", preview_template("sale", "{رقم_الفاتورة}"))
        self.assertNotIn("المدفوع", preview_fields("sale"))
        for invalid in ("{المتبقي}", "{الرقم_القومي}", "{اسم_المورد}"):
            with self.subTest(invalid=invalid), self.assertRaises(WhatsAppError):
                preview_template("sale", invalid)
