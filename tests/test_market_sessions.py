import unittest
from datetime import datetime, timezone, timedelta

from mofid.market_sessions import (
    classify_instrument,
    in_runner_window,
    in_offline_order_window,
    market_state,
    runner_window,
)


class MarketSessionTests(unittest.TestCase):
    def tehran(self, year, month, day, hour, minute):
        return datetime(
            year, month, day, hour, minute,
            tzinfo=timezone(timedelta(hours=3, minutes=30)),
        )

    def test_equity_old_and_new_hours_are_effective_dated(self):
        dec_27_open = self.tehran(2026, 12, 27, 9, 0)
        dec_27_after_close = self.tehran(2026, 12, 27, 12, 31)
        dec_29_open = self.tehran(2026, 12, 29, 9, 0)
        dec_29_extended = self.tehran(2026, 12, 29, 12, 45)
        dec_29_at_close = self.tehran(2026, 12, 29, 13, 0)
        dec_29_after_close = self.tehran(2026, 12, 29, 13, 1)
        self.assertEqual(market_state("equity", dec_27_open), "OPEN")
        self.assertEqual(market_state("equity", dec_27_after_close), "CLOSED")
        self.assertEqual(market_state("equity", dec_29_extended), "OPEN")
        self.assertEqual(market_state("equity", dec_29_at_close), "OPEN")
        self.assertEqual(market_state("equity", dec_29_after_close), "CLOSED")

    def test_selected_equity_tal_is_a_separate_non_continuous_phase(self):
        old_tal = self.tehran(2026, 12, 27, 12, 50)
        new_tal = self.tehran(2026, 12, 29, 13, 20)
        outside_tal = self.tehran(2026, 12, 29, 13, 10)
        self.assertEqual(market_state("equity", old_tal), "CLOSED")
        self.assertEqual(
            market_state("equity", old_tal, closing_auction_eligible=True),
            "CLOSING_AUCTION",
        )
        self.assertEqual(market_state("equity", new_tal), "CLOSED")
        self.assertEqual(
            market_state("equity", new_tal, closing_auction_eligible=True),
            "CLOSING_AUCTION",
        )
        self.assertEqual(
            market_state("equity", outside_tal, closing_auction_eligible=True),
            "CLOSED",
        )
        self.assertEqual(
            market_state(
                "equity", self.tehran(2026, 12, 29, 13, 20),
                closing_auction_eligible=False,
            ),
            "CLOSED",
        )

    def test_fixed_income_and_other_extended_funds_have_different_openings(self):
        at_0827 = self.tehran(2026, 12, 27, 8, 27)
        at_0830 = self.tehran(2026, 12, 27, 8, 30)
        at_0847 = self.tehran(2026, 12, 27, 8, 47)
        at_0900 = self.tehran(2026, 12, 27, 9, 0)
        self.assertEqual(market_state("fixed_income", at_0827), "PREOPEN")
        self.assertEqual(market_state("fixed_income", at_0830), "OPEN")
        self.assertEqual(market_state("extended_fund", at_0847), "PREOPEN")
        self.assertEqual(market_state("extended_fund", at_0900), "OPEN")
        self.assertEqual(market_state("fixed_income", self.tehran(2026, 12, 27, 17, 59)), "OPEN")
        self.assertEqual(market_state("extended_fund", self.tehran(2026, 12, 27, 18, 1)), "CLOSED")

    def test_gold_etf_hours_are_saturday_to_wednesday_only(self):
        self.assertEqual(
            market_state("gold_silver", self.tehran(2026, 12, 27, 11, 50)),
            "PREOPEN",
        )
        self.assertEqual(
            market_state("gold_silver", self.tehran(2026, 12, 27, 12, 5)),
            "OPEN",
        )
        self.assertEqual(
            market_state("gold_silver", self.tehran(2026, 12, 31, 14, 0)),
            "CLOSED",
        )
        self.assertEqual(
            market_state("gold_silver", self.tehran(2026, 12, 25, 14, 0)),
            "CLOSED",
        )

    def test_thursday_gold_certificates_are_not_gold_etfs(self):
        self.assertEqual(
            market_state(
                "gold_silver_certificates",
                self.tehran(2026, 12, 31, 14, 0),
            ),
            "OPEN",
        )
        self.assertEqual(
            market_state(
                "gold_silver_certificates",
                self.tehran(2026, 12, 31, 15, 1),
            ),
            "CLOSED",
        )

    def test_non_saffron_commodity_receipts_have_distinct_thursday_open(self):
        self.assertEqual(
            market_state("agriculture", self.tehran(2026, 12, 31, 11, 35)),
            "PREOPEN",
        )
        self.assertEqual(
            market_state("agriculture", self.tehran(2026, 12, 31, 11, 50)),
            "OPEN",
        )
        self.assertEqual(
            market_state("agriculture", self.tehran(2026, 12, 27, 12, 5)),
            "OPEN",
        )
        self.assertEqual(
            market_state("agriculture", self.tehran(2026, 12, 25, 14, 0)),
            "CLOSED",
        )

    def test_energy_instruments_and_physical_market_are_not_conflated(self):
        self.assertEqual(
            market_state("energy_instruments", self.tehran(2026, 12, 27, 8, 56)),
            "PREOPEN",
        )
        self.assertEqual(
            market_state("energy_instruments", self.tehran(2026, 12, 27, 9, 0)),
            "OPEN",
        )
        self.assertEqual(
            market_state("energy_instruments", self.tehran(2026, 12, 27, 15, 0)),
            "OPEN",
        )
        self.assertEqual(
            market_state("energy_instruments", self.tehran(2026, 12, 27, 15, 1)),
            "CLOSED",
        )
        self.assertEqual(
            market_state("energy_physical", self.tehran(2026, 12, 27, 8, 59)),
            "CLOSED",
        )
        self.assertEqual(
            market_state("energy_physical", self.tehran(2026, 12, 27, 9, 0)),
            "OPEN",
        )
        self.assertEqual(
            market_state("energy_physical", self.tehran(2026, 12, 27, 15, 0)),
            "OPEN",
        )
        self.assertEqual(
            market_state("energy_physical", self.tehran(2026, 12, 27, 15, 1)),
            "CLOSED",
        )
        self.assertEqual(
            market_state("energy_instruments", self.tehran(2026, 12, 31, 10, 0)),
            "CLOSED",
        )

    def test_instrument_classifier_splits_important_asset_classes(self):
        self.assertEqual(classify_instrument("صندوق نمونه", "درآمد ثابت"), "fixed_income")
        self.assertEqual(classify_instrument("صندوق نمونه", "ملکی و مستغلات"), "extended_fund")
        self.assertEqual(classify_instrument("صندوق عیار", "ETF طلا"), "gold_silver")
        self.assertEqual(
            classify_instrument("گواهی سپرده شمش طلا"),
            "gold_silver_certificates",
        )
        self.assertEqual(classify_instrument("گواهی سپرده زعفران"), "instrument_specific")
        self.assertEqual(classify_instrument("گواهی سپرده گندم"), "agriculture")
        self.assertEqual(classify_instrument("صندوق سهامی"), "equity")
        self.assertEqual(classify_instrument("بازار فیزیکی برق"), "energy_physical")
        self.assertEqual(classify_instrument("قرارداد سلف موازی استاندارد برق"), "energy_instruments")
        self.assertEqual(classify_instrument("گواهی ظرفیت بورس انرژی"), "energy_instruments")
        self.assertEqual(classify_instrument("ضفنقره11031", "نقره"), "option")
        self.assertEqual(classify_instrument("طبان10001"), "option")
        self.assertEqual(classify_instrument("قرارداد اختیار خرید فولاد"), "option")
        self.assertEqual(classify_instrument("نماد ناشناخته"), "instrument_specific")
        self.assertEqual(
            market_state("option", self.tehran(2026, 12, 27, 10, 0)),
            "INSTRUMENT_SPECIFIC",
        )
        self.assertEqual(
            market_state("instrument_specific", self.tehran(2026, 12, 27, 10, 0)),
            "INSTRUMENT_SPECIFIC",
        )

    def test_thursday_is_supported_for_commodity_certificates_but_not_etfs_or_shares(self):
        thursday = self.tehran(2026, 12, 31, 14, 0)
        self.assertEqual(market_state("gold_silver", thursday), "CLOSED")
        self.assertEqual(market_state("gold_silver_certificates", thursday), "OPEN")
        self.assertEqual(market_state("agriculture", thursday), "OPEN")
        self.assertEqual(market_state("equity", thursday), "CLOSED")

    def test_same_day_offline_order_windows_sat_wed_and_thursday(self):
        self.assertTrue(in_offline_order_window(self.tehran(2026, 12, 27, 18, 10)))
        self.assertTrue(in_offline_order_window(self.tehran(2026, 12, 30, 23, 55)))
        self.assertTrue(in_offline_order_window(self.tehran(2026, 12, 31, 15, 10)))
        self.assertTrue(in_offline_order_window(self.tehran(2026, 12, 31, 23, 55)))
        self.assertFalse(in_offline_order_window(self.tehran(2026, 12, 27, 18, 9)))
        self.assertFalse(in_offline_order_window(self.tehran(2026, 12, 27, 23, 56)))
        self.assertFalse(in_offline_order_window(self.tehran(2026, 12, 31, 15, 9)))
        self.assertFalse(in_offline_order_window(self.tehran(2026, 12, 25, 20, 0)))

    def test_runner_windows_cover_sessions_without_overlap(self):
        self.assertTrue(in_runner_window(self.tehran(2026, 12, 27, 12, 0)))
        self.assertTrue(in_runner_window(self.tehran(2026, 12, 27, 15, 0)))
        self.assertEqual(
            runner_window(self.tehran(2026, 12, 27, 15, 0))[2],
            "EXTENDED_HOURS",
        )
        self.assertFalse(in_runner_window(self.tehran(2026, 12, 27, 13, 12)))
        self.assertTrue(in_runner_window(self.tehran(2026, 12, 31, 12, 30)))
        self.assertEqual(
            runner_window(self.tehran(2026, 12, 31, 12, 30))[2],
            "THURSDAY_COMMODITY",
        )


if __name__ == "__main__":
    unittest.main()
