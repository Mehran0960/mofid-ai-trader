import json
import unittest
from unittest.mock import patch

from research.fundai_fund_price_ingest import (
    DEFAULT_SYMBOLS,
    IngestError,
    estimated_adjusted_price_credits,
    fetch_benchmark_prices,
    parse_adjusted_price_rows,
)


class FundaiPriceImportTests(unittest.TestCase):
    def test_worst_case_credit_estimate_for_one_year(self):
        self.assertEqual(estimated_adjusted_price_credits(12, 252), 624)

    def test_smoke_test_fits_inside_starter_grant(self):
        self.assertEqual(estimated_adjusted_price_credits(12, 10), 24)

    def test_parser_uses_adjusted_closing_price_and_sorts_dates(self):
        payload = {
            "data": [
                {"date": "2026-01-02", "close_rial": 1100, "last_rial": 1110},
                {"date": "2026-01-01", "close_rial": 1000, "last_rial": 1010},
            ]
        }
        result = parse_adjusted_price_rows(payload, "عیار")
        self.assertEqual(list(result), ["2026-01-01", "2026-01-02"])
        self.assertEqual(result["2026-01-02"], 1100)

    def test_parser_rejects_duplicate_dates(self):
        payload = {"data": [
            {"date": "2026-01-01", "close_rial": 100},
            {"date": "2026-01-01", "close_rial": 101},
        ]}
        with self.assertRaises(IngestError):
            parse_adjusted_price_rows(payload, "عیار")

    def test_paid_budget_is_blocked_before_account_or_price_request(self):
        with patch("research.fundai_fund_price_ingest.read_account_credits") as read_account:
            with self.assertRaisesRegex(IngestError, "exceeds the 100-credit starter grant"):
                fetch_benchmark_prices(
                    DEFAULT_SYMBOLS,
                    "test-key-not-real",
                    limit=252,
                    min_common_days=252,
                    confirm_credit_spend=False,
                )
            read_account.assert_not_called()

    def test_smoke_import_checks_account_balance_and_common_dates(self):
        # Mock only the network-facing functions. No API key, account or credits are used.
        sample = {"2026-01-01": 100.0, "2026-01-02": 101.0}
        with patch("research.fundai_fund_price_ingest.read_account_credits", return_value=100), \
             patch("research.fundai_fund_price_ingest.fetch_symbol_prices", return_value=(sample, 2)) as fetch:
            prices, manifest = fetch_benchmark_prices(
                DEFAULT_SYMBOLS,
                "test-key-not-real",
                limit=10,
                min_common_days=2,
                confirm_credit_spend=False,
            )
        self.assertEqual(len(prices), 12)
        self.assertEqual(manifest["common_dates"], 2)
        self.assertEqual(manifest["total_credits_charged"], 24)
        self.assertEqual(fetch.call_count, 12)
        self.assertFalse(manifest["live_orders_enabled"])


if __name__ == "__main__":
    unittest.main()
