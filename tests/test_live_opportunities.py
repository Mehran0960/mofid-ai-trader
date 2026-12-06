import unittest

from mofid.live_opportunities import LiveOpportunityEngine


def quote(price, *, isin="ISIN1", value=5_000_000_000, bid=None, ask=None):
    return {
        "isin": isin,
        "symbol": isin,
        "market_class": "equity",
        "last_price": price,
        "close_price": 100.0,
        "traded_value_rial": value,
        "traded_shares": 100_000,
        "best_buy_price": bid if bid is not None else price * 0.999,
        "best_sell_price": ask if ask is not None else price * 1.001,
    }


class LiveOpportunityTests(unittest.TestCase):
    def test_waits_until_a_real_one_hour_baseline_exists(self):
        engine = LiveOpportunityEngine()
        engine.observe([quote(100)], observed_at=1_000)
        result = engine.rank(now=1_100)
        self.assertEqual(result[0]["watch_state"], "COLLECTING_1H_BASELINE")
        self.assertIsNone(result[0]["priority_score"])

    def test_ranks_positive_short_term_momentum_with_turnover(self):
        engine = LiveOpportunityEngine()
        engine.observe([quote(100, value=1_000_000_000)], observed_at=10_000)
        engine.observe([quote(101, value=1_500_000_000)], observed_at=10_300)
        engine.observe([quote(103, value=4_000_000_000)], observed_at=13_600)
        result = engine.rank(now=13_620)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["watch_state"], "SHORT_TERM_WATCH")
        self.assertGreater(result[0]["change_1h_pct"], 0)
        self.assertGreater(result[0]["priority_score"], 0)
        self.assertEqual(result[0]["evidence"], "LIVE_HEURISTIC_NOT_BACKTEST_VALIDATED")

    def test_stale_latest_quote_is_excluded(self):
        engine = LiveOpportunityEngine(max_quote_age_seconds=300)
        engine.observe([quote(100)], observed_at=10_000)
        self.assertEqual(engine.rank(now=10_301), [])

    def test_wide_spread_blocks_short_term_watch_state(self):
        engine = LiveOpportunityEngine()
        engine.observe([quote(100, value=1_000_000_000)], observed_at=10_000)
        engine.observe([quote(102, value=3_000_000_000, bid=98, ask=106)], observed_at=13_600)
        result = engine.rank(now=13_610)
        self.assertEqual(result[0]["watch_state"], "OBSERVE_ONLY")
        self.assertGreater(result[0]["spread_pct"], 2.5)

    def test_older_observations_do_not_rewind_history(self):
        engine = LiveOpportunityEngine()
        engine.observe([quote(102)], observed_at=10_300)
        accepted = engine.observe([quote(100)], observed_at=10_000)
        self.assertEqual(accepted, 0)
        self.assertEqual(engine.rank(now=10_320)[0]["change_day_pct"], 2.0)


if __name__ == "__main__":
    unittest.main()
