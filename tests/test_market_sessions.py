import unittest
from datetime import datetime

from mofid.market_sessions import (
    classify_instrument,
    in_runner_window,
    market_state,
    runner_window,
)


class MarketSessionTests(unittest.TestCase):
    def tehran(self, hour, minute, weekday=6):
        # Aware UTC+03:30 datetime; fixed offset is sufficient for these fixtures.
        from datetime import timezone, timedelta
        return datetime(2026, 12, 6 + (weekday - 6), hour, minute, tzinfo=timezone(timedelta(hours=3, minutes=30)))

    def test_tehran_equity_market_opens_at_exactly_0900(self):
        self.assertEqual(market_state("equity", self.tehran(8, 59)), "PREOPEN")
        self.assertEqual(market_state("equity", self.tehran(9, 0)), "OPEN")
        self.assertEqual(market_state("equity", self.tehran(9, 1)), "OPEN")

    def test_equity_session_is_shorter_than_fixed_income(self):
        self.assertEqual(market_state("equity", self.tehran(13, 0)), "CLOSED")
        self.assertEqual(market_state("fixed_income", self.tehran(13, 0)), "OPEN")

    def test_fixed_income_runs_until_18(self):
        self.assertEqual(market_state("fixed_income", self.tehran(17, 59)), "OPEN")
        self.assertEqual(market_state("fixed_income", self.tehran(18, 1)), "CLOSED")

    def test_gold_silver_preopen_and_session(self):
        self.assertEqual(market_state("gold_silver", self.tehran(11, 50)), "PREOPEN")
        self.assertEqual(market_state("gold_silver", self.tehran(12, 5)), "OPEN")
        self.assertEqual(market_state("gold_silver", self.tehran(18, 1)), "CLOSED")

    def test_agriculture_session(self):
        self.assertEqual(market_state("agriculture", self.tehran(14, 30)), "OPEN")
        self.assertEqual(market_state("agriculture", self.tehran(15, 1)), "CLOSED")

    def test_thursday_gold_session_is_supported(self):
        from datetime import timezone, timedelta
        thursday = datetime(2026, 12, 10, 14, 0, tzinfo=timezone(timedelta(hours=3, minutes=30)))
        self.assertEqual(market_state("gold_silver", thursday), "OPEN")
        self.assertEqual(market_state("equity", thursday), "CLOSED")

    def test_friday_is_closed_for_known_markets(self):
        from datetime import timezone, timedelta
        friday = datetime(2026, 12, 11, 14, 0, tzinfo=timezone(timedelta(hours=3, minutes=30)))
        for market in ("equity", "fixed_income", "gold_silver", "agriculture"):
            self.assertEqual(market_state(market, friday), "CLOSED")

    def test_unknown_derivatives_are_not_assigned_a_fake_schedule(self):
        self.assertEqual(classify_instrument("اختیار خرید فولاد"), "instrument_specific")
        self.assertEqual(market_state("instrument_specific", self.tehran(10, 0)), "INSTRUMENT_SPECIFIC")

    def test_instrument_classifier_prioritizes_market_metadata(self):
        self.assertEqual(classify_instrument("صندوق نمونه", "درآمد ثابت"), "fixed_income")
        self.assertEqual(classify_instrument("صندوق نمونه", "ETF طلا"), "gold_silver")
        self.assertEqual(classify_instrument("نماد نمونه", "بازار فرابورس"), "equity")

    def test_runner_windows_cover_extended_day_without_overlap(self):
        morning = self.tehran(12, 0)
        afternoon = self.tehran(15, 0)
        self.assertTrue(in_runner_window(morning))
        self.assertTrue(in_runner_window(afternoon))
        self.assertEqual(runner_window(afternoon)[2], "EXTENDED_HOURS")
        gap = self.tehran(13, 12)
        self.assertFalse(in_runner_window(gap))

    def test_runner_has_thursday_commodity_window(self):
        from datetime import timezone, timedelta
        thursday = datetime(2026, 12, 10, 12, 30, tzinfo=timezone(timedelta(hours=3, minutes=30)))
        self.assertTrue(in_runner_window(thursday))
        self.assertEqual(runner_window(thursday)[2], "THURSDAY_COMMODITY")



    def test_thursday_commodity_session_closes_at_15(self):
        from datetime import timezone, timedelta
        tz = timezone(timedelta(hours=3, minutes=30))
        thursday_open = datetime(2026, 12, 10, 14, 59, tzinfo=tz)
        thursday_closed = datetime(2026, 12, 10, 15, 1, tzinfo=tz)
        self.assertEqual(market_state("gold_silver", thursday_open), "OPEN")
        self.assertEqual(market_state("gold_silver", thursday_closed), "CLOSED")

if __name__ == "__main__":
    unittest.main()
