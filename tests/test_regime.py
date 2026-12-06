import unittest

from mofid.regime import classify_market_context


class MarketRegimeTests(unittest.TestCase):
    def context(self, **overrides):
        base = {
            "advance_ratio": 0.50,
            "valid_rows": 300,
            "index_change": None,
            "equal_weighted_index_change": None,
            "market_overview_fresh": 0,
        }
        base.update(overrides)
        return base

    def test_strong_breadth_is_bullish_without_market_overview(self):
        regime = classify_market_context(self.context(advance_ratio=0.75))
        self.assertEqual(regime.label, "BULL")

    def test_very_weak_breadth_is_bearish(self):
        regime = classify_market_context(self.context(advance_ratio=0.25))
        self.assertEqual(regime.label, "BEAR")

    def test_both_indices_down_and_weak_breadth_is_bearish(self):
        regime = classify_market_context(self.context(
            advance_ratio=0.40,
            index_change=-100,
            equal_weighted_index_change=-50,
            market_overview_fresh=1,
        ))
        self.assertEqual(regime.label, "BEAR")

    def test_mixed_market_is_neutral(self):
        regime = classify_market_context(self.context(advance_ratio=0.52))
        self.assertEqual(regime.label, "NEUTRAL")

    def test_unchanged_universe_is_not_misclassified_as_bearish(self):
        regime = classify_market_context(self.context(
            advance_ratio=0.0,
            advancers=0,
            decliners=0,
            unchanged=300,
        ))
        self.assertEqual(regime.label, "UNKNOWN")
        self.assertEqual(regime.reason, "INSUFFICIENT_MOVING_SYMBOLS")

    def test_directional_ratio_excludes_unchanged_symbols(self):
        regime = classify_market_context(self.context(
            advance_ratio=0.23,
            advancers=70,
            decliners=30,
            unchanged=200,
        ))
        self.assertEqual(regime.label, "BULL")
        self.assertAlmostEqual(regime.advance_ratio, 0.70)

    def test_missing_context_fails_closed(self):
        self.assertEqual(classify_market_context(None).label, "UNKNOWN")

    def test_invalid_breadth_fails_closed(self):
        self.assertEqual(
            classify_market_context(self.context(advance_ratio=1.5)).label,
            "UNKNOWN",
        )

    def test_insufficient_breadth_denominator_fails_closed(self):
        regime = classify_market_context(self.context(
            advance_ratio=0.0,
            advancers=0,
            decliners=0,
            unchanged=0,
        ))
        self.assertEqual(regime.label, "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
