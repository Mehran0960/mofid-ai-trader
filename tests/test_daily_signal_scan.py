import csv
import json
import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from mofid.daily_signal_scan import (
    MAX_UNIVERSE,
    classify_daily_history_breadth,
    combine_market_regimes,
    resolve_market_session_date,
    restore_paper_state,
    scan_candidates,
    select_paper_candidates,
    _write_report,
    _write_failure_report,
    select_history_universe,
    select_broker_history_universe,
    should_use_broker_universe,
    summarize_strategy_diagnostics,
)
from mofid.observations import SampledBar
from mofid.regime import MarketRegime
from mofid.strategy import Candle, STRATEGY_NAMES, Signal
from mofid.opportunity_policy import select_top_opportunities


def breakout_history(symbol="TEST", latest_date=20261206):
    closes = [
        100 + 0.18 * index + 2.0 * math.sin(index * 0.9)
        for index in range(150)
    ]
    closes[-1] = max(closes[-21:-1]) + 0.8
    bars = []
    for index, close in enumerate(closes):
        bars.append(SampledBar(
            symbol=symbol,
            timestamp_ms=1_000_000_000 + index * 86_400_000,
            trade_date=latest_date,
            candle=Candle(
                high=close + 0.3,
                low=close - 0.3,
                close=close,
                volume=2_000 if index == 149 else 1_000,
                open=close,
            ),
            volume_delta=1_000,
            value_delta=100_000,
            freshness_seconds=0,
            quality="NATIVE_TSETMC_ADJUSTED_DAILY_OHLC",
        ))
    return bars





def two_day_history(symbol, previous_close, current_close):
    return [
        SampledBar(
            symbol=symbol,
            timestamp_ms=1_800_000_000_000,
            trade_date=20261204,
            candle=Candle(
                open=previous_close,
                high=previous_close * 1.01,
                low=previous_close * 0.99,
                close=previous_close,
                volume=1_000,
            ),
            volume_delta=1_000,
            value_delta=previous_close * 1_000,
            freshness_seconds=0,
            quality="NATIVE_TSETMC_ADJUSTED_DAILY_OHLC",
        ),
        SampledBar(
            symbol=symbol,
            timestamp_ms=1_800_086_400_000,
            trade_date=20261205,
            candle=Candle(
                open=current_close,
                high=current_close * 1.01,
                low=current_close * 0.99,
                close=current_close,
                volume=1_000,
            ),
            volume_delta=1_000,
            value_delta=current_close * 1_000,
            freshness_seconds=0,
            quality="NATIVE_TSETMC_ADJUSTED_DAILY_OHLC",
        ),
    ]



