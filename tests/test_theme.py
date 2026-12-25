"""Theme colour tests, without Qt."""
import re
import unittest


def luminance(hex_color: str) -> float:
    channels = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def qss_text(t: dict) -> str:
    from pathlib import Path
    from morv.ui.tokens import LAYOUT
    src = (Path(__file__).resolve().parent.parent / "morv" / "ui" / "theme.py").read_text(encoding="utf-8")
    body = src.split('return f"""', 1)[1].split('"""', 1)[0]
    return eval('f"""' + body + '"""', {"t": t, "LAYOUT": LAYOUT})


SURFACES = ("surface", "surface2", "bg")
TEXT_PAIRS = (
    [(fg, bg) for fg in ("text", "muted", "total_text", "danger", "success", "warn") for bg in SURFACES]
    + [("on_primary", bg) for bg in ("primary", "primary_hover", "primary_pressed")]
    + [("danger", "danger_soft"), ("success", "success_soft"), ("warn", "warn_soft"),
       ("total_text", "primary_soft"), ("side_text", "side"), ("text", "select"), ("muted", "select"),
       ("muted", "border")]
)


class TokenContrastTest(unittest.TestCase):
    def test_every_text_pair_reaches_aa_in_both_themes(self):
        from morv.ui.tokens import DARK, LIGHT
        for name, t in (("light", LIGHT), ("dark", DARK)):
            low = [(f"{fg} on {bg}", round(contrast(t[fg], t[bg]), 2)) for fg, bg in TEXT_PAIRS
                   if contrast(t[fg], t[bg]) < 4.5]
            self.assertEqual(low, [], f"{name}: text pairs below 4.5")

    def test_text_never_uses_the_primary_brand_fill(self):
        from morv.ui.tokens import LIGHT
        css = qss_text({**LIGHT, "primary": "#010203", "fs": 14})
        used = [line.strip()[:60] for line in css.splitlines() if re.search(r"(?<![-\w])color:\s*#010203", line)]
        self.assertEqual(used, [], "text in the primary fill; use total_text")


class TooltipTest(unittest.TestCase):
    def test_tooltip_styled_and_readable(self):
        from morv.ui.tokens import DARK, LIGHT
        for name, t in (("light", {**LIGHT, "fs": 14}), ("dark", {**DARK, "fs": 14})):
            rule = re.search(r"QToolTip\s*\{([^}]*)\}", qss_text(t))
            self.assertIsNotNone(rule, f"لا قاعدة للتلميح في الوضع {name}")
            bg = re.search(r"background:\s*(#[0-9A-Fa-f]{6})", rule.group(1)).group(1)
            fg = re.search(r"(?<![-\w])color:\s*(#[0-9A-Fa-f]{6})", rule.group(1)).group(1)
            self.assertGreaterEqual(contrast(bg, fg), 4.5, f"تلميح غير مقروء في الوضع {name}")


class TableCornerThemeTest(unittest.TestCase):
    def test_table_corner_uses_header_palette_in_both_themes(self):
        from morv.ui.tokens import DARK, LIGHT

        for name, palette in (("light", LIGHT), ("dark", DARK)):
            css = qss_text({**palette, "fs": 14})
            corner = re.search(r"QTableCornerButton::section\s*\{([^}]*)\}", css)
            self.assertIsNotNone(corner, name)
            self.assertIn(f"background:{palette['surface2']}", corner.group(1), name)
            self.assertIn(f"border-bottom:1px solid {palette['border']}", corner.group(1), name)
            self.assertEqual(css.count("QTableCornerButton::section"), 1, name)


