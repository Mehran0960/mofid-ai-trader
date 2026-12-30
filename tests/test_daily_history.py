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


    def test_fetch_daily_history_uses_allowlisted_worker_proxy(self):
        import json
        from unittest.mock import patch
        from mofid.daily_history import fetch_daily_history

        payload = {
            "status": "DAILY_HISTORY_READY",
            "rows": [{
                "dEven": 20261216,
                "priceFirst": 1000,
                "priceMax": 1050,
                "priceMin": 990,
                "pClosing": 1040,
                "priceYesterday": 995,
                "qTotTran5J": 100,
                "qTotCap": 104000,
            }],
        }

        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, size=-1): return json.dumps(payload).encode("utf-8")

        with patch("urllib.request.urlopen", return_value=Response()) as urlopen:
            key, bars, failed = fetch_daily_history({"ins_code":"123456789", "symbol":"نمونه"})
        self.assertEqual(key, "نمونه|123456789")
        self.assertFalse(failed)
        self.assertEqual(len(bars), 1)
        self.assertEqual(bars[0].trade_date, 20261216)
        self.assertIn("/daily-history?ins_code=123456789", urlopen.call_args.args[0].full_url)

    def test_fetch_daily_history_accepts_broker_isin_and_keeps_source_quality(self):
        import json
        from unittest.mock import patch
        from mofid.daily_history import fetch_daily_history, BOURSE_VIEW_QUALITY

        payload = {
            "status": "DAILY_HISTORY_READY",
            "source": "mofid-bourseview-adjusted-history",
            "quality": BOURSE_VIEW_QUALITY,
            "rows": [{
                "dEven": 20261229,
                "priceFirst": 1000,
                "priceMax": 1050,
                "priceMin": 990,
                "pClosing": 1040,
                "priceYesterday": 0,
                "qTotTran5J": 100,
                "qTotCap": 104000,
            }],
        }

        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, size=-1): return json.dumps(payload).encode("utf-8")

        with patch("urllib.request.urlopen", return_value=Response()) as urlopen:
            key, bars, failed = fetch_daily_history({
                "ins_code":"IRO1TEST0001",
                "symbol":"نمونه",
            })
        self.assertEqual(key, "نمونه|IRO1TEST0001")
        self.assertFalse(failed)
        self.assertEqual(len(bars), 1)
        self.assertEqual(bars[0].quality, BOURSE_VIEW_QUALITY)
        self.assertIn("ins_code=IRO1TEST0001", urlopen.call_args.args[0].full_url)

    def test_fetch_daily_history_fails_closed_when_worker_is_unavailable(self):
        from unittest.mock import patch
        from urllib.error import URLError
        from mofid.daily_history import fetch_daily_history

        with patch("urllib.request.urlopen", side_effect=URLError("unavailable")):
            key, bars, failed = fetch_daily_history({"ins_code":"123456789", "symbol":"نمونه"})
        self.assertEqual(key, "نمونه|123456789")
        self.assertEqual(bars, [])
        self.assertTrue(failed)

    def test_fetch_daily_history_treats_non_allowlisted_symbol_as_no_history(self):
        import json
        from unittest.mock import patch
        from urllib.error import HTTPError
        from mofid.daily_history import fetch_daily_history

        error = HTTPError("https://worker/daily-history", 404, "not in latest universe", {}, None)
        with patch("urllib.request.urlopen", side_effect=error):
            key, bars, failed = fetch_daily_history({"ins_code":"123456789", "symbol":"نمونه"})
        self.assertEqual(key, "نمونه|123456789")
        self.assertEqual(bars, [])
        self.assertFalse(failed)

    def test_requires_symbol_name(self):
        with self.assertRaises(ValueError):
            build_adjusted_daily_bars([], symbol=" ")


if __name__ == "__main__":
    unittest.main()