class DailySignalScanTests(unittest.TestCase):
    def test_daily_scanner_queries_the_full_30_symbol_universe(self):
        selected = [{"symbol": f"S{i}"} for i in range(35)]
        requested = select_history_universe(selected)
        self.assertEqual(MAX_UNIVERSE, 50)
        self.assertEqual(len(requested), 35)
        self.assertEqual(requested[-1]["symbol"], "S34")

    def test_only_historically_selected_strategy_is_promoted_to_paper(self):
        candidates = [
            {"symbol": "A", "strategy": "trend_pullback"},
            {"symbol": "B", "strategy": "breakout_20"},
        ]
        paper = select_paper_candidates(candidates)
        self.assertEqual([item["symbol"] for item in paper], ["B"])

    def test_top_opportunity_shortlist_is_capped_and_only_uses_paper_eligible_setups(self):
        candidates = [
            {"symbol":"A","strategy":"breakout_20","paper_eligible":True,"market_regime":"BULL",
             "history_bars":150,"signal_score":80,"target_net_pct":4.0,
             "entry_min":99,"entry_max":100,"stop_reference":96,"target_reference":108},
            {"symbol":"B","strategy":"breakout_20","paper_eligible":True,"market_regime":"NEUTRAL",
             "history_bars":150,"signal_score":70,"target_net_pct":3.0,
             "entry_min":99,"entry_max":100,"stop_reference":95,"target_reference":108},
            {"symbol":"C","strategy":"breakout_20","paper_eligible":True,"market_regime":"BULL",
             "history_bars":150,"signal_score":90,"target_net_pct":5.0,
             "entry_min":99,"entry_max":100,"stop_reference":99.5,"target_reference":100.5},
            {"symbol":"D","strategy":"trend_pullback","paper_eligible":False,"market_regime":"BULL",
             "history_bars":150,"signal_score":99,"target_net_pct":9.0,
             "entry_min":99,"entry_max":100,"stop_reference":95,"target_reference":112},
        ]
        shortlist = select_top_opportunities(candidates, limit=3)
        self.assertEqual([item["symbol"] for item in shortlist], ["A","B"])
        self.assertLessEqual(len(shortlist), 3)
        self.assertTrue(all(item["live_execution_allowed"] is False for item in shortlist))
        self.assertTrue(all(item["order_authorized"] is False for item in shortlist))

    def test_top_opportunity_shortlist_never_requires_three_candidates(self):
        self.assertEqual(select_top_opportunities([{"symbol":"ONLY","paper_eligible":False}]), [])
        with self.assertRaises(ValueError):
            select_top_opportunities([], limit=4)

    def test_report_csv_accepts_all_current_candidate_fields(self):
        candidate = {
            "rank": 1,
            "symbol": "TEST",
            "strategy": "breakout_20",
            "paper_eligible": True,
            "signal_score": 80,
            "last_close": 100.0,
            "entry_min": 99.0,
            "entry_max": 101.0,
            "stop_reference": 95.0,
            "target_reference": 110.0,
            "target_net_pct": 5.0,
            "risk_multiplier": 1.0,
            "market_regime": "BULL",
            "history_bars": 150,
            "trade_date": 20261206,
            "signal_reason": "BREAKOUT_20",
            "entry_policy": "NEXT_SESSION_OPEN_ONLY_IF_WITHIN_ENTRY_BAND",
        }
        with TemporaryDirectory() as directory:
            output_dir = Path(directory)
            with patch("mofid.daily_signal_scan.OUTPUT_DIR", output_dir):
                with patch.dict("os.environ", {"GITHUB_STEP_SUMMARY": ""}):
                    _write_report({}, "# report", [candidate], None)
            csv_path = output_dir / "daily-opportunity-scan.csv"
            with csv_path.open(encoding="utf-8-sig", newline="") as handle:
                row = next(csv.DictReader(handle))
        self.assertEqual(row["symbol"], "TEST")
        self.assertEqual(row["risk_multiplier"], "1.0")
        self.assertEqual(row["entry_policy"], "NEXT_SESSION_OPEN_ONLY_IF_WITHIN_ENTRY_BAND")

    def test_failure_report_is_dated_and_explicitly_disables_live_orders(self):
        with TemporaryDirectory() as directory:
            output_dir = Path(directory)
            with patch("mofid.daily_signal_scan.OUTPUT_DIR", output_dir):
                with patch.dict("os.environ", {"GITHUB_STEP_SUMMARY": ""}):
                    result = _write_failure_report(
                        "2026-12-21T18:00:00+03:30",
                        "INSUFFICIENT_CURRENT_DAILY_HISTORY",
                        "NO_SHARED_SESSION_WITH_MINIMUM_SYMBOL_COVERAGE",
                        {"requested_market_date": 20261221, "history_fetch_failures": 50},
                    )
            payload = json.loads((output_dir / "daily-opportunity-scan.json").read_text(encoding="utf-8"))
        self.assertEqual(result, 2)
        self.assertEqual(payload["market_date"], 20261221)
        self.assertEqual(payload["market_date_source"], "CONFIRMED")
        self.assertEqual(payload["status"], "INSUFFICIENT_CURRENT_DAILY_HISTORY")
        self.assertEqual(payload["candidates"], [])
        self.assertFalse(payload["live_orders_enabled"])
        self.assertFalse(payload["private_account_data_used"])

    def test_strategy_diagnostics_count_candidates_without_changing_gates(self):
        diagnostics = summarize_strategy_diagnostics(
            {"TEST": breakout_history()},
            market_date=20261206,
            regime_label="BULL",
        )
        self.assertEqual(diagnostics["breakout_20"]["evaluated_symbols"], 1)
        self.assertEqual(diagnostics["breakout_20"]["candidates"], 1)
        self.assertFalse(diagnostics["breakout_20"]["blocked_by_regime"])

    def test_strategy_diagnostics_split_individual_failed_filters(self):
        with patch(
            "mofid.daily_signal_scan.analyze_long_entry",
            return_value=Signal(
                "WAIT", 20, "FILTERS_NOT_ALIGNED:EMA_TREND,RSI_RANGE"
            ),
        ):
            diagnostics = summarize_strategy_diagnostics(
                {"TEST": breakout_history()},
                market_date=20261206,
                regime_label="BULL",
            )
        self.assertEqual(
            diagnostics["trend_confluence"]["rejections"],
            {"EMA_TREND": 1, "RSI_RANGE": 1},
        )

    def test_strategy_diagnostics_explain_market_regime_blocks(self):
        diagnostics = summarize_strategy_diagnostics(
            {"TEST": breakout_history()},
            market_date=20261206,
            regime_label="BEAR",
        )
        self.assertTrue(diagnostics["breakout_20"]["blocked_by_regime"])
        self.assertEqual(diagnostics["breakout_20"]["evaluated_symbols"], 0)

    def test_daily_history_breadth_detects_bull_market(self):
        histories = {
            f"S{i}": two_day_history(f"S{i}", 100.0, 102.0)
            for i in range(5)
        }
        regime = classify_daily_history_breadth(histories, 20261205)
        self.assertEqual(regime.label, "BULL")
        self.assertEqual(regime.advance_ratio, 1.0)

    def test_daily_history_breadth_detects_bear_market(self):
        histories = {
            f"S{i}": two_day_history(f"S{i}", 100.0, 98.0)
            for i in range(5)
        }
        regime = classify_daily_history_breadth(histories, 20261205)
        self.assertEqual(regime.label, "BEAR")
        self.assertEqual(regime.advance_ratio, 0.0)

    def test_daily_history_breadth_returns_neutral_for_mixed_market(self):
        histories = {
            "A": two_day_history("A", 100.0, 102.0),
            "B": two_day_history("B", 100.0, 102.0),
            "C": two_day_history("C", 100.0, 102.0),
            "D": two_day_history("D", 100.0, 98.0),
            "E": two_day_history("E", 100.0, 98.0),
            "F": two_day_history("F", 100.0, 100.0),
        }
        regime = classify_daily_history_breadth(histories, 20261205)
        self.assertEqual(regime.label, "NEUTRAL")
        self.assertAlmostEqual(regime.advance_ratio, 0.6)

    def test_flat_daily_market_is_unknown_not_bearish(self):
        histories = {
            f"S{i}": two_day_history(f"S{i}", 100.0, 100.0)
            for i in range(5)
        }
        regime = classify_daily_history_breadth(histories, 20261205)
        self.assertEqual(regime.label, "UNKNOWN")
        self.assertEqual(regime.reason, "INSUFFICIENT_DAILY_MOVERS")

    def test_daily_advance_ratio_excludes_unchanged_instruments(self):
        histories = {
            "A": two_day_history("A", 100.0, 102.0),
            "B": two_day_history("B", 100.0, 102.0),
            "C": two_day_history("C", 100.0, 102.0),
            "D": two_day_history("D", 100.0, 102.0),
            "E": two_day_history("E", 100.0, 102.0),
            "F": two_day_history("F", 100.0, 98.0),
            "G": two_day_history("G", 100.0, 100.0),
            "H": two_day_history("H", 100.0, 100.0),
            "I": two_day_history("I", 100.0, 100.0),
            "J": two_day_history("J", 100.0, 100.0),
        }
        regime = classify_daily_history_breadth(histories, 20261205)
        self.assertEqual(regime.label, "BULL")
        self.assertAlmostEqual(regime.advance_ratio, 5 / 6)

    def test_daily_history_breadth_requires_minimum_cross_section(self):
        histories = {
            f"S{i}": two_day_history(f"S{i}", 100.0, 102.0)
            for i in range(4)
        }
        regime = classify_daily_history_breadth(histories, 20261205)
        self.assertEqual(regime.label, "UNKNOWN")

    def test_single_source_bull_is_neutral_for_reduced_risk(self):
        live = MarketRegime("UNKNOWN", None, None, None, "NO_LIVE_CONTEXT")
        daily = MarketRegime("BULL", 0.8, None, None, "DAILY_BREADTH")
        combined = combine_market_regimes(live, daily)
        self.assertEqual(combined.label, "NEUTRAL")
        self.assertEqual(combined.reason, "SINGLE_SOURCE_BULL_REDUCED_RISK")

    def test_two_bull_sources_are_required_for_full_bull(self):
        live = MarketRegime("BULL", None, True, True, "LIVE_BREADTH")
        daily = MarketRegime("BULL", 0.8, None, None, "DAILY_BREADTH")
        combined = combine_market_regimes(live, daily)
        self.assertEqual(combined.label, "BULL")

    def test_bear_from_either_source_overrides_bull(self):
        live = MarketRegime("BULL", None, True, True, "LIVE_BREADTH")
        daily = MarketRegime("BEAR", 0.2, None, None, "DAILY_BREADTH")
        combined = combine_market_regimes(live, daily)
        self.assertEqual(combined.label, "BEAR")

    def test_neutral_scan_candidates_carry_half_risk_multiplier(self):
        candidates = scan_candidates(
            {"TEST": breakout_history()},
            market_date=20261206,
            regime_label="NEUTRAL",
        )
        self.assertTrue(candidates)
        self.assertEqual(candidates[0]["risk_multiplier"], 0.5)

    def test_restore_reads_persistent_state_from_actions_cache_path(self):
        state = {
            "schema_version": 1,
            "starting_cash_rial": 100_000_000.0,
            "cash_rial": 95_000_000.0,
            "peak_equity_rial": 101_000_000.0,
            "daily_start_equity_rial": 99_000_000.0,
            "daily_start_date": 20261205,
            "last_processed_market_date": 20261205,
            "entries_this_session": 1,
            "daily_halted": False,
            "halted": False,
            "positions": [],
            "pending_entries": [],
            "closed_trades": [],
        }
        with TemporaryDirectory() as directory:
            output_dir = Path(directory)
            (output_dir / "paper-portfolio-state.json").write_text(
                json.dumps(state),
                encoding="utf-8",
            )
            with patch("mofid.daily_signal_scan.OUTPUT_DIR", output_dir):
                restored, source = restore_paper_state(100_000_000)

        self.assertEqual(source, "RESTORED_FROM_ACTIONS_CACHE")
        self.assertIsNotNone(restored)
        self.assertEqual(restored["cash_rial"], 95_000_000.0)
        self.assertEqual(restored["last_processed_market_date"], 20261205)

    def test_restore_uses_verified_seed_only_when_explicitly_allowed(self):
        with TemporaryDirectory() as directory:
            output_dir = Path(directory)
            with patch("mofid.daily_signal_scan.OUTPUT_DIR", output_dir):
                with patch.dict("os.environ", {"PAPER_STATE_ALLOW_SEED": "true"}):
                    restored, source = restore_paper_state(100_000_000)

        self.assertEqual(source, "BOOTSTRAPPED_VERIFIED_INITIAL_SEED")
        self.assertEqual(restored["starting_cash_rial"], 100_000_000.0)
        self.assertEqual(restored["last_processed_market_date"], 20261205)

    def test_missing_cache_fails_closed_when_seed_is_locked(self):
        with TemporaryDirectory() as directory:
            output_dir = Path(directory)
            with patch("mofid.daily_signal_scan.OUTPUT_DIR", output_dir):
                with patch.dict("os.environ", {"PAPER_STATE_ALLOW_SEED": "false"}):
                    restored, source = restore_paper_state(100_000_000)

        self.assertIsNone(restored)
        self.assertEqual(source, "PAPER_STATE_CACHE_MISSING_FAIL_CLOSED")

    def test_cached_portfolio_with_wrong_capital_fails_closed(self):
        state = {
            "schema_version": 1,
            "starting_cash_rial": 50_000_000.0,
            "cash_rial": 50_000_000.0,
            "peak_equity_rial": 50_000_000.0,
            "daily_start_equity_rial": 50_000_000.0,
            "daily_start_date": 20261205,
            "last_processed_market_date": 20261205,
            "positions": [],
            "pending_entries": [],
            "closed_trades": [],
        }
        with TemporaryDirectory() as directory:
            output_dir = Path(directory)
            (output_dir / "paper-portfolio-state.json").write_text(
                json.dumps(state),
                encoding="utf-8",
            )
            with patch("mofid.daily_signal_scan.OUTPUT_DIR", output_dir):
                restored, source = restore_paper_state(100_000_000)

        self.assertIsNone(restored)
        self.assertEqual(source, "PAPER_STATE_CAPITAL_MISMATCH")

    def test_scanner_ranks_qualified_candidates_and_sets_entry_band(self):
        candidates = scan_candidates(
            {"TEST": breakout_history()},
            market_date=20261206,
            regime_label="BULL",
        )

        self.assertTrue(candidates)
        candidate = candidates[0]
        self.assertEqual(candidate["symbol"], "TEST")
        self.assertIn(candidate["strategy"], STRATEGY_NAMES)
        self.assertLess(candidate["entry_min"], candidate["last_close"])
        self.assertGreater(candidate["entry_max"], candidate["last_close"])
        self.assertGreater(candidate["target_net_pct"], 0)

    def test_requested_session_requires_five_daily_history_symbols(self):
        histories = {
            f"S{i}": breakout_history(symbol=f"S{i}", latest_date=20261206)
            for i in range(5)
        }
        self.assertEqual(
            resolve_market_session_date(histories, 20261206),
            (20261206, "REQUESTED_MARKET_DATE_CONFIRMED"),
        )

    def test_stale_nonempty_market_monitor_universe_uses_latest_broker_session(self):
        rows = [
            {"trade_date": 20261216, "ins_code": "123456", "symbol": "OLD"},
            {"trade_date": 20261215, "ins_code": "123457", "symbol": "OLDER"},
        ]
        self.assertTrue(
            should_use_broker_universe(rows, today_trade_date=20261230, max_age_days=5)
        )

    def test_fresh_market_monitor_universe_does_not_force_broker_fallback(self):
        rows = [{"trade_date": 20261229, "ins_code": "123456", "symbol": "CURRENT"}]
        self.assertFalse(
            should_use_broker_universe(rows, today_trade_date=20261230, max_age_days=5)
        )

    def test_empty_or_future_market_monitor_universe_fails_over_to_broker(self):
        self.assertTrue(
            should_use_broker_universe([], today_trade_date=20261230, max_age_days=5)
        )
        self.assertTrue(
            should_use_broker_universe(
                [{"trade_date": 20270101}], today_trade_date=20261230, max_age_days=5
            )
        )

    def test_preopen_request_falls_back_to_latest_shared_history_date(self):
        histories = {
            f"S{i}": breakout_history(symbol=f"S{i}", latest_date=20261205)
            for i in range(5)
        }
        self.assertEqual(
            resolve_market_session_date(histories, 20261206),
            (20261205, "FALLBACK_TO_LATEST_SHARED_DAILY_HISTORY"),
        )

    def test_insufficient_shared_history_does_not_invent_a_session(self):
        histories = {
            f"S{i}": breakout_history(symbol=f"S{i}", latest_date=20261205)
            for i in range(4)
        }
        self.assertEqual(
            resolve_market_session_date(histories, 20261206),
            (None, "NO_SHARED_DAILY_HISTORY_DATE"),
        )

    def test_bear_regime_blocks_long_candidates(self):
        candidates = scan_candidates(
            {"TEST": breakout_history()},
            market_date=20261206,
            regime_label="BEAR",
        )
        self.assertEqual(candidates, [])

    def test_unknown_regime_blocks_new_candidates(self):
        candidates = scan_candidates(
            {"TEST": breakout_history()},
            market_date=20261206,
            regime_label="UNKNOWN",
        )
        self.assertEqual(candidates, [])

    def test_stale_instrument_history_is_excluded(self):
        candidates = scan_candidates(
            {"TEST": breakout_history(latest_date=20261205)},
            market_date=20261206,
            regime_label="BULL",
        )
        self.assertEqual(candidates, [])


    def test_broker_universe_is_accepted_only_for_same_tehran_session(self):
        rows = [
            {
                "ins_code": str(123450 + i),
                "symbol": f"S{i}",
                "traded_value": 1_000_000 + i,
                "traded_volume": 1000,
                "last_price": 1200 + i,
                "trade_date": 20261207,
            }
            for i in range(8)
        ]
        payload = {"rows": rows, "purpose": "HISTORICAL_UNIVERSE_DISCOVERY_ONLY"}
        day, selected = select_broker_history_universe(
            payload, expected_trade_date=20261207
        )
        self.assertEqual(day, 20261207)
        self.assertEqual(len(selected), 8)
        self.assertEqual(selected[0]["ins_code"], "123457")


    def test_broker_universe_accepts_valid_isins_when_tsetmc_codes_are_missing(self):
        rows = [
            {
                "ins_code": f"IR000000{i:04d}",
                "symbol": f"FUND{i}",
                "market_class": "fixed_income",
                "traded_value": 1_000_000 + i,
                "traded_volume": 1000,
                "last_price": 1200 + i,
                "trade_date": 20261229,
            }
            for i in range(1, 9)
        ]
        payload = {"rows": rows, "trade_date": 20261229}
        day, selected = select_broker_history_universe(
            payload, expected_trade_date=20261229
        )
        self.assertEqual(day, 20261229)
        self.assertEqual(len(selected), 8)
        self.assertTrue(all(row["ins_code"].startswith("IR") for row in selected))

    def test_daily_broker_universe_uses_class_balanced_rotating_selection(self):
        rows = []
        code = 300000
        for market_class, count in {
            "equity": 30, "fixed_income": 15, "gold_silver": 15,
            "agriculture": 10, "instrument_specific": 10,
        }.items():
            for offset in range(count):
                code += 1
                rows.append({
                    "ins_code": str(code),
                    "symbol": f"{market_class}_{offset}",
                    "market_class": market_class,
                    "traded_value": 10_000_000 - code,
                    "trade_date": 20261207,
                })
        payload = {"rows": rows}
        day, selected = select_broker_history_universe(
            payload, expected_trade_date=20261207, rotation_slot=0
        )
        counts = {}
        for row in selected:
            counts[row["market_class"]] = counts.get(row["market_class"], 0) + 1
        self.assertEqual(day, 20261207)
        self.assertEqual(counts, {
            "agriculture": 5, "equity": 20, "fixed_income": 10,
            "gold_silver": 10, "instrument_specific": 5,
        })

    def test_broker_universe_rejects_stale_session_and_thin_universe(self):
        old_rows = [{
            "ins_code":"123456","symbol":"OLD","traded_value":1000,
            "traded_volume":100,"last_price":100,"trade_date":20261206
        }]
        self.assertEqual(
            select_broker_history_universe(
                {"rows":old_rows}, expected_trade_date=20261207
            ),
            (None, []),
        )

if __name__ == "__main__":
    unittest.main()
