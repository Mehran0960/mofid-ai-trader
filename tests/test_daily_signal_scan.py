import math
import unittest

from mofid.daily_signal_scan import resolve_market_session_date, scan_candidates
from mofid.observations import SampledBar
from mofid.strategy import Candle, STRATEGY_NAMES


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


class DailySignalScanTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
