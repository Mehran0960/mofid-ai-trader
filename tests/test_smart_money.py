import unittest
from datetime import datetime, timezone, timedelta

from mofid.smart_money import (
    CapitalRotationTracker,
    SmartMoneyTracker,
    analyze_instrument_flow,
    build_market_flow_report,
    build_sustained_flow_watchlist,
    market_watch_freshness,
    select_flow_universe,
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
    def test_detects_legal_accumulation_from_real_sellers(self):
        flow = flow_row(
            real_buy=1_000_000,
            real_sell=3_000_000,
            legal_buy=3_000_000,
            legal_sell=500_000,
        )
        item = analyze_instrument_flow(market_row(), flow)
        self.assertIsNotNone(item)
        self.assertEqual(item["signal_state"], "ACCUMULATION_WATCH")
        self.assertGreater(item["smart_money_score"], 68)
        self.assertTrue(item["flow_values_are_estimated"])
        self.assertEqual(item["institutional_flow_direction"], "LEGAL_INFLOW")
        self.assertIn("LEGAL_NET_BUY_FROM_REAL_SELLERS", item["evidence"])
        self.assertIn("REAL_SELLING_PRESSURE", item["evidence"])

    def test_detects_distribution_when_large_participant_flow_is_negative(self):
        market = market_row(last=98.0, vwap=102.0, book_bid=100_000_000, book_ask=900_000_000)
        flow = flow_row(
            real_buy=3_500_000,
            real_sell=500_000,
            legal_buy=200_000,
            legal_sell=3_200_000,
            real_buy_count=80,
            real_sell_count=100,
            legal_buy_count=2,
            legal_sell_count=6,
        )
        item = analyze_instrument_flow(market, flow)
        self.assertIsNotNone(item)
        self.assertEqual(item["signal_state"], "DISTRIBUTION_WARNING")
        self.assertLess(item["smart_money_score"], 35)
        self.assertEqual(item["institutional_flow_direction"], "LEGAL_OUTFLOW")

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
        signal = analyze_instrument_flow(market_row(), flow_row(real_buy=1_000_000, real_sell=3_000_000, legal_buy=3_000_000, legal_sell=500_000))
        first = tracker.observe([signal])
        self.assertEqual(first, [])
        second = tracker.observe([signal])
        self.assertEqual(len(second), 1)
        self.assertEqual(second[0]["sustained_state"], "SUSTAINED_ACCUMULATION")

    def test_neutral_snapshot_breaks_accumulation_persistence(self):
        tracker = SmartMoneyTracker(history_size=3, min_confirmations=2)
        signal = analyze_instrument_flow(market_row(), flow_row(real_buy=1_000_000, real_sell=3_000_000, legal_buy=3_000_000, legal_sell=500_000))
        neutral = dict(signal, signal_state="OBSERVE_ONLY")
        tracker.observe([signal])
        tracker.observe([neutral])
        self.assertEqual(tracker.observe([neutral]), [])

    def test_missing_or_ineligible_symbol_breaks_persistence(self):
        tracker = SmartMoneyTracker(history_size=3, min_confirmations=2)
        signal = analyze_instrument_flow(market_row(), flow_row(real_buy=1_000_000, real_sell=3_000_000, legal_buy=3_000_000, legal_sell=500_000))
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


    def test_select_flow_universe_is_fresh_and_stratified_by_asset_class(self):
        now = datetime(2026, 12, 6, 11, 0, 30, tzinfo=timezone(timedelta(hours=3, minutes=30)))
        rows = [
            market_row(code="100000001", symbol="سهام الف", yval=300, turnover=10_000_000_000),
            market_row(code="100000002", symbol="سهام ب", yval=300, turnover=20_000_000_000),
            market_row(code="200000001", symbol="صندوق طلا", yval=305, turnover=8_000_000_000),
            market_row(code="200000002", symbol="صندوق طلا دوم", yval=305, turnover=12_000_000_000),
            market_row(code="300000001", symbol="سهام قدیمی", yval=300, turnover=99_000_000_000),
        ]
        rows[-1]["hEven"] = 105000
        result = select_flow_universe(
            rows,
            now=now,
            limits={"equity": 1, "gold_fund": 1},
        )
        self.assertEqual(result["eligible_count"], 4)
        self.assertEqual(result["selected_count"], 2)
        selected_codes = {row["insCode"] for row in result["rows"]}
        self.assertEqual(selected_codes, {"100000002", "200000002"})
        self.assertEqual(result["coverage"]["equity"]["selected_turnover_coverage_pct"], 66.7)
        self.assertEqual(result["coverage"]["gold_fund"]["selected_turnover_coverage_pct"], 60.0)

    def test_select_flow_universe_excludes_wrong_trade_date_and_stale_rows(self):
        now = datetime(2026, 12, 6, 11, 0, 30, tzinfo=timezone(timedelta(hours=3, minutes=30)))
        current = market_row(code="100000001", yval=300)
        current["dEven"] = 20261206
        yesterday = market_row(code="100000002", yval=300)
        yesterday["dEven"] = 20261205
        stale = market_row(code="100000003", yval=300)
        stale["hEven"] = 104000
        result = select_flow_universe(
            [current, yesterday, stale],
            now=now,
            limits={"equity": 10},
        )
        self.assertEqual(result["eligible_count"], 1)
        self.assertEqual(result["selected_count"], 1)
        self.assertEqual(result["rows"][0]["insCode"], "100000001")

    def test_capital_rotation_requires_two_fresh_confirmations(self):
        tracker = CapitalRotationTracker(history_size=3, min_confirmations=2)
        report = {
            "freshness": {"status": "FRESH"},
            "asset_flows": {
                "equity": {
                    "flow_direction": "INFLOW",
                    "legal_flow_direction": "LEGAL_INFLOW",
                    "instruments": 8,
                    "eligible_instruments": 10,
                    "market_turnover_coverage_pct": 75.0,
                    "turnover_rial": 100_000_000_000,
                    "real_net_value_rial_estimate": 2_000_000_000,
                    "legal_net_value_rial_estimate": 3_000_000_000,
                    "institutional_net_flow_rial_estimate": 3_000_000_000,
                    "institutional_net_flow_turnover_pct": 3.0,
                    "positive_legal_flow_share_pct": 75.0,
                },
                "gold_fund": {
                    "flow_direction": "INFLOW",
                    "legal_flow_direction": "LEGAL_INFLOW",
                    "instruments": 4,
                    "eligible_instruments": 5,
                    "market_turnover_coverage_pct": 80.0,
                    "turnover_rial": 40_000_000_000,
                    "real_net_value_rial_estimate": 1_000_000_000,
                    "legal_net_value_rial_estimate": 1_000_000_000,
                    "institutional_net_flow_rial_estimate": 1_000_000_000,
                    "institutional_net_flow_turnover_pct": 2.5,
                    "positive_legal_flow_share_pct": 75.0,
                },
            },
        }
        first = tracker.observe(report)
        self.assertEqual(first["market_flow_state"], "MIXED_OR_UNCONFIRMED")
        second = tracker.observe(report)
        self.assertEqual(second["market_flow_state"], "CAPITAL_INFLOW_DOMINANT")
        self.assertEqual(second["leading_sustained_inflow_class"], "equity")
        self.assertEqual(second["sustained_inflow_classes"], 2)

    def test_capital_rotation_fails_closed_on_stale_or_low_coverage_data(self):
        tracker = CapitalRotationTracker(history_size=3, min_confirmations=2)
        stale = tracker.observe({
            "freshness": {"status": "STALE"},
            "asset_flows": {"equity": {"flow_direction": "INFLOW"}},
        })
        self.assertEqual(stale["status"], "BLOCKED_STALE_OR_UNVERIFIED_DATA")
        blocked = tracker.observe({
            "freshness": {"status": "FRESH"},
            "asset_flows": {
                "equity": {
                    "flow_direction": "INSUFFICIENT_COVERAGE",
                    "instruments": 2,
                    "market_turnover_coverage_pct": 12.0,
                }
            },
        })
        self.assertEqual(blocked["asset_rotation"][0]["sustained_state"], "UNCONFIRMED")
        self.assertIsNone(blocked["leading_sustained_inflow_class"])

    def test_market_flow_report_requires_broad_asset_class_coverage(self):
        now = datetime(2026, 12, 6, 11, 0, 30, tzinfo=timezone(timedelta(hours=3, minutes=30)))
        rows = [
            market_row(code=str(index), symbol=f"نماد{index}", yval=300)
            for index in range(1, 4)
        ]
        flows = [flow_row(code=str(index)) for index in range(1, 4)]
        report = build_market_flow_report(
            rows,
            flows,
            freshness={"status": "FRESH"},
            market_coverage={
                "equity": {
                    "eligible_instruments": 30,
                    "eligible_turnover_rial": 100_000_000_000,
                }
            },
        )
        self.assertEqual(report["flow_join_coverage_pct"], 100.0)
        self.assertEqual(report["asset_flows"]["equity"]["flow_direction"], "INSUFFICIENT_COVERAGE")


    def test_contradictory_real_and_legal_buying_is_not_smart_money(self):
        flow = flow_row(
            real_buy=3_000_000,
            real_sell=1_000_000,
            legal_buy=3_000_000,
            legal_sell=500_000,
        )
        item = analyze_instrument_flow(market_row(), flow)
        self.assertIsNotNone(item)
        self.assertEqual(item["signal_state"], "OBSERVE_ONLY")
        self.assertEqual(item["institutional_flow_direction"], "UNCONFIRMED")
        self.assertIn("REAL_LEGAL_FLOW_NOT_ALIGNED", item["evidence"])

    def test_asset_class_direction_uses_legal_flow_with_real_counterflow(self):
        rows = [
            market_row(code=str(index), symbol=f"نماد{index}", yval=300)
            for index in range(1, 4)
        ]
        flows = [
            flow_row(
                code=str(index),
                real_buy=1_000_000,
                real_sell=3_000_000,
                legal_buy=3_000_000,
                legal_sell=1_000_000,
            )
            for index in range(1, 4)
        ]
        report = build_market_flow_report(
            rows,
            flows,
            freshness={"status": "FRESH"},
            market_coverage={
                "equity": {
                    "eligible_instruments": 3,
                    "eligible_turnover_rial": 30_000_000_000,
                }
            },
        )
        group = report["asset_flows"]["equity"]
        self.assertEqual(group["flow_direction"], "INFLOW")
        self.assertEqual(group["institutional_flow_direction"], "LEGAL_INFLOW")
        self.assertGreater(group["legal_net_flow_turnover_pct"], 0)
        self.assertLess(group["real_net_flow_turnover_pct"], 0)


    def test_execution_watchlist_requires_both_sustained_symbol_and_class_flow(self):
        rotation = {
            "status": "OK",
            "asset_rotation": [
                {"asset_class": "equity", "sustained_state": "SUSTAINED_INFLOW"},
                {"asset_class": "gold_fund", "sustained_state": "SUSTAINED_OUTFLOW"},
            ],
        }
        def candidate(code, asset_class, state, mapping="EXACT_ACTIVE_MATCH"):
            return {
                "ins_code": code,
                "symbol": "نماد-" + code,
                "asset_class": asset_class,
                "sustained_state": state,
                "broker_mapping_status": mapping,
                "broker_isin": "IR" + code if mapping == "EXACT_ACTIVE_MATCH" else None,
                "smart_money_score": 82 if state == "SUSTAINED_ACCUMULATION" else 24,
                "legal_flow_turnover_pct": 2.5 if state == "SUSTAINED_ACCUMULATION" else -2.0,
                "real_flow_turnover_pct": -2.3 if state == "SUSTAINED_ACCUMULATION" else 1.8,
                "price_change_pct": 1.2 if state == "SUSTAINED_ACCUMULATION" else -1.4,
                "vwap_premium_pct": 0.8 if state == "SUSTAINED_ACCUMULATION" else -0.9,
                "turnover_rial": 10_000_000_000,
            }
        result = build_sustained_flow_watchlist([
            candidate("100000001", "equity", "SUSTAINED_ACCUMULATION"),
            candidate("200000001", "gold_fund", "SUSTAINED_ACCUMULATION"),
            candidate("200000002", "gold_fund", "SUSTAINED_DISTRIBUTION"),
            candidate("100000002", "equity", "SUSTAINED_DISTRIBUTION"),
            candidate("100000003", "equity", "SUSTAINED_ACCUMULATION", "NO_EXACT_MATCH"),
        ], rotation)
        self.assertEqual(result["status"], "OK")
        self.assertEqual([x["symbol"] for x in result["buy_watch"]], ["نماد-100000001"])
        self.assertEqual([x["symbol"] for x in result["distribution_watch"]], ["نماد-200000002"])
        self.assertFalse(result["broker_orders_submitted"])

    def test_execution_watchlist_blocks_when_rotation_is_unavailable(self):
        result = build_sustained_flow_watchlist([], {"status": "BLOCKED_STALE_OR_UNVERIFIED_DATA"})
        self.assertEqual(result["status"], "BLOCKED_ROTATION_UNAVAILABLE")
        self.assertEqual(result["buy_watch"], [])
        self.assertEqual(result["distribution_watch"], [])
        self.assertFalse(result["broker_orders_submitted"])


if __name__ == "__main__":
    unittest.main()
