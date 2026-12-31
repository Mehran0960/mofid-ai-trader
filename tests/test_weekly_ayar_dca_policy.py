import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from mofid.weekly_ayar_dca_policy import (
    DcaPolicyError,
    calculate_weekly_order,
    iran_week_key,
    is_dca_evaluation_window,
    weekly_attempt_is_blocked,
)


TEHRAN = ZoneInfo("Asia/Tehran")


def dca_time(day, hour=12, minute=30):
    return datetime(2026, 12, day, hour, minute, tzinfo=TEHRAN)


def valid_args(**overrides):
    args = {
        "now": dca_time(30),  # Wednesday
        "symbol": "عیار",
        "best_ask_rial": 100_000,
        "best_bid_rial": 99_800,
        "quote_age_seconds": 2,
        "low_allowed_price_rial": 90_000,
        "high_allowed_price_rial": 110_000,
        "price_tick_size_rial": 100,
        "min_quantity": 1,
        "max_quantity": 1000,
        "available_cash_rial": 6_000_000,
    }
    args.update(overrides)
    return args


class WeeklyAyarDcaPolicyTests(unittest.TestCase):
    def test_tehran_week_starts_saturday(self):
        saturday = dca_time(26)
        wednesday = dca_time(30)
        thursday = dca_time(31)
        self.assertEqual(iran_week_key(saturday), "20261226")
        self.assertEqual(iran_week_key(wednesday), "20261226")
        self.assertEqual(iran_week_key(thursday), "20261226")

    def test_week_key_requires_timezone_aware_datetime(self):
        with self.assertRaisesRegex(DcaPolicyError, "TIMEZONE_AWARE"):
            iran_week_key(datetime(2026, 12, 30, 10, 0))

    def test_evaluation_window_uses_shared_gold_fund_calendar(self):
        self.assertTrue(is_dca_evaluation_window(dca_time(26, 12, 5)))  # Saturday
        self.assertTrue(is_dca_evaluation_window(dca_time(30, 17, 55)))  # Wednesday
        self.assertTrue(is_dca_evaluation_window(dca_time(31, 12, 5)))  # Thursday
        self.assertTrue(is_dca_evaluation_window(dca_time(31, 14, 55)))  # Thursday close buffer
        self.assertFalse(is_dca_evaluation_window(dca_time(31, 14, 56)))  # After Thursday window
        self.assertFalse(is_dca_evaluation_window(dca_time(31, 15, 0)))  # Thursday close
        self.assertFalse(is_dca_evaluation_window(dca_time(31, 11, 59)))  # Before session
        self.assertFalse(is_dca_evaluation_window(dca_time(31, 12, 4)))  # Opening buffer
        self.assertFalse(is_dca_evaluation_window(dca_time(30, 17, 56)))  # Closing buffer
        self.assertFalse(is_dca_evaluation_window(dca_time(25, 12, 30)))  # Friday

    def test_attempt_lock_blocks_any_state_after_submit_or_unknown(self):
        now = dca_time(30)
        self.assertTrue(weekly_attempt_is_blocked(
            now=now, state_week_key="20261226", state_status="SUBMITTED"
        ))
        self.assertTrue(weekly_attempt_is_blocked(
            now=now, state_week_key="20261226", state_status="UNKNOWN"
        ))
        self.assertFalse(weekly_attempt_is_blocked(
            now=now, state_week_key="20261226", state_status="PRECHECK_BLOCKED"
        ))
        self.assertFalse(weekly_attempt_is_blocked(
            now=now, state_week_key="20261219", state_status="SUBMITTED"
        ))

    def test_sizes_within_500k_toman_all_in_cap(self):
        result = calculate_weekly_order(**valid_args())
        self.assertEqual(result.week_key, "20261226")
        self.assertEqual(result.price_rial, 100_000)
        self.assertEqual(result.quantity, 49)
        self.assertEqual(result.notional_rial, 4_900_000)
        self.assertEqual(result.cash_buffer_rial, 49_000)
        self.assertEqual(result.required_cash_rial, 4_949_000)
        self.assertLessEqual(result.required_cash_rial, 5_000_000)

    def test_rejects_stale_quote(self):
        with self.assertRaisesRegex(DcaPolicyError, "STALE_BROKER_QUOTE"):
            calculate_weekly_order(**valid_args(quote_age_seconds=11))

    def test_rejects_wide_spread(self):
        with self.assertRaisesRegex(DcaPolicyError, "SPREAD_TOO_WIDE"):
            calculate_weekly_order(**valid_args(best_bid_rial=98_000))

    def test_rejects_wrong_symbol_or_price_outside_band(self):
        with self.assertRaisesRegex(DcaPolicyError, "UNEXPECTED_DCA_SYMBOL"):
            calculate_weekly_order(**valid_args(symbol="اطلس"))
        with self.assertRaisesRegex(DcaPolicyError, "ASK_OUTSIDE_BROKER_PRICE_BAND"):
            calculate_weekly_order(**valid_args(best_ask_rial=111_000, best_bid_rial=110_800))

    def test_rejects_invalid_tick_and_lot_limits(self):
        with self.assertRaisesRegex(DcaPolicyError, "ASK_PRICE_TICK_INVALID"):
            calculate_weekly_order(**valid_args(price_tick_size_rial=300))
        with self.assertRaisesRegex(DcaPolicyError, "BROKER_LOT_LIMITS_INVALID"):
            calculate_weekly_order(**valid_args(min_quantity=2, max_quantity=1))

    def test_does_not_increase_budget_to_meet_broker_minimum(self):
        with self.assertRaisesRegex(DcaPolicyError, "WEEKLY_BUDGET_BELOW_BROKER_MINIMUM"):
            calculate_weekly_order(**valid_args(
                best_ask_rial=4_000_000,
                best_bid_rial=3_990_000,
                low_allowed_price_rial=3_500_000,
                high_allowed_price_rial=4_500_000,
                price_tick_size_rial=1000,
                min_quantity=2,
                max_quantity=100,
            ))

    def test_rejects_insufficient_cash_and_budget_over_hard_cap(self):
        with self.assertRaisesRegex(DcaPolicyError, "INSUFFICIENT_AVAILABLE_CASH"):
            calculate_weekly_order(**valid_args(available_cash_rial=4_948_999))
        with self.assertRaisesRegex(DcaPolicyError, "WEEKLY_BUDGET_ABOVE_HARD_CAP"):
            calculate_weekly_order(**valid_args(budget_toman=500_001))


if __name__ == "__main__":
    unittest.main()
