import unittest

from mofid.observations import SampledBar
from mofid.paper_portfolio import (
    PaperPortfolioConfig,
    initial_paper_state,
    process_paper_session,
)
from mofid.strategy import Candle


def bar(
    *,
    date=20261206,
    opening=1000,
    high=1050,
    low=980,
    close=1040,
):
    return SampledBar(
        symbol="TEST",
        timestamp_ms=1_800_000_000_000,
        trade_date=date,
        candle=Candle(
            open=opening,
            high=high,
            low=low,
            close=close,
            volume=100_000,
        ),
        volume_delta=100_000,
        value_delta=100_000_000,
        freshness_seconds=0,
        quality="NATIVE_TSETMC_ADJUSTED_DAILY_OHLC",
    )


def candidate():
    return {
        "symbol": "TEST",
        "strategy": "breakout_20",
        "trade_date": 20261205,
        "signal_date": 20261205,
        "last_close": 1000.0,
        "entry_min": 990.0,
        "entry_max": 1010.0,
        "stop_reference": 950.0,
        "target_reference": 1100.0,
        "target_net_pct": 5.0,
        "signal_score": 80,
        "max_holding_bars": 20,
    }


class PaperPortfolioTests(unittest.TestCase):
    def test_pending_candidate_opens_only_next_session_inside_entry_band(self):
        state = initial_paper_state()
        state["last_processed_market_date"] = 20261205
        state["pending_entries"] = [candidate()]

        state, events = process_paper_session(
            state,
            {"TEST": bar()},
            [],
            market_date=20261206,
            market_regime="BULL",
        )

        self.assertEqual(len(state["positions"]), 1)
        self.assertLess(state["cash_rial"], state["starting_cash_rial"])
        self.assertTrue(any(event["event"] == "PAPER_ENTRY_OPENED" for event in events))

    def test_duplicate_market_date_is_idempotent(self):
        state = initial_paper_state()
        state["last_processed_market_date"] = 20261206
        state["pending_entries"] = [candidate()]

        updated, events = process_paper_session(
            state,
            {"TEST": bar()},
            [],
            market_date=20261206,
            market_regime="BULL",
        )

        self.assertIs(updated, state)
        self.assertEqual(len(updated["positions"]), 0)
        self.assertEqual(len(updated["pending_entries"]), 1)
        self.assertEqual(events[0]["event"], "DUPLICATE_SESSION_IGNORED")

    def test_outside_entry_band_expires_pending_candidate(self):
        state = initial_paper_state()
        state["last_processed_market_date"] = 20261205
        state["pending_entries"] = [candidate()]

        state, events = process_paper_session(
            state,
            {"TEST": bar(opening=1020, high=1030, low=1010, close=1025)},
            [],
            market_date=20261206,
            market_regime="BULL",
        )

        self.assertEqual(len(state["positions"]), 0)
        self.assertEqual(len(state["pending_entries"]), 0)
        self.assertTrue(any(event["event"] == "ENTRY_EXPIRED_OUTSIDE_BAND" for event in events))

    def test_bear_regime_blocks_next_session_entry(self):
        state = initial_paper_state()
        state["last_processed_market_date"] = 20261205
        state["pending_entries"] = [candidate()]

        state, events = process_paper_session(
            state,
            {"TEST": bar()},
            [],
            market_date=20261206,
            market_regime="BEAR",
        )

        self.assertEqual(len(state["positions"]), 0)
        self.assertTrue(any(event["event"] == "ENTRY_BLOCKED_MARKET_REGIME" for event in events))

    def test_gap_stop_fills_at_actual_open(self):
        state = initial_paper_state()
        state["last_processed_market_date"] = 20261205
        state["cash_rial"] = 75_000_000
        state["positions"] = [{
            "symbol": "TEST",
            "strategy": "breakout_20",
            "signal_date": 20261204,
            "entry_date": 20261205,
            "entry_reference_price": 1000.0,
            "entry_cost_rial": 25_000_000.0,
            "quantity": 25_000,
            "stop_price": 950.0,
            "target_price": 1100.0,
            "last_price": 1000.0,
            "last_date": 20261205,
            "bars_held": 1,
            "max_holding_bars": 20,
        }]

        state, events = process_paper_session(
            state,
            {"TEST": bar(opening=930, high=950, low=920, close=940)},
            [],
            market_date=20261206,
            market_regime="BULL",
        )

        closed = [event for event in events if event["event"] == "POSITION_CLOSED"]
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0]["exit_reason"], "GAP_STOP")
        self.assertEqual(closed[0]["exit_reference_price"], 930)
        self.assertEqual(len(state["positions"]), 0)

    def test_daily_loss_stop_closes_positions_and_blocks_new_entries(self):
        state = initial_paper_state()
        state["last_processed_market_date"] = 20261205
        state["cash_rial"] = 65_000_000
        state["pending_entries"] = [candidate()]
        state["positions"] = [{
            "symbol": "TEST",
            "strategy": "breakout_20",
            "signal_date": 20261204,
            "entry_date": 20261205,
            "entry_reference_price": 1000.0,
            "entry_cost_rial": 35_000_000.0,
            "quantity": 35_000,
            "stop_price": 900.0,
            "target_price": 1200.0,
            "last_price": 1000.0,
            "last_date": 20261205,
            "bars_held": 1,
            "max_holding_bars": 20,
        }]

        state, events = process_paper_session(
            state,
            {"TEST": bar(opening=800, high=820, low=790, close=800)},
            [candidate()],
            market_date=20261206,
            market_regime="BULL",
        )

        self.assertTrue(state["daily_halted"])
        self.assertEqual(len(state["positions"]), 0)
        self.assertEqual(len(state["pending_entries"]), 0)
        self.assertFalse(any(
            event.get("event") == "PAPER_ENTRY_OPENED"
            for event in events
        ))
        self.assertTrue(any(
            event.get("exit_reason") == "GAP_STOP"
            for event in events
        ))
        self.assertTrue(any(
            event.get("event") == "DAILY_CIRCUIT_BREAKER_TRIGGERED"
            for event in events
        ))

    def test_empty_same_session_can_refresh_and_stage_a_new_signal(self):
        state = initial_paper_state()
        state["last_processed_market_date"] = 20261206
        state["daily_start_date"] = 20261206
        state["daily_start_equity_rial"] = 100_000_000
        refreshed_candidate = candidate()
        refreshed_candidate["trade_date"] = 20261206

        state, events = process_paper_session(
            state,
            {"TEST": bar(date=20261206)},
            [refreshed_candidate],
            market_date=20261206,
            market_regime="NEUTRAL",
        )

        self.assertEqual(len(state["pending_entries"]), 1)
        self.assertEqual(events[0]["event"], "SAME_SESSION_SIGNAL_REFRESH")
        self.assertTrue(any(event["event"] == "PAPER_ENTRY_STAGED" for event in events))

    def test_risk_multiplier_halves_paper_position_size(self):
        config = PaperPortfolioConfig(starting_cash_rial=200_000_000)
        quantities = []
        for multiplier in (1.0, 0.5):
            state = initial_paper_state(200_000_000)
            state["last_processed_market_date"] = 20261205
            pending = candidate()
            pending["risk_multiplier"] = multiplier
            state["pending_entries"] = [pending]
            state, events = process_paper_session(
                state,
                {"TEST": bar(date=20261206)},
                [],
                market_date=20261206,
                market_regime="NEUTRAL",
                config=config,
            )
            opened = next(event for event in events if event["event"] == "PAPER_ENTRY_OPENED")
            quantities.append(opened["quantity"])
        self.assertLess(quantities[1], quantities[0])

    def test_pending_entry_expires_if_a_trading_session_was_skipped(self):
        state = initial_paper_state()
        state["last_processed_market_date"] = 20261205
        state["pending_entries"] = [candidate()]

        state, events = process_paper_session(
            state,
            {"TEST": bar(date=20261207)},
            [],
            market_date=20261207,
            market_regime="BULL",
            valid_market_dates=[20261205, 20261206, 20261207],
        )

        self.assertEqual(len(state["positions"]), 0)
        self.assertEqual(len(state["pending_entries"]), 0)
        self.assertTrue(any(
            event.get("event") == "ENTRY_EXPIRED_SKIPPED_SESSION"
            for event in events
        ))

    def test_open_position_exits_at_next_observable_open_after_data_gap(self):
        state = initial_paper_state()
        state["last_processed_market_date"] = 20261205
        state["cash_rial"] = 75_000_000
        state["positions"] = [{
            "symbol": "TEST",
            "strategy": "breakout_20",
            "signal_date": 20261204,
            "entry_date": 20261205,
            "entry_reference_price": 1000.0,
            "entry_cost_rial": 25_000_000.0,
            "quantity": 25_000,
            "stop_price": 900.0,
            "target_price": 1200.0,
            "last_price": 1000.0,
            "last_date": 20261205,
            "bars_held": 1,
            "max_holding_bars": 20,
        }]

        state, events = process_paper_session(
            state,
            {"TEST": bar(date=20261207, opening=970, high=990, low=960, close=980)},
            [],
            market_date=20261207,
            market_regime="NEUTRAL",
            valid_market_dates=[20261205, 20261206, 20261207],
        )

        closed = [event for event in events if event.get("event") == "POSITION_CLOSED"]
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0]["exit_reason"], "DATA_GAP_EXIT")
        self.assertEqual(closed[0]["exit_reference_price"], 970)
        self.assertEqual(len(state["positions"]), 0)

    def test_global_drawdown_circuit_breaker_blocks_pending_entry(self):
        state = initial_paper_state()
        state["last_processed_market_date"] = 20261205
        state["cash_rial"] = 70_000_000
        state["pending_entries"] = [candidate()]
        state["positions"] = [{
            "symbol": "TEST",
            "strategy": "breakout_20",
            "signal_date": 20261204,
            "entry_date": 20261205,
            "entry_reference_price": 1000.0,
            "entry_cost_rial": 30_000_000.0,
            "quantity": 30_000,
            "stop_price": 250.0,
            "target_price": 1300.0,
            "last_price": 300.0,
            "last_date": 20261205,
            "bars_held": 2,
            "max_holding_bars": 20,
        }]

        state, events = process_paper_session(
            state,
            {"TEST": bar(date=20261206, opening=300, high=310, low=290, close=300)},
            [],
            market_date=20261206,
            market_regime="BULL",
        )

        self.assertTrue(state["halted"])
        self.assertEqual(len(state["positions"]), 0)
        self.assertEqual(len(state["pending_entries"]), 0)
        self.assertFalse(any(
            event.get("event") == "PAPER_ENTRY_OPENED"
            for event in events
        ))
        self.assertTrue(any(
            event.get("event") == "GLOBAL_DRAWDOWN_CIRCUIT_BREAKER_TRIGGERED"
            for event in events
        ))

    def test_backwards_market_time_is_rejected(self):
        state = initial_paper_state()
        state["last_processed_market_date"] = 20261206
        with self.assertRaises(ValueError):
            process_paper_session(
                state,
                {},
                [],
                market_date=20261205,
                market_regime="BULL",
            )


if __name__ == "__main__":
    unittest.main()
