import unittest

from mofid.costs import EquityExecutionCosts


class EquityExecutionCostTests(unittest.TestCase):
    def setUp(self):
        self.costs = EquityExecutionCosts()

    def test_round_trip_cost_includes_both_fees_and_slippage(self):
        estimate = self.costs.estimated_round_trip_cost_rate
        self.assertGreater(estimate, 0.015)
        self.assertLess(estimate, 0.02)

    def test_break_even_price_exceeds_entry_price(self):
        entry = 100_000
        break_even = self.costs.break_even_sell_price(entry)
        self.assertGreater(break_even, entry)
        pnl = self.costs.net_pnl(100, entry, break_even)
        self.assertAlmostEqual(pnl, 0.0, places=6)

    def test_small_gross_gain_can_still_be_net_loss(self):
        pnl = self.costs.net_pnl(100, 100_000, 101_000)
        self.assertLess(pnl, 0)

    def test_minimum_online_buy_quantity_uses_ceiling(self):
        self.assertEqual(self.costs.minimum_buy_quantity(10_000), 500)
        self.assertEqual(self.costs.minimum_buy_quantity(13_000), 385)

    def test_invalid_price_is_rejected(self):
        with self.assertRaises(ValueError):
            self.costs.break_even_sell_price(0)


if __name__ == "__main__":
    unittest.main()
