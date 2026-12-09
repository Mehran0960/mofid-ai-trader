from datetime import datetime
import unittest
from zoneinfo import ZoneInfo

from mofid.risk import AccountRiskState, BuyIntent, RiskLimits, evaluate_buy
from mofid.session import check_equity_entry_session

TEHRAN = ZoneInfo("Asia/Tehran")


class SessionGateTests(unittest.TestCase):
    def test_sunday_during_session_needs_broker_confirmation(self):
        now = datetime(2026, 12, 6, 10, 0, tzinfo=TEHRAN)
        self.assertFalse(check_equity_entry_session(now).allowed)
        self.assertTrue(
            check_equity_entry_session(now, broker_market_open=True).allowed
        )

    def test_friday_is_closed(self):
        now = datetime(2026, 12, 11, 10, 0, tzinfo=TEHRAN)
        result = check_equity_entry_session(now, broker_market_open=True)
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "NON_TRADING_WEEKDAY")

    def test_opening_and_closing_buffer_is_blocked(self):
        opening = datetime(2026, 12, 6, 9, 2, tzinfo=TEHRAN)
        closing = datetime(2026, 12, 6, 12, 27, tzinfo=TEHRAN)
        self.assertFalse(
            check_equity_entry_session(opening, broker_market_open=True).allowed
        )
        self.assertFalse(
            check_equity_entry_session(closing, broker_market_open=True).allowed
        )

    def test_naive_datetime_is_rejected(self):
        with self.assertRaises(ValueError):
            check_equity_entry_session(datetime(2026, 12, 6, 10, 0))


class RiskGateTests(unittest.TestCase):
    def setUp(self):
        self.intent = BuyIntent("TEST", 10_000, 1_000, 996)
        self.state = AccountRiskState(
            equity=20_000_000,
            available_cash=20_000_000,
            daily_pnl=0,
            gross_exposure=0,
            open_positions=0,
            orders_today=0,
            peak_equity=10_000_000,
        )

    def test_paper_size_is_calculated_but_live_is_locked(self):
        result = evaluate_buy(
            self.intent, self.state, entry_session_confirmed=True
        )
        self.assertTrue(result.risk_passed)
        self.assertFalse(result.live_approved)
        self.assertGreaterEqual(result.estimated_notional, 5_000_000)
        self.assertLessEqual(result.estimated_max_loss, self.state.equity * 0.005)
        self.assertEqual(result.reason, "PAPER_ONLY_LIVE_LOCKED")

    def test_duplicate_order_is_blocked(self):
        state = AccountRiskState(**{**self.state.__dict__, "duplicate_order": True})
        result = evaluate_buy(self.intent, state, entry_session_confirmed=True)
        self.assertFalse(result.risk_passed)
        self.assertEqual(result.reason, "DUPLICATE_ORDER_BLOCKED")

    def test_daily_order_cap_is_two_and_blocks_new_entries(self):
        state = AccountRiskState(**{**self.state.__dict__, "orders_today": 2})
        result = evaluate_buy(self.intent, state, entry_session_confirmed=True)
        self.assertFalse(result.risk_passed)
        self.assertEqual(result.reason, "MAX_ORDERS_PER_DAY")

    def test_fifteen_percent_equity_liquidity_reserve_is_preserved(self):
        constrained = AccountRiskState(
            equity=20_000_000, available_cash=3_000_000, daily_pnl=0,
            gross_exposure=0, open_positions=0, orders_today=0,
            peak_equity=20_000_000,
        )
        result = evaluate_buy(self.intent, constrained, entry_session_confirmed=True)
        self.assertFalse(result.risk_passed)
        self.assertEqual(result.reason, "POSITION_SIZE_BELOW_ONE_SHARE")

    def test_daily_loss_limit_is_blocked(self):
        state = AccountRiskState(
            equity=10_000_000,
            available_cash=10_000_000,
            daily_pnl=-1_600_000,
            gross_exposure=0,
            open_positions=0,
            orders_today=0,
            peak_equity=10_000_000,
        )
        result = evaluate_buy(self.intent, state, entry_session_confirmed=True)
        self.assertEqual(result.reason, "DAILY_LOSS_LIMIT_REACHED")

    def test_invalid_stop_is_blocked(self):
        intent = BuyIntent("TEST", 100, 1_000, 1_000)
        result = evaluate_buy(intent, self.state, entry_session_confirmed=True)
        self.assertEqual(result.reason, "INVALID_LONG_STOP")

    def test_session_confirmation_is_mandatory(self):
        result = evaluate_buy(self.intent, self.state)
        self.assertEqual(result.reason, "SESSION_NOT_CONFIRMED")

    def test_unknown_peak_equity_fails_closed(self):
        state = AccountRiskState(
            equity=10_000_000,
            available_cash=10_000_000,
            daily_pnl=0,
            gross_exposure=0,
            open_positions=0,
            orders_today=0,
        )
        result = evaluate_buy(self.intent, state, entry_session_confirmed=True)
        self.assertEqual(result.reason, "PEAK_EQUITY_UNKNOWN")

    def test_twenty_percent_total_drawdown_is_blocked(self):
        state = AccountRiskState(
            equity=7_900_000,
            available_cash=7_900_000,
            daily_pnl=0,
            gross_exposure=0,
            open_positions=0,
            orders_today=0,
            peak_equity=10_000_000,
        )
        result = evaluate_buy(self.intent, state, entry_session_confirmed=True)
        self.assertEqual(result.reason, "MAX_TOTAL_DRAWDOWN_REACHED")

    def test_non_finite_price_is_blocked(self):
        intent = BuyIntent("TEST", 100, float("nan"), 950)
        result = evaluate_buy(intent, self.state, entry_session_confirmed=True)
        self.assertEqual(result.reason, "NON_FINITE_INPUT")

    def test_minimum_online_buy_order_value_is_enforced(self):
        small_state = AccountRiskState(
            equity=5_000_000,
            available_cash=5_000_000,
            daily_pnl=0,
            gross_exposure=0,
            open_positions=0,
            orders_today=0,
            peak_equity=5_000_000,
        )
        result = evaluate_buy(
            self.intent, small_state, entry_session_confirmed=True
        )
        self.assertEqual(result.reason, "BELOW_MINIMUM_ONLINE_ORDER_VALUE")


if __name__ == "__main__":
    unittest.main()
