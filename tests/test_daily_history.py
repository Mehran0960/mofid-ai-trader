import unittest

from mofid.daily_history import build_adjusted_daily_bars


class DailyHistoryTests(unittest.TestCase):
    def test_builds_daily_ohlc_and_adjusts_prior_prices_for_reference_change(self):
        rows = [
            {
                "dEven": 20260101,
                "priceFirst": 1_000,
                "priceMax": 1_020,
                "priceMin": 990,
                "pClosing": 1_010,
                "priceYesterday": 0,
                "qTotTran5J": 100,
                "qTotCap": 101_000,
            },
            {
                "dEven": 20260102,
                "priceFirst": 505,
                "priceMax": 520,
                "priceMin": 500,
                "pClosing": 510,
                "priceYesterday": 505,
                "qTotTran5J": 200,
                "qTotCap": 102_000,
            },
        ]

        bars = build_adjusted_daily_bars(rows, symbol="TEST")

        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[0].quality, "NATIVE_TSETMC_ADJUSTED_DAILY_OHLC")
        self.assertEqual(bars[0].candle.close, 505)
        self.assertEqual(bars[0].candle.open, 500)
        self.assertEqual(bars[0].volume_delta, 200)
        self.assertEqual(bars[1].candle.close, 510)
        self.assertEqual(bars[1].candle.open, 505)

    def test_ignores_invalid_or_zero_volume_rows(self):
        rows = [
            {"dEven": "bad", "pClosing": 100, "qTotTran5J": 10},
            {"dEven": 20260101, "pClosing": 100, "qTotTran5J": 0},
            {
                "dEven": 20260102,
                "priceFirst": 100,
                "priceMax": 102,
                "priceMin": 98,
                "pClosing": 101,
                "qTotTran5J": 100,
                "qTotCap": 10_100,
            },
        ]
        bars = build_adjusted_daily_bars(rows, symbol="TEST")
        self.assertEqual(len(bars), 1)
        self.assertEqual(bars[0].trade_date, 20260102)

    def test_requires_symbol_name(self):
        with self.assertRaises(ValueError):
            build_adjusted_daily_bars([], symbol=" ")


if __name__ == "__main__":
    unittest.main()
