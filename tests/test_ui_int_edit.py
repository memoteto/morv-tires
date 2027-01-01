"""Whole-number quantity boxes never reshape typed text: invalid input is flagged and refused, not altered."""
import unittest

from tests.qt_app import get_app, own_widget, require_qt


@require_qt()
class IntEditTest(unittest.TestCase):
    def test_typed_and_pasted_text_is_kept_and_flagged_never_turned_into_another_number(self):
        from PySide6.QtTest import QTest
        from morv.ui.widgets import int_edit
        get_app()
        edit = own_widget(self, int_edit("1"))
        edit.show()
        QTest.keyClicks(edit, "1.5")
        self.assertEqual(edit.text(), "1.5")
        self.assertTrue(edit.property("invalid"))
        edit.clear()
        edit.setText("-3")                                  # a paste or programmatic text is judged the same way
        self.assertTrue(edit.property("invalid"))
        edit.setText("15")
        self.assertFalse(edit.property("invalid"))

    def test_reading_refuses_anything_but_digits(self):
        from morv.ui.widgets import WHOLE_NUMBER_MESSAGE, whole_number
        for bad in ("1.5", "-3", "+3", "1_0", "1,5", "", " ", "3a", "1e2"):
            with self.assertRaises(ValueError, msg=bad) as caught:
                whole_number(bad)
            self.assertEqual(str(caught.exception), WHOLE_NUMBER_MESSAGE)
        self.assertEqual((whole_number(" 12 "), whole_number("\u0663\u0664"), whole_number("007")), (12, 34, 7))

    def test_every_quantity_box_of_the_stock_and_rfq_dialogs_is_read_through_whole_number(self):
        import inspect
        from morv.ui import (defective_dialogs, opening_dialogs, rfq_dialogs, stock_adjustment_dialogs,
                             supplier_availability, supplier_quote_dialog)
        for module in (defective_dialogs, opening_dialogs, rfq_dialogs, stock_adjustment_dialogs,
                       supplier_availability, supplier_quote_dialog):
            source = inspect.getsource(module)
            for line in source.splitlines():
                code = line.strip()
                if "int(" in code and any(name in code for name in ("qty.text", "minimum_qty.text", "quantity.text",
                                                                    "['qty'].text")):
                    self.assertIn("whole_number(", code, f"{module.__name__}: {code}")
                if code.startswith(("self.qty = ", "self.minimum_qty = ", "self.quantity = ", "qty = ")) \
                        and "_edit(" in code:
                    self.assertIn("int_edit(", code, f"{module.__name__}: {code}")


if __name__ == "__main__":
    unittest.main()
