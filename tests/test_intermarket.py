import unittest

from mofid.intermarket import (
    GLOBAL_SERIES,
    SECTOR_DRIVER_HYPOTHESES,
    build_cross_asset_bias,
    estimate_lagged_relationship,
)


class IntermarketTests(unittest.TestCase):
    def test_global_watchlist_covers_multiple_driver_families(self):
        self.assertIn("gold_usd", GLOBAL_SERIES)
        self.assertIn("brent_crude", GLOBAL_SERIES)
        self.assertIn("copper", GLOBAL_SERIES)
        self.assertIn("usd_index", GLOBAL_SERIES)
        self.assertIn("iran_yield_curve", SECTOR_DRIVER_HYPOTHESES["banks"])

    def test_lagged_beta_recovers_one_session_lead(self):
        driver = [float((index % 7) - 3) for index in range(100)]
        target = [0.0] + [2.0 * value for value in driver[:-1]]
        result = estimate_lagged_relationship(
            driver, target, lag_sessions=1, min_observations=60
        )
        self.assertEqual(result["status"], "ESTIMATED")
        self.assertAlmostEqual(result["correlation"], 1.0, places=6)
        self.assertAlmostEqual(result["beta"], 2.0, places=6)

    def test_insufficient_history_does_not_create_a_forecast(self):
        result = estimate_lagged_relationship(
            [1.0] * 30, [2.0] * 30, lag_sessions=0, min_observations=60
        )
        self.assertEqual(result["status"], "INSUFFICIENT_HISTORY")
        self.assertIsNone(result["beta"])

    def test_no_trade_instruction_and_no_uncalibrated_probability(self):
        model = {
            "gold_usd": {
                "status": "ESTIMATED", "observations": 120,
                "correlation": 0.7, "beta": 0.8, "lag_sessions": 1,
            },
            "usd_irr": {
                "status": "ESTIMATED", "observations": 120,
                "correlation": 0.6, "beta": 0.9, "lag_sessions": 1,
            },
        }
        result = build_cross_asset_bias({"gold_usd": 1.5, "usd_irr": -0.5}, model)
        self.assertEqual(result["status"], "RESEARCH_BIAS_ONLY")
        self.assertIsNone(result["probability"])
        self.assertIsNone(result["trade_instruction"])

    def test_low_quality_or_missing_drivers_stay_unconfirmed(self):
        result = build_cross_asset_bias(
            {"gold_usd": 1.5},
            {"gold_usd": {
                "status": "ESTIMATED", "observations": 15,
                "correlation": 0.8, "beta": 1.0, "lag_sessions": 1,
            }},
        )
        self.assertEqual(result["directional_bias"], "UNCONFIRMED")
        self.assertIsNone(result["expected_move_estimate_pct"])


if __name__ == "__main__":
    unittest.main()
