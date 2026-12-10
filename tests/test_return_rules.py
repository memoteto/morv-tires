"""Check return quantity and reason rules against hand-computed limits."""
import unittest

from morv.core import return_rules as rr


class ReturnableTest(unittest.TestCase):
    def test_every_quantity_up_to_the_remaining_balance_is_accepted(self):
        for sold in range(0, 7):
            for already in range(0, sold + 1):
                for qty in range(-1, 9):
                    remaining = sold - already
                    if qty >= 1 and qty <= remaining:
                        self.assertEqual(rr.returnable(sold, already, qty), qty)
                    else:
                        with self.assertRaises(rr.ReturnRuleError):
                            rr.returnable(sold, already, qty)

    def test_non_integer_quantities_are_refused(self):
        for bad in (1.0, True, "1", None, 0, -3):
            with self.assertRaises(rr.ReturnRuleError):
                rr.returnable(5, 0, bad)

    def test_message_names_the_remaining_quantity(self):
        with self.assertRaises(rr.ReturnRuleError) as caught:
            rr.returnable(5, 3, 3)
        self.assertIn("2", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
