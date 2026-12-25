"""Whole-number quantity boxes drop '.', '-' and other non-digits as they are typed."""
import unittest

from tests.qt_app import get_app, own_widget, require_qt


@require_qt()
class IntEditTest(unittest.TestCase):
    def test_dot_minus_and_letters_are_dropped_while_typing(self):
        from PySide6.QtTest import QTest
        from morv.ui.widgets import int_edit
        get_app()
        edit = own_widget(self, int_edit("1"))
        edit.show()
        QTest.keyClicks(edit, "1.-2a,5")
        self.assertEqual(edit.text(), "125")

    def test_every_quantity_box_of_the_stock_and_rfq_dialogs_is_whole_number_only(self):
        import inspect
        from morv.ui import (defective_dialogs, opening_dialogs, rfq_dialogs, stock_adjustment_dialogs,
                             supplier_availability, supplier_quote_dialog)
        for module in (defective_dialogs, opening_dialogs, rfq_dialogs, stock_adjustment_dialogs,
                       supplier_availability, supplier_quote_dialog):
            source = inspect.getsource(module)
            for name in ("self.qty = ", "self.minimum_qty = ", "self.quantity = ", "        qty = "):
                for line in source.splitlines():
                    if line.strip().startswith(name.strip()) and "_edit(" in line:
                        self.assertIn("int_edit(", line, f"{module.__name__}: {line.strip()}")


if __name__ == "__main__":
    unittest.main()
