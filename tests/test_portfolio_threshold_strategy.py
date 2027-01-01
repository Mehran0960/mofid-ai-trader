import unittest

from mofid.portfolio_threshold_strategy import calculate_daily_change_pct, evaluate_portfolio_threshold


class PortfolioThresholdStrategyTests(unittest.TestCase):
    def test_calculates_change_from_previous_trading_session_close(self):
        self.assertAlmostEqual(2.0, calculate_daily_change_pct(102, 100))
        self.assertAlmostEqual(-2.0, calculate_daily_change_pct(98, 100))

    def test_exact_negative_two_percent_generates_buy(self):
        decision = evaluate_portfolio_threshold(held_in_portfolio=True, current_price=98, previous_session_close=100)
        self.assertEqual("BUY", decision.side)
        self.assertEqual("PREVIOUS_TRADING_SESSION_CLOSE", decision.reference_basis)
        self.assertEqual(200_000, decision.target_value_toman)

    def test_exact_positive_two_percent_generates_sell(self):
        decision = evaluate_portfolio_threshold(held_in_portfolio=True, current_price=102, previous_session_close=100)
        self.assertEqual("SELL", decision.side)

    def test_inside_band_holds(self):
        decision = evaluate_portfolio_threshold(held_in_portfolio=True, current_price=101.99, previous_session_close=100)
        self.assertIsNone(decision.side)
        self.assertEqual("DAILY_CHANGE_INSIDE_THRESHOLD_BAND", decision.reason_code)

    def test_never_trades_symbols_not_in_portfolio(self):
        decision = evaluate_portfolio_threshold(held_in_portfolio=False, current_price=90, previous_session_close=100)
        self.assertIsNone(decision.side)
        self.assertEqual("INSTRUMENT_NOT_HELD_IN_PORTFOLIO", decision.reason_code)

    def test_missing_or_invalid_price_reference_fails_closed(self):
        for current, previous in ((None, 100), (100, 0), (float("nan"), 100)):
            decision = evaluate_portfolio_threshold(held_in_portfolio=True, current_price=current, previous_session_close=previous)
            self.assertIsNone(decision.side)
            self.assertEqual("PREVIOUS_SESSION_CLOSE_OR_CURRENT_PRICE_UNAVAILABLE", decision.reason_code)


if __name__ == "__main__":
    unittest.main()
