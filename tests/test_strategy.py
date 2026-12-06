import unittest

from mofid.strategy import Candle, analyze_long_entry, atr, ema_series, rsi


class IndicatorTests(unittest.TestCase):
    def test_ema_requires_sufficient_history(self):
        with self.assertRaises(ValueError):
            ema_series([1, 2], 3)

    def test_rsi_is_bounded(self):
        values = [100 + i for i in range(20)]
        result = rsi(values)
        self.assertGreaterEqual(result, 0)
        self.assertLessEqual(result, 100)

    def test_atr_is_positive_on_valid_candles(self):
        candles = [
            Candle(101 + i, 99 + i, 100 + i, 1000)
            for i in range(20)
        ]
        self.assertGreater(atr(candles), 0)


class StrategyTests(unittest.TestCase):
    def test_waits_until_minimum_history(self):
        result = analyze_long_entry([Candle(10, 9, 9.5, 100)] * 59)
        self.assertEqual(result.action, "WAIT")
        self.assertEqual(result.reason, "INSUFFICIENT_HISTORY")

    def test_rejects_malformed_candle_data(self):
        candles = [Candle(10, 9, 9.5, 100)] * 59 + [Candle(8, 10, 9, 100)]
        result = analyze_long_entry(candles)
        self.assertEqual(result.action, "WAIT")
        self.assertEqual(result.reason, "INVALID_CANDLE_DATA")

    def test_rising_market_signal_is_only_candidate_not_order(self):
        candles = []
        close = 100.0
        for i in range(75):
            if i:
                close += (1.0, 1.0, -1.2)[(i - 1) % 3]
            volume = 1000 if i < 74 else 2500
            candles.append(Candle(close + 0.8, close - 0.8, close, volume))
        result = analyze_long_entry(candles)
        self.assertEqual(result.action, "BUY_CANDIDATE")
        self.assertGreaterEqual(result.score, 50)
        self.assertLessEqual(result.score, 100)
        self.assertGreater(result.expected_net_edge_pct, 0)
        self.assertGreater(result.entry_price, result.stop_price)
        self.assertGreater(result.target_price, result.entry_price)

    def test_small_atr_edge_is_rejected_after_transaction_costs(self):
        candles = []
        close = 100.0
        for i in range(75):
            if i:
                close += (0.02, 0.02, -0.025)[(i - 1) % 3]
            volume = 1000 if i < 74 else 2500
            candles.append(Candle(close + 0.01, close - 0.01, close, volume))
        result = analyze_long_entry(candles)
        self.assertEqual(result.action, "WAIT")
        self.assertEqual(result.reason, "NET_EDGE_BELOW_COST_THRESHOLD")


if __name__ == "__main__":
    unittest.main()
