import unittest

from mofid.short_horizon_scalper import Quote, evaluate_scalper


class ShortHorizonScalperTests(unittest.TestCase):
    SESSION = "2026-12-26"

    def series(self, prices, *, start=1_000_000, session_id=SESSION):
        return [
            Quote(start + i * 900, price, 0.2, session_id)
            for i, price in enumerate(prices)
        ]

    def evaluate(self, quotes, **kwargs):
        defaults = dict(
            now=quotes[-1].timestamp,
            market_class="equity",
            cash_rial=10_000_000,
            quantity=0,
            average_cost=0,
            completed_sessions_trend_pct=1.0,
        )
        defaults.update(kwargs)
        return evaluate_scalper(quotes, **defaults)

    def test_rejects_stale_quotes(self):
        q = self.series([100] * 5)
        result = self.evaluate(q, now=q[-1].timestamp + 2000)
        self.assertEqual(result.reason, "STALE_OR_FUTURE_QUOTE")

    def test_excludes_fixed_income(self):
        q = self.series([100] * 5)
        result = self.evaluate(q, market_class="fixed_income")
        self.assertEqual(result.reason, "ASSET_CLASS_NOT_ENABLED")

    def test_waits_for_current_session_baseline(self):
        q = self.series([100, 99])
        result = self.evaluate(q)
        self.assertEqual(result.reason, "INSUFFICIENT_CURRENT_SESSION_HISTORY")

    def test_does_not_mix_two_market_sessions(self):
        previous = self.series([100] * 17, session_id="2026-12-25")
        current = self.series([101, 100.9], start=2_000_000, session_id="2026-12-26")
        result = self.evaluate(previous + current)
        self.assertEqual(result.reason, "INSUFFICIENT_CURRENT_SESSION_HISTORY")

    def test_requires_completed_session_trend_for_new_entry(self):
        prices = [100, 101, 103, 104, 104, 103.0, 103.0, 103.1, 103.2]
        q = self.series(prices)
        result = self.evaluate(q, completed_sessions_trend_pct=None)
        self.assertEqual(result.reason, "COMPLETED_SESSION_TREND_UNAVAILABLE")

    def test_buy_requires_one_hour_pullback_and_recovery(self):
        prices = [100, 101, 103, 104, 104, 103.0, 103.0, 103.1, 103.2]
        q = self.series(prices)
        result = self.evaluate(q, market_class="equity_fund")
        self.assertEqual(result.action, "BUY")
        self.assertEqual(result.reason, "CURRENT_SESSION_PULLBACK_WITH_COMPLETED_SESSION_TREND")
        self.assertLessEqual(result.value_rial, 2_000_000)

    def test_skips_new_ordinary_share_entries_when_round_trip_friction_exceeds_one_percent(self):
        prices = [100, 101, 103, 104, 104, 103.0, 103.0, 103.1, 103.2]
        q = self.series(prices)
        result = self.evaluate(q, market_class="equity")
        self.assertEqual("WAIT", result.action)
        self.assertEqual("ROUND_TRIP_FRICTION_TOO_HIGH", result.reason)

    def test_cost_gate_does_not_block_existing_position_risk_exits(self):
        q = self.series([97.0])
        result = self.evaluate(q, market_class="equity", quantity=90, average_cost=100)
        self.assertEqual("SELL", result.action)
        self.assertEqual("PAPER_STOP_LOSS", result.reason)

    def test_refuses_buy_when_completed_session_trend_is_negative(self):
        prices = [100, 101, 103, 104, 104, 103.0, 103.0, 103.1, 103.2]
        q = self.series(prices)
        result = self.evaluate(q, completed_sessions_trend_pct=-0.5)
        self.assertEqual(result.reason, "MULTISESSION_TREND_NOT_POSITIVE")

    def test_partial_profit_does_not_require_four_hour_data(self):
        q = self.series([1_022_000])
        result = self.evaluate(q, quantity=90, average_cost=1_000_000)
        self.assertEqual(result.action, "SELL")
        self.assertEqual(result.reason, "COST_AWARE_PARTIAL_PROFIT")
        self.assertEqual(result.quantity, 30)

    def test_ordinary_share_one_percent_move_does_not_cover_round_trip_friction(self):
        q = self.series([101])
        result = self.evaluate(q, quantity=90, average_cost=100)
        self.assertNotEqual(result.action, "SELL")

    def test_gold_fund_cost_schedule_can_make_a_smaller_gross_move_viable(self):
        q = self.series([101.2])
        result = self.evaluate(
            q,
            market_class="gold_silver",
            quantity=90,
            average_cost=100,
        )
        self.assertEqual(result.action, "SELL")
        self.assertEqual(
            result.reason,
            "COST_AWARE_FULL_EXIT_FOR_PARTIAL_MINIMUM",
        )
        self.assertEqual(90, result.quantity)

    def test_equity_fund_published_round_trip_fee_estimate(self):
        from mofid.short_horizon_scalper import ROUND_TRIP_FEES_PCT
        self.assertAlmostEqual(0.4695, ROUND_TRIP_FEES_PCT["equity_fund"])

    def test_equity_fund_uses_broker_specific_round_trip_commission_override(self):
        q = self.series([101.4])
        result = self.evaluate(
            q,
            market_class="equity_fund",
            quantity=90,
            average_cost=100,
            round_trip_commission_pct=0.4545,
        )
        self.assertEqual(result.action, "SELL")

    def test_stop_loss_closes_paper_position(self):
        q = self.series([97.0])
        result = self.evaluate(q, quantity=90, average_cost=100)
        self.assertEqual(result.action, "SELL")
        self.assertEqual(result.reason, "PAPER_STOP_LOSS")
        self.assertEqual(result.quantity, 90)

    def test_never_returns_live_authorization(self):
        q = self.series([100] * 5)
        result = self.evaluate(q)
        self.assertNotIn(result.action, {"SUBMIT", "LIVE_ORDER"})


if __name__ == "__main__":
    unittest.main()
