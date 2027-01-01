"""Sales and purchases never call an item a line in any text the user reads."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "morv"
FILES = ["ui/pos_page.py", "ui/purchases_page.py", "ui/pos_drafts.py", "ui/purchase_drafts.py", "ui/draft_ui.py",
         "ui/party_search.py", "ui/invoice_lines.py", "ui/trade_in_dialog.py", "ui/warranty_dialogs.py",
         "ui/discount_input.py", "ui/purchase_vat.py", "ui/item_quick_card.py", "ui/purchase_return_dialogs.py",
         "ui/sale_quote_dialog.py", "ui/sales_page.py", "ui/sale_quantity_correction_dialog.py",
         "ui/purchase_quantity_correction_dialog.py", "infra/sales.py", "infra/purchasing.py",
         "infra/sale_returns.py", "infra/purchase_returns.py", "infra/sale_quotes.py", "infra/warranties.py",
         "infra/quantity_corrections.py", "core/sales_rules.py", "core/old_goods.py", "core/tax.py"]
LINE_WORDS = re.compile("سطر|سطور|أسطر|الأسطر")


class ItemWordingTest(unittest.TestCase):
    def test_no_user_visible_text_says_line(self):
        found = []
        for name in FILES:
            for number, text in enumerate((ROOT / name).read_text(encoding="utf-8").splitlines(), start=1):
                if text.lstrip().startswith("#"):
                    continue
                if LINE_WORDS.search(text):
                    found.append(f"{name}:{number}: {text.strip()[:80]}")
        self.assertEqual(found, [], "use «صنف/أصناف» in texts the user reads")


if __name__ == "__main__":
    unittest.main()
