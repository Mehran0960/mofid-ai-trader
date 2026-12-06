import unittest
from datetime import datetime, timezone, timedelta

from mofid.smart_money import (
    SmartMoneyTracker,
    analyze_instrument_flow,
    build_market_flow_report,
    market_watch_freshness,
)


def market_row(
    code="123456789",
    *,
    symbol="نمونه",
    yval=300,
    flow=1,
    last=105.0,
    previous=100.0,
    vwap=102.0,
    turnover=10_000_000_000,
    book_bid=800_000_000,
    book_ask=200_000_000,
):
    volume = turnover / vwap
    return {
        "insCode": code,
        "lva": symbol,
        "lvc": "شرکت نمونه",
        "yVal": yval,
        "flow": flow,
        "pdv": last,
        "py": previous,
        "pcl": last,
        "qtj": volume,
        "qtc": turnover,
        "hEven": 110000,
        "blDs": [
            {"n": 1, "qmd": book_bid / 2 / 100, "pmd": 100, "qmo": book_ask / 2 / 100, "pmo": 100},
            {"n": 2, "qmd": book_bid / 2 / 100, "pmd": 100, "qmo": book_ask / 2 / 100, "pmo": 100},
        ],
    }


def flow_row(
    code="123456789",
    *,
    real_buy=3_000_000,
    real_sell=1_000_000,
    legal_buy=3_000_000,
    legal_sell=500_000,
    real_buy_count=100,
    real_sell_count=100,
    legal_buy_count=4,
    legal_sell_count=2,
):
    return {
        "insCode": code,
        "buy_I_Volume": real_buy,
        "sell_I_Volume": real_sell,
        "buy_N_Volume": legal_buy,
        "sell_N_Volume": legal_sell,
        "buy_CountI": real_buy_count,
        "sell_CountI": real_sell_count,
        "buy_CountN": legal_buy_count,
        "sell_CountN": legal_sell_count,
    }


class SmartMoneyTests(unittest.TestCase):
    def test_detects_aligned_legal_and_retail_accumulation(self):
        item = analyze_instrument_flow(market_row(), flow_row())
        self.assertIsNotNone(item)
        self.assertEqual(item["signal_state"], "ACCUMULATION_WATCH")
        self.assertGreater(item["smart_money_score"], 68)
        self.assertTrue(item["flow_values_are_estimated"])
        self.assertIn("LEGAL_NET_BUY", item["evidence"])
        self.assertIn("REAL_NET_BUY", item["evidence"])

    def test_detects_distribution_when_large_participant_flow_is_negative(self):
        market = market_row(last=98.0, vwap=102.0, book_bid=100_000_000, book_ask=900_000_000)
        flow = flow_row(
            real_buy=500_000,
            real_sell=3_500_000,
            legal_buy=200_000,
            legal_sell=3_200_000,
            real_buy_count=100,
            real_sell_count=80,
            legal_buy_count=2,
            legal_sell_count=6,
        )
        item = analyze_instrument_flow(market, flow)
        self.assertIsNotNone(item)
        self.assertEqual(item["signal_state"], "DISTRIBUTION_WARNING")
        self.assertLess(item["smart_money_score"], 35)

    def test_does_not_call_a_single_signal_smart_money(self):
        market = market_row(
            last=102.0,
            previous=102.0,
            vwap=101.8,
            book_bid=500_000_000,
            book_ask=500_000_000,
        )
        flow = flow_row(
            real_buy=2_000_000,
            real_sell=1_900_000,
            legal_buy=2_000_000,
            legal_sell=1_990_000,
            real_buy_count=100,
            real_sell_count=100,
            legal_buy_count=100,
            legal_sell_count=100,
        )
        item = analyze_instrument_flow(market, flow)
        self.assertIsNotNone(item)
        self.assertEqual(item["signal_state"], "OBSERVE_ONLY")

    def test_options_are_excluded_from_first_long_only_screener(self):
        self.assertIsNone(analyze_instrument_flow(
            market_row(yval=311, symbol="ضهرم"),
            flow_row(),
        ))

    def test_leveraged_and_market_maker_funds_are_excluded(self):
        for symbol in ("صندوق اهرم", "صندوق سهامی اهرمی", "صندوق اختصاصی بازارگردانی"):
            self.assertIsNone(analyze_instrument_flow(
                market_row(symbol=symbol, yval=305),
                flow_row(),
            ))

    def test_illiquid_or_zero_turnover_rows_are_excluded(self):
        self.assertIsNone(analyze_instrument_flow(
            market_row(turnover=100_000),
            flow_row(),
        ))

    def test_missing_market_flow_join_is_excluded(self):
        report = build_market_flow_report([market_row()], [])
        self.assertEqual(report["eligible_instruments"], 0)
        self.assertEqual(report["accumulation_count"], 0)

    def test_market_flow_report_aggregates_by_asset_class(self):
        rows = [
            market_row(code="1", symbol="نماد۱", yval=300),
            market_row(code="2", symbol="صندوق طلا", yval=305),
        ]
        flows = [flow_row(code="1"), flow_row(code="2")]
        report = build_market_flow_report(rows, flows)
        self.assertEqual(report["eligible_instruments"], 2)
        self.assertIn("equity", report["asset_flows"])
        self.assertIn("gold_fund", report["asset_flows"])

    def test_persistence_requires_multiple_confirmations(self):
        tracker = SmartMoneyTracker(history_size=3, min_confirmations=2)
        signal = analyze_instrument_flow(market_row(), flow_row())
        first = tracker.observe([signal])
        self.assertEqual(first, [])
        second = tracker.observe([signal])
        self.assertEqual(len(second), 1)
        self.assertEqual(second[0]["sustained_state"], "SUSTAINED_ACCUMULATION")

    def test_neutral_snapshot_breaks_accumulation_persistence(self):
        tracker = SmartMoneyTracker(history_size=3, min_confirmations=2)
        signal = analyze_instrument_flow(market_row(), flow_row())
        neutral = dict(signal, signal_state="OBSERVE_ONLY")
        tracker.observe([signal])
        tracker.observe([neutral])
        self.assertEqual(tracker.observe([neutral]), [])

    def test_missing_or_ineligible_symbol_breaks_persistence(self):
        tracker = SmartMoneyTracker(history_size=3, min_confirmations=2)
        signal = analyze_instrument_flow(market_row(), flow_row())
        tracker.observe([signal], complete_snapshot_codes=["123456789"])
        tracker.observe([], complete_snapshot_codes=["123456789"])
        self.assertEqual(
            tracker.observe([signal], complete_snapshot_codes=["123456789"]),
            [],
        )

    def test_event_clock_freshness_accepts_current_feed_without_deven(self):
        now = datetime(2026, 12, 6, 11, 0, 30, tzinfo=timezone(timedelta(hours=3, minutes=30)))
        result = market_watch_freshness(
            [{"hEven": 110025, "dEven": 0}],
            now=now,
        )
        self.assertEqual(result["status"], "FRESH")
        self.assertEqual(result["age_seconds"], 5)

    def test_old_event_clock_is_stale(self):
        now = datetime(2026, 12, 6, 11, 0, 30, tzinfo=timezone(timedelta(hours=3, minutes=30)))
        result = market_watch_freshness([{"hEven": 104000}], now=now)
        self.assertEqual(result["status"], "STALE")

    def test_invalid_freshness_clock_is_not_accepted(self):
        result = market_watch_freshness([{"hEven": 129999}])
        self.assertEqual(result["status"], "INVALID_EVENT_TIME")


if __name__ == "__main__":
    unittest.main()
