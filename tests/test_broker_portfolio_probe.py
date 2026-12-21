import json
import unittest

from mofid.broker_portfolio_probe import summarise_portfolio_performance


class BrokerPortfolioProbeTests(unittest.TestCase):
    def test_extracts_only_field_paths_and_types(self):
        payload = {
            "items": [
                {
                    "symbolIsin": "SECRET_ISIN",
                    "symbolName": "SECRET_SYMBOL",
                    "quantity": 123,
                    "currentValue": 999999,
                    "details": {"averagePrice": 5000},
                },
                {
                    "symbolIsin": "ANOTHER_SECRET_ISIN",
                    "symbolName": "ANOTHER_SECRET_SYMBOL",
                    "quantity": 5,
                    "currentValue": 1000,
                },
            ]
        }
        result = summarise_portfolio_performance(payload)
        serialised = json.dumps(result, ensure_ascii=False)

        self.assertEqual(result["status"], "PORTFOLIO_PERFORMANCE_READY")
        self.assertEqual(result["item_count"], 2)
        self.assertIn("items[].symbolIsin", result["field_paths"])
        self.assertIn("items[].quantity", result["field_paths"])
        self.assertIn("items[].details.averagePrice", result["field_paths"])
        self.assertEqual(result["semantic_matches"]["isin"], ["items[].symbolIsin"])
        self.assertEqual(result["semantic_matches"]["quantity"], ["items[].quantity"])
        self.assertNotIn("SECRET_", serialised)
        self.assertNotIn("999999", serialised)
        self.assertNotIn("123", serialised)

    def test_rejects_unknown_response_shapes(self):
        for payload in (None, {}, {"items": {}}, {"items": [None]}):
            result = summarise_portfolio_performance(payload)
            self.assertEqual(result["status"], "PORTFOLIO_PERFORMANCE_SCHEMA_INVALID")
            self.assertEqual(result["item_count"], 0)


if __name__ == "__main__":
    unittest.main()