class GlobalScrollbarStyleTest(unittest.TestCase):
    def test_scrollbars_share_one_theme_in_both_modes(self):
        from morv.ui.tokens import DARK, LIGHT

        for name, palette in (("light", LIGHT), ("dark", DARK)):
            css = qss_text({**palette, "fs": 14})
            for direction, size_key, size in (
                ("vertical", "width", 8), ("horizontal", "height", 10)
            ):
                track = re.search(
                    rf"(?m)^QScrollBar:{direction}\s*\{{([^}}]*)\}}", css)
                self.assertIsNotNone(track, f"{name} {direction}")
                self.assertIn(f"{size_key}:{size}px", track.group(1))
                self.assertIn(f"background:{palette['surface2']}", track.group(1))
                handle = re.search(
                    rf"(?m)^QScrollBar::handle:{direction}\s*\{{([^}}]*)\}}", css)
                self.assertIsNotNone(handle, f"{name} {direction}")
                self.assertIn(f"background:{palette['border_strong']}", handle.group(1))
                self.assertIn(f"QScrollBar::add-line:{direction}", css)
                self.assertIn(f"QScrollBar::sub-line:{direction}", css)
                self.assertIn(f"QScrollBar::add-page:{direction}", css)
                self.assertIn(f"QScrollBar::sub-page:{direction}", css)
            # POS, preview, tables, lists, and dialogs inherit the same stylesheet.
            self.assertNotRegex(css, r"(?:QScrollArea|QTableView)#[A-Za-z]+\s+QScrollBar")


class ControlFeedbackTest(unittest.TestCase):
    def test_control_colours_are_readable_in_both_modes(self):
        from morv.ui.tokens import DARK, LIGHT

        for t in (LIGHT, DARK):
            for background in ("bg", "surface", "surface2"):
                self.assertGreaterEqual(contrast(t["muted"], t[background]), 3)
            for state in ("primary", "primary_hover", "primary_pressed"):
                self.assertGreaterEqual(contrast(t["on_primary"], t[state]), 4.5)
            self.assertNotEqual(t["primary"], t["primary_hover"])
            self.assertNotEqual(t["primary_hover"], t["primary_pressed"])

    def test_checkbox_states_and_enabled_button_feedback(self):
        from morv.ui.tokens import DARK, LIGHT

        for t in (LIGHT, DARK):
            css = qss_text({**t, "fs": 14, "checkmark": "checked.svg",
                            "checkmark_off": "disabled.svg", "partial": "partial.svg",
                            "partial_off": "partial-disabled.svg"})
            indicator = re.search(r"QCheckBox::indicator\s*\{([^}]*)\}", css)
            self.assertIsNotNone(indicator)
            self.assertIn(f"border:1px solid {t['muted']}", indicator.group(1))
            for state, asset in (("checked", "checked.svg"),
                                 ("indeterminate", "partial.svg"),
                                 ("checked:disabled", "disabled.svg"),
                                 ("indeterminate:disabled", "partial-disabled.svg")):
                rule = re.search(rf"QCheckBox::indicator:{state}\s*\{{([^}}]*)\}}", css)
                self.assertIsNotNone(rule, state)
                self.assertIn(f"image:url({asset})", rule.group(1))
            for state in ("hover", "pressed", "focus"):
                self.assertIn(f"QPushButton:enabled:{state}", css)
            for state in ("hover", "pressed"):
                self.assertIn(f"QToolButton:enabled:{state}", css)


class ObjectNamesTest(unittest.TestCase):
    # names used to find a widget, not to style it
    LOOKUP_ONLY = {"modal"}

    def test_every_object_name_has_a_rule(self):
        from pathlib import Path
        from morv.ui.tokens import LIGHT
        css = qss_text({**LIGHT, "fs": 14})
        ui = Path(__file__).resolve().parent.parent / "morv" / "ui"
        names = set()
        for f in ui.glob("*.py"):
            names |= set(re.findall(r'setObjectName\("(\w+)"\)', f.read_text(encoding="utf-8")))
            # names inside dicts such as {"error": "noticeError"}
            names |= set(re.findall(r'"(notice\w+|pill\w+|wizStep\w*)"', f.read_text(encoding="utf-8")))
        missing = sorted(n for n in names - self.LOOKUP_ONLY if f"#{n}" not in css)
        self.assertEqual(missing, [], f"أسماء بلا تنسيق: {missing}")


if __name__ == "__main__":
    unittest.main()
