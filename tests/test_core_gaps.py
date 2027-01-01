"""Pure-rule gaps found by deliberate-error testing: sign, zero VAT rate, split returns, old-goods lines."""
import unittest

from morv.core import inventory_nrv, money, old_goods, tax


class MoneySignTest(unittest.TestCase):
    def test_a_minus_sign_is_kept_when_parsing(self):
        self.assertEqual(money.parse_money("-12.50"), -1250)
        self.assertEqual(money.parse_money("-٠٫٠١"), -1)
        self.assertEqual(money.fmt(money.parse_money("-1,234.50")), "-1,234.50")


class ZeroItemRateTest(unittest.TestCase):
    def test_an_item_rate_of_zero_overrides_the_general_rate(self):
        self.assertEqual(tax.resolve_rate("standard", 0, 1400), 0)
        self.assertEqual(tax.resolve_rate("standard", None, 1400), 1400)
        self.assertEqual(tax.resolve_rate("standard", 500, 1400), 500)


class SplitReturnCostTest(unittest.TestCase):
    def test_one_unit_at_a_time_returns_the_whole_layer_cost(self):
        layer = [("lot", 3, 100, 0)]
        parts = [inventory_nrv.return_parts(layer, done, 1)[0][2] for done in range(3)]
        self.assertEqual(parts, [33, 33, 34])
        self.assertEqual(sum(parts), 100)

    def test_a_return_that_starts_inside_a_later_layer_takes_that_layer_share(self):
        layers = [("a", 2, 10, 0), ("b", 3, 100, 0)]
        got = inventory_nrv.return_parts(layers, 1, 3)
        self.assertEqual([(k, q, c) for k, q, c, _ in got], [("a", 1, 5), ("b", 2, 66)])
        rest = inventory_nrv.return_parts(layers, 4, 1)
        self.assertEqual([(k, q, c) for k, q, c, _ in rest], [("b", 1, 34)])


class OldGoodsLinesTest(unittest.TestCase):
    def lines(self, n):
        return [old_goods.TradeIn("battery", f"بطارية {i}", 1, 100) for i in range(n)]

    def test_six_lines_are_the_most_one_invoice_takes(self):
        self.assertEqual(old_goods.check_trade_ins(self.lines(old_goods.MAX_LINES), 100_000), 100 * old_goods.MAX_LINES)
        with self.assertRaisesRegex(old_goods.OldGoodsError, "الحد الأقصى"):
            old_goods.check_trade_ins(self.lines(old_goods.MAX_LINES + 1), 100_000)


if __name__ == "__main__":
    unittest.main()
