"""Manual WhatsApp link and template acceptance without contacting any recipient."""
import unittest
from urllib.parse import parse_qs, urlsplit

from morv.core.whatsapp import WhatsAppError, chat_url, normalize_phone, render_message


class WhatsAppRulesTest(unittest.TestCase):
    def test_egyptian_mobile_forms_preserve_the_destination(self):
        for raw in ("01000000011", "٠١٠ ٠٠٠٠ ٠٠١١", "+20 10 0000 0011",
                    "00201000000011", "201000000011", "۰۱۰-۰۰۰۰-۰۰۱۱"):
            with self.subTest(raw=raw):
                self.assertEqual(normalize_phone(raw), "+201000000011")

    def test_explicit_international_destinations(self):
        self.assertEqual(normalize_phone("+1 202 555 0100"), "+12025550100")
        self.assertEqual(normalize_phone("0044 7700 900123"), "+447700900123")

    def test_normalized_international_phone_can_be_reused_in_preview(self):
        raw = "+1 202 555 0100"
        canonical = normalize_phone(raw)
        self.assertEqual(normalize_phone(canonical), canonical)
        self.assertEqual(chat_url(canonical, "Test"), chat_url(raw, "Test"))

    def test_invalid_or_ambiguous_destinations_are_refused(self):
        for raw in ("", "010", "01300000011", "+2001000000011", "+2010", "012000000111",
                    "202", "+0001234567", "+1234567890123456", "12025550100",
                    "01000000011/22", "01000000011\n", "201000000011?text=x", "++201000000011"):
            with self.subTest(raw=raw), self.assertRaises(WhatsAppError):
                normalize_phone(raw)

    def test_arabic_message_round_trips_without_query_injection(self):
        message = "مرحبًا، مبلغ 1,000.00 جنيه\nA&B + # / ? = %"
        url = urlsplit(chat_url("01000000011", message))
        self.assertEqual((url.scheme, url.netloc, url.path, url.fragment),
                         ("https", "wa.me", "/201000000011", ""))
        self.assertEqual(parse_qs(url.query), {"text": [message]})

    def test_template_uses_only_supplied_literal_values(self):
        self.assertEqual(render_message("مرحبًا {اسم_العميل}، {المبلغ} جنيه",
                                        {"اسم_العميل": "عميل تجريبي", "المبلغ": "1,000.00"}),
                         "مرحبًا عميل تجريبي، 1,000.00 جنيه")
        self.assertEqual(render_message("{name} {name}", {"name": "Test"}), "Test Test")

    def test_missing_invalid_or_nested_template_fields_are_refused(self):
        for template in ("", "{missing}", "{name!r}", "{name:>10}", "{name[0]}", "{name.__class__}",
                         "{{name}}", "{name", "name}", "{empty}", "{injected}", "{numeric}"):
            with self.subTest(template=template), self.assertRaises(WhatsAppError):
                render_message(template, {"name": "Test", "empty": " ", "injected": "{name}", "numeric": 10})

    def test_unresolved_or_empty_edited_message_cannot_open_a_link(self):
        for message in ("", "  ", "مرحبًا {اسم_العميل}", "مرحبًا {اسم_العميل"):
            with self.subTest(message=message), self.assertRaises(WhatsAppError):
                chat_url("01000000011", message)
        with self.assertRaises(WhatsAppError):
            chat_url("010", "Test")


if __name__ == "__main__":
    unittest.main()
