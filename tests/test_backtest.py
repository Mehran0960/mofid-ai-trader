import unittest
from unittest.mock import patch

from mofid.backtest import BacktestConfig, run_backtest
from mofid.observations import SampledBar
from mofid.strategy import Candle, Signal


def build_bars(symbol="TEST", day=20261206, count=61, start_ms=1_000_000_000):
    bars = []
    for index in range(count):
        bars.append(SampledBar(
            symbol=symbol,
            timestamp_ms=start_ms + index * 60_000,
            trade_date=day,
            candle=Candle(
                high=10_000.1,
                low=9_999.9,
                close=10_000.0,
                volume=1_000.0,
            ),
            volume_delta=1_000.0,
            value_delta=10_000_000.0,
            freshness_seconds=1.0,
        ))
    return bars


def candidate_for(candles, **kwargs):
    if len(candles) < 60:
        return Signal("WAIT", 0, "INSUFFICIENT_HISTORY")
    entry = candles[-1].close
    return Signal(
        "BUY_CANDIDATE",
        100,
        "TEST_CANDIDATE",
        entry_price=entry,
        stop_price=entry - 0.5,
        target_price=entry + 2.0,
    )


class BacktestTests(unittest.TestCase):
    def test_entry_is_filled_on_next_observation_not_signal_bar(self):
        bars = build_bars()
        with patch("mofid.backtest.analyze_long_entry", side_effect=candidate_for):
            result = run_backtest({"TEST": bars})

        self.assertEqual(result.trade_count, 1)
        trade = result.trades[0]
        self.assertGreater(trade.entry_at_ms, trade.signal_at_ms)
        self.assertEqual(trade.exit_reason, "SESSION_END")
        self.assertLess(trade.net_pnl_rial, 0)
        self.assertEqual(result.data_quality, "SAMPLED_POINT_TO_POINT_NOT_NATIVE_OHLC")


    def test_stop_first_rule_applies_to_the_entry_bar_itself(self):
        bars = build_bars(count=61)
        bars[60] = SampledBar(
            symbol="TEST",
            timestamp_ms=bars[60].timestamp_ms,
            trade_date=bars[60].trade_date,
            candle=Candle(
                open=10_000,
                high=10_003,
                low=9_998,
                close=10_000,
                volume=1_000,
            ),
            volume_delta=1_000,
            value_delta=10_000_000,
            freshness_seconds=0,
        )
        with patch("mofid.backtest.analyze_long_entry", side_effect=candidate_for):
            result = run_backtest({"TEST": bars})

        self.assertEqual(result.trade_count, 1)
        self.assertEqual(result.trades[0].exit_reason, "STOP_FIRST_BOTH_TOUCHED")
        self.assertEqual(result.trades[0].entry_at_ms, result.trades[0].exit_at_ms)

    def test_stop_wins_if_sampled_bar_touches_stop_and_target(self):
        bars = build_bars(count=62)
        bars[61] = SampledBar(
            symbol="TEST",
            timestamp_ms=bars[61].timestamp_ms,
            trade_date=bars[61].trade_date,
            candle=Candle(high=10_003, low=9_998, close=10_000, volume=1_000),
            volume_delta=1_000,
            value_delta=10_000_000,
            freshness_seconds=1,
        )
        with patch("mofid.backtest.analyze_long_entry", side_effect=candidate_for):
            result = run_backtest({"TEST": bars})

        self.assertEqual(result.trade_count, 1)
        self.assertEqual(result.trades[0].exit_reason, "STOP_FIRST_BOTH_TOUCHED")
        self.assertLess(result.trades[0].net_pnl_rial, 0)

    def test_minimum_online_order_value_can_block_a_candidate(self):
        bars = build_bars()
        config = BacktestConfig(min_online_buy_order_value_rial=20_000_000)
        with patch("mofid.backtest.analyze_long_entry", side_effect=candidate_for):
            result = run_backtest({"TEST": bars}, config)

        self.assertEqual(result.trade_count, 0)
        self.assertEqual(result.final_equity_rial, config.starting_cash_rial)

    def test_positions_are_flattened_before_the_next_session(self):
        first = build_bars(day=20261206, start_ms=1_000_000_000)
        second = build_bars(day=20261207, start_ms=1_100_000_000)
        config = BacktestConfig(max_orders_per_day=1)
        with patch("mofid.backtest.analyze_long_entry", side_effect=candidate_for):
            result = run_backtest({"TEST": first + second}, config)

        self.assertEqual(result.trade_count, 2)
        for trade in result.trades:
            self.assertEqual(trade.trade_date, 20261206 if trade.signal_at_ms < 1_100_000_000 else 20261207)
            self.assertEqual(trade.exit_reason, "SESSION_END")

    def test_total_drawdown_limit_closes_positions_and_halts_new_entries(self):
        bars = build_bars(count=65)
        config = BacktestConfig(max_total_drawdown_pct=0.0001, max_orders_per_day=6)
        with patch("mofid.backtest.analyze_long_entry", side_effect=candidate_for):
            result = run_backtest({"TEST": bars}, config)

        self.assertGreaterEqual(result.trade_count, 1)
        self.assertTrue(any(
            trade.exit_reason == "MAX_TOTAL_DRAWDOWN_STOP"
            for trade in result.trades
        ))
        self.assertEqual(result.trade_count, 1)


    def test_unknown_strategy_configuration_is_rejected(self):
        bars = build_bars(count=120)
        config = BacktestConfig(signal_strategy="not-a-real-strategy")
        with self.assertRaises(ValueError):
            run_backtest({"TEST": bars}, config)

    def test_invalid_starting_cash_is_rejected(self):
        with self.assertRaises(ValueError):
            run_backtest({"TEST": []}, BacktestConfig(starting_cash_rial=0))


if __name__ == "__main__":
    unittest.main()
