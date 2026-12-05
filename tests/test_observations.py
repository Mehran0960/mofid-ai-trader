import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from mofid.observations import build_sampled_bars

TEHRAN = ZoneInfo("Asia/Tehran")


def stamp(hour: int, minute: int, second: int = 0) -> int:
    return int(datetime(2026, 12, 6, hour, minute, second, tzinfo=TEHRAN).timestamp() * 1000)


def row(slot: int, event_time: int, price: int, volume: int, value: int) -> dict:
    return {
        "symbol": "TEST",
        "snapshot_slot_ms": slot,
        "captured_at_ms": slot + 20_000,
        "trade_date": 20261206,
        "event_time": event_time,
        "last_price": price,
        "traded_volume": volume,
        "traded_value": value,
        "trade_count": max(1, volume // 10),
    }


class ObservationTests(unittest.TestCase):
    def test_cumulative_volume_is_converted_to_interval_delta(self):
        rows = [
            row(stamp(9, 10), 91000, 1000, 1000, 10_000_000),
            row(stamp(9, 11), 91100, 1010, 1200, 12_000_000),
            row(stamp(9, 12), 91200, 1005, 1500, 15_000_000),
        ]
        bars = build_sampled_bars(rows)
        self.assertEqual([bar.volume_delta for bar in bars], [1000, 200, 300])
        self.assertEqual([bar.value_delta for bar in bars], [10_000_000, 2_000_000, 3_000_000])
        self.assertEqual(bars[-1].candle.high, 1010)
        self.assertEqual(bars[-1].candle.low, 1005)

    def test_stale_and_future_event_times_are_rejected(self):
        slot = stamp(9, 10)
        rows = [
            row(slot, 90000, 1000, 1000, 10_000_000),
            row(slot + 60_000, 91100, 1010, 1200, 12_000_000),
        ]
        bars = build_sampled_bars(rows)
        self.assertEqual(len(bars), 1)
        self.assertEqual(bars[0].timestamp_ms, slot + 60_000)

    def test_large_snapshot_gap_breaks_the_sampled_series(self):
        rows = [
            row(stamp(9, 10), 91000, 1000, 1000, 10_000_000),
            row(stamp(9, 13), 91300, 1020, 1500, 15_000_000),
        ]
        bars = build_sampled_bars(rows)
        self.assertEqual(len(bars), 1)

    def test_cross_session_observations_do_not_join(self):
        rows = [
            row(stamp(12, 30), 123000, 1000, 1000, 10_000_000),
            {
                **row(stamp(12, 31) + 86_400_000, 93100, 1050, 500, 5_000_000),
                "trade_date": 20261207,
                "captured_at_ms": stamp(9, 31) + 86_400_000 + 20_000,
            },
        ]
        bars = build_sampled_bars(rows)
        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[-1].candle.volume, 500)

    def test_output_is_marked_as_sampled_not_native_ohlc(self):
        rows = [row(stamp(9, 10), 91000, 1000, 1000, 10_000_000)]
        bars = build_sampled_bars(rows)
        self.assertIn("NOT_NATIVE_OHLC", bars[0].quality)


if __name__ == "__main__":
    unittest.main()
