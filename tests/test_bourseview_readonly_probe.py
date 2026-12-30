from __future__ import annotations

import unittest
from unittest.mock import patch

from mofid import bourseview_readonly_probe as probe


class BourseViewReadOnlyProbeTests(unittest.TestCase):
    def test_accept_info_is_deterministic_and_rejects_bad_clock(self):
        self.assertEqual(
            probe.build_accept_info(1_800_000_000_000),
            "8216220600000000000.3094776426",
        )
        with self.assertRaises(ValueError):
            probe.build_accept_info(0)
        with self.assertRaises(ValueError):
            probe.build_accept_info(True)

    def test_epoch_parser_accepts_supported_shapes_only(self):
        self.assertEqual(probe.parse_epoch_ms(1_800_000_000_000), 1_800_000_000_000)
        self.assertEqual(probe.parse_epoch_ms({"epoch": 1_800_000_000_000}), 1_800_000_000_000)
        self.assertEqual(probe.parse_epoch_ms(None, "1800000000000"), 1_800_000_000_000)
        self.assertIsNone(probe.parse_epoch_ms({"epoch": "not-a-clock"}))

    def test_extract_rows_does_not_guess_ambiguous_lists(self):
        self.assertEqual(probe.extract_rows({"stockTickers": [{"i": "IRO1FOLD0001"}]}),
                         [{"i": "IRO1FOLD0001"}])
        self.assertEqual(probe.extract_rows([{"x": 1}, "ignored"]), [{"x": 1}])
        self.assertEqual(probe.extract_rows({"left": [{"x": 1}], "right": [{"y": 2}]}), [])

    def test_sample_isins_is_bounded_and_prefers_common_stocks(self):
        tickers = [
            {"i": "IRO1FOLD0001", "t": "CommonStock"},
            {"i": "IRO1FOLD0002", "t": "Bond"},
            {"i": "bad", "t": "CommonStock"},
            {"i": "IRO1FOLD0003", "t": "CommonStock"},
        ]
        self.assertEqual(
            probe.select_sample_isins(tickers, limit=2),
            ["IRO1FOLD0001", "IRO1FOLD0003"],
        )
        with self.assertRaises(ValueError):
            probe.select_sample_isins(tickers, limit=6)

    def test_sample_etf_isins_are_bounded_and_validated(self):
        etfs = [
            {"isin": "IRO1FOLD0001", "type": "fixedincome"},
            {"isin": "bad", "type": "goldetf"},
            {"isin": "IRO1FOLD0001", "type": "fixedincome"},
            {"isin": "IRO1FOLD0002", "type": "goldetf"},
        ]
        self.assertEqual(
            probe.select_sample_etf_isins(etfs, limit=2),
            ["IRO1FOLD0001", "IRO1FOLD0002"],
        )
        with self.assertRaises(ValueError):
            probe.select_sample_etf_isins(etfs, limit=6)

    def test_probe_never_authorizes_trading_or_claims_unverified_freshness(self):
        def fake_request(path, *, epoch_ms, params=None, timeout=10.0):
            if path == "/epoch":
                return 1_800_000_000_000, "1800000000000"
            if path == "/stockTickers":
                return [{"i": "IRO1FOLD0001", "t": "CommonStock"}], "[]"
            if path == "/symbolLatest":
                return [{"isin": "IRO1FOLD0001", "last": 100, "close": 99}], "[]"
            if path == "/stocksQuotes":
                return [{"isin": "IRO1FOLD0001", "lastTradeTime": "1405/09/22 12:00:00"}], "[]"
            if path == "/marketEtf":
                return [{
                    "isin": "IRO1FOLD0001",
                    "symbol": "نمونه",
                    "type": "fixedincome",
                    "close": 100,
                    "nav": 101,
                }], "[]"
            if path == "/quotes/history":
                return {
                    "s": "ok",
                    "t": [1_800_000_000 - 86400],
                    "o": [99],
                    "h": [101],
                    "l": [98],
                    "c": [100],
                    "v": [1000],
                    "val": [100000],
                }, "{}"
            raise AssertionError(path)

        with patch.object(probe, "_request_json", side_effect=fake_request):
            report = probe.run_probe(now_ms=1_800_000_000_000)

        self.assertEqual(report["status"], "READ_ONLY_DATA_AVAILABLE_UNQUALIFIED")
        self.assertEqual(report["ticker_count"], 1)
        self.assertEqual(report["latest_quote_row_count"], 1)
        self.assertEqual(report["etf_count"], 1)
        self.assertEqual(report["etf_sample_count"], 1)
        self.assertEqual(report["history_endpoint_status"], "OK")
        self.assertEqual(report["history_count"], 1)
        self.assertEqual(report["history_time_encoding"], "UNIX_EPOCH_SECONDS")
        self.assertIsInstance(report["history_latest_date"], str)
        self.assertIn("lastTradeTime", report["timestamp_fields"])
        self.assertFalse(report["freshness_verified"])
        self.assertFalse(report["live_orders_enabled"])
        self.assertFalse(report["order_authorized"])
        self.assertFalse(report["account_data_read"])
        self.assertFalse(report["orders_submitted"])
        self.assertFalse(report["funds_moved"])
        self.assertNotIn("last", report)
        self.assertNotIn("price", report)

    def test_unavailable_gateway_is_degraded_not_fatal(self):
        with patch.object(probe, "_request_json", side_effect=probe.ProbeUnavailable("HTTP_403")):
            report = probe.run_probe(now_ms=1_800_000_000_000)
        self.assertEqual(report["status"], "DEGRADED")
        self.assertEqual(report["endpoint_status"]["epoch"], "HTTP_403")
        self.assertFalse(report["live_orders_enabled"])
        self.assertFalse(report["order_authorized"])


if __name__ == "__main__":
    unittest.main()
