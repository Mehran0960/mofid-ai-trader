import json
import unittest

from mofid.broker_portfolio_probe import (
    summarise_portfolio_performance,
    summarise_portfolio_holdings_against_catalogue,
    first_held_portfolio_symbol,
    verify_portfolio_asset_crosscheck,
)


class BrokerPortfolioProbeTests(unittest.TestCase):
    def test_held_portfolio_summary_maps_only_aggregate_class_and_minimum_counts(self):
        result = summarise_portfolio_holdings_against_catalogue(
            {
                "IRO3AYAR0001": 12345,
                "IRO3FUND0001": 20,
                "IRO3SHAM0001": 30,
                "IRO3BASE0001": 40,
            },
            [
                {
                    "symbolIsin":"IRO3AYAR0001",
                    "symbolName":"عیار",
                    "instrumentType":"صندوق طلا",
                },
                {
                    "symbolIsin":"IRO3FUND0001",
                    "symbolName":"صندوق سهامی نمونه",
                    "instrumentType":"ETF",
                },
                {
                    "symbolIsin":"IRO3SHAM0001",
                    "symbolName":"سهام نمونه",
                    "marketName":"بورس",
                },
                {
                    "symbolIsin":"IRO3BASE0001",
                    "symbolName":"پایه نمونه",
                    "marketName":"بازار پایه فرابورس",
                },
            ],
        )
        self.assertEqual("PORTFOLIO_HOLDINGS_MAPPED", result["status"])
        self.assertEqual(4, result["held_instruments"])
        self.assertEqual(4, result["mapped_instruments"])
        self.assertEqual(4, result["100k_minimum_eligible_instruments"])
        self.assertEqual(4, result["minimum_order_counts_toman"]["100000"])
        self.assertFalse(result["sellable_quantity_verified"])
        self.assertFalse(result["automated_sell_authorized"])
        serialised = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("IRO3", serialised)
        self.assertNotIn("عیار", serialised)
        self.assertNotIn("12345", serialised)

    def test_held_portfolio_summary_marks_missing_catalogue_identity_unclassified(self):
        result = summarise_portfolio_holdings_against_catalogue(
            {"IRO3AYAR0001": 10},
            [],
        )
        self.assertEqual("PORTFOLIO_HOLDINGS_PARTIALLY_MAPPED", result["status"])
        self.assertEqual(1, result["unclassified_instruments"])
        self.assertFalse(result["automated_sell_authorized"])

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

    def test_first_held_portfolio_symbol_requires_unambiguous_positive_holding(self):
        headers = ["نماد", "تعداد", "ارزش"]
        structure = {
            "tables": [{
                "headers": headers + headers,
                "rows": [
                    ["", "", ""] + ["", "", ""],
                    ["سهام-الف", "0", "0"] + ["سهام-الف", "0", "0"],
                    ["صندوق-ب", "25", "100"] + ["صندوق-ب", "25", "100"],
                ],
            }]
        }
        self.assertEqual("صندوق-ب", first_held_portfolio_symbol(structure))
        self.assertIsNone(first_held_portfolio_symbol({"tables": []}))

    def test_first_held_portfolio_symbol_refuses_ambiguous_or_diverged_grid(self):
        ambiguous = {
            "tables": [
                {"headers": ["نماد", "تعداد"], "rows": [["الف", "10"]]},
                {"headers": ["نماد", "تعداد"], "rows": [["ب", "20"]]},
            ]
        }
        self.assertIsNone(first_held_portfolio_symbol(ambiguous))
        diverged = {
            "tables": [{
                "headers": ["نماد", "تعداد", "نماد", "تعداد"],
                "rows": [["الف", "10", "ب", "5"]],
            }]
        }
        self.assertIsNone(first_held_portfolio_symbol(diverged))

    def test_portfolio_quantity_crosscheck_collapses_repeated_grid_columns_and_rows(self):
        headers = [
            "جزئیات", "تعداد", "ارزش فعلی", "قیمت سربه‌سر",
            "آخرین قیمت", "سود و زیان فعلی", "سود و زیان امروز",
            "سود و زیان فروخته شده", "نماد (11)",
        ]
        duplicated_headers = headers + headers
        first = ["", "1200", "10", "9", "10", "1", "1", "0", "نماد-الف"]
        second = ["", "500", "20", "18", "20", "2", "2", "0", "نماد-ب"]
        duplicated_rows = [
            first + first, first + first, second + second, second + second,
            ["گروه", "", "", ""],
        ]
        result = verify_portfolio_asset_crosscheck(
            [
                {"symbolName": "نماد-الف", "symbolIsin": "SECRET1", "asset": 1200},
                {"symbolName": "نماد-ب", "symbolIsin": "SECRET2", "asset": 500},
            ],
            {"tables": [{"headers": duplicated_headers, "rows": duplicated_rows}]},
        )
        self.assertEqual(result["status"], "PORTFOLIO_QUANTITIES_MATCHED")
        self.assertEqual(result["api_rows"], 2)
        self.assertEqual(result["ui_unique_rows"], 2)
        self.assertEqual(result["matched_rows"], 2)
        self.assertFalse(result["sellable_quantity_verified"])
        serialised = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("SECRET", serialised)
        self.assertNotIn("نماد-الف", serialised)
        self.assertNotIn("1200", serialised)

    def test_portfolio_quantity_crosscheck_fails_closed_on_mismatch_or_schema_uncertainty(self):
        headers = ["تعداد", "نماد"]
        mismatch = verify_portfolio_asset_crosscheck(
            [{"symbolName": "الف", "asset": 11}],
            {"tables": [{"headers": headers, "rows": [["10", "الف"]]}]},
        )
        self.assertEqual(mismatch["status"], "PORTFOLIO_QUANTITY_MISMATCH")
        self.assertFalse(mismatch["sellable_quantity_verified"])

        ambiguous = verify_portfolio_asset_crosscheck(
            [{"symbolName": "الف", "asset": 11}],
            {
                "tables": [
                    {"headers": ["تعداد", "نماد"], "rows": []},
                    {"headers": ["تعداد", "نماد"], "rows": []},
                ]
            },
        )
        self.assertEqual(
            ambiguous["status"], "PORTFOLIO_QUANTITY_CROSSCHECK_BLOCKED"
        )

        missing_asset = verify_portfolio_asset_crosscheck(
            [{"symbolName": "الف", "asset": None}],
            {"tables": [{"headers": headers, "rows": [["11", "الف"]]}]},
        )
        self.assertEqual(
            missing_asset["reason"], "API_SYMBOL_OR_ASSET_UNAVAILABLE"
        )


if __name__ == "__main__":
    unittest.main()
