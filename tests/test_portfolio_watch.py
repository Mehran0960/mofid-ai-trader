import unittest

from mofid.portfolio_watch import build_portfolio_watch_universe


class PortfolioWatchTests(unittest.TestCase):
    def setUp(self):
        self.catalogue = [
            {"isin": "IRAAA0000001", "name": "صندوق عیار", "market_class": "gold_silver", "is_active": True},
            {"isin": "IRBBB0000002", "name": "صندوق درآمد", "market_class": "fixed_income", "is_active": True},
            {"isin": "IRCCC0000003", "name": "نماد غیرفعال", "market_class": "equity", "is_active": False},
        ]
        self.holdings = [
            {"symbolIsin": "IRAAA0000001", "symbolName": "صندوق عیار", "asset": "۱۲۰"},
            {"symbolIsin": "IRBBB0000002", "symbolName": "صندوق درآمد", "asset": 50},
            {"symbolIsin": "IRCCC0000003", "symbolName": "نماد غیرفعال", "asset": 0},
        ]

    def test_builds_exact_unique_active_watchlist_only_after_quantity_crosscheck(self):
        result = build_portfolio_watch_universe(
            self.holdings,
            self.catalogue,
            crosscheck_status="PORTFOLIO_QUANTITIES_MATCHED",
        )
        self.assertEqual(result["status"], "PORTFOLIO_WATCH_READY")
        self.assertEqual(result["holding_count"], 2)
        self.assertEqual(
            [row["isin"] for row in result["symbols"]],
            ["IRAAA0000001", "IRBBB0000002"],
        )
        self.assertNotIn("asset", result["symbols"][0])

    def test_blocks_unmatched_portfolio_snapshot(self):
        result = build_portfolio_watch_universe(
            self.holdings,
            self.catalogue,
            crosscheck_status="PORTFOLIO_QUANTITY_MISMATCH",
        )
        self.assertEqual(result["status"], "BLOCKED_PORTFOLIO_CROSSCHECK")
        self.assertEqual(result["symbols"], [])

    def test_blocks_held_symbol_without_exact_active_catalogue_mapping(self):
        holdings = [{"symbolIsin": "IRCCC0000003", "symbolName": "نماد غیرفعال", "asset": 5}]
        result = build_portfolio_watch_universe(
            holdings,
            self.catalogue,
            crosscheck_status="PORTFOLIO_QUANTITIES_MATCHED",
        )
        self.assertEqual(result["status"], "BLOCKED_ACTIVE_CATALOGUE_MATCH_MISSING")

    def test_blocks_duplicate_catalogue_or_holding_isins(self):
        duplicate_catalogue = self.catalogue + [dict(self.catalogue[0])]
        result = build_portfolio_watch_universe(
            self.holdings,
            duplicate_catalogue,
            crosscheck_status="PORTFOLIO_QUANTITIES_MATCHED",
        )
        self.assertEqual(result["status"], "BLOCKED_DUPLICATE_CATALOGUE_ISIN")

        duplicate_holding = self.holdings[:1] + [dict(self.holdings[0])]
        result = build_portfolio_watch_universe(
            duplicate_holding,
            self.catalogue,
            crosscheck_status="PORTFOLIO_QUANTITIES_MATCHED",
        )
        self.assertEqual(result["status"], "BLOCKED_DUPLICATE_HOLDING_ISIN")


if __name__ == "__main__":
    unittest.main()
