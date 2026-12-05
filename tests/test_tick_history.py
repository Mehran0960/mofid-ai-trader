import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from mofid.tick_history import QUALITY, build_tick_minute_bars

TEHRAN = ZoneInfo("Asia/Tehran")


class TickHistoryTests(unittest.TestCase):
    def test_builds_native_minute_ohlcv_and_fills_empty_minutes(self):
        ticks = [
            {"nTran": 4, "hEven": 90300, "pTran": 1009, "qTitTran": 7, "canceled": 0},
            {"nTran": 2, "hEven": 90032, "pTran": 1010, "qTitTran": 20, "canceled": 0},
            {"nTran": 1, "hEven": 90001, "pTran": 1000, "qTitTran": 10, "canceled": 0},
            {"nTran": 3, "hEven": 90050, "pTran": 9999, "qTitTran": 100, "canceled": 1},
            {"nTran": 5, "hEven": 90105, "pTran": 1011, "qTitTran": 5, "canceled": 0},
        ]
        bars = build_tick_minute_bars(
            ticks, symbol="TEST", trade_date=20261206
        )
        self.assertEqual(len(bars), 4)
        self.assertEqual(bars[0].candle.high, 1010)
        self.assertEqual(bars[0].candle.low, 1000)
        self.assertEqual(bars[0].candle.close, 1010)
        self.assertEqual(bars[0].volume_delta, 30)
        self.assertEqual(bars[0].value_delta, 30_200)
        self.assertEqual(bars[1].candle.close, 1011)
        self.assertEqual(bars[1].volume_delta, 5)
        self.assertEqual(bars[2].candle.volume, 0)
        self.assertEqual(bars[2].candle.close, 1011)
        self.assertEqual(bars[3].candle.close, 1009)
        self.assertEqual(bars[3].volume_delta, 7)
        self.assertEqual(bars[0].quality, QUALITY)

    def test_close_uses_trade_time_even_if_sequence_numbers_are_out_of_order(self):
        ticks = [
            {"nTran": 2, "hEven": 90050, "pTran": 1010, "qTitTran": 1},
            {"nTran": 99, "hEven": 90010, "pTran": 1000, "qTitTran": 1},
        ]
        bars = build_tick_minute_bars(ticks, symbol="TEST", trade_date=20261206)
        self.assertEqual(len(bars), 1)
        self.assertEqual(bars[0].candle.close, 1010)

    def test_deduplicates_trade_sequence_ids(self):
        ticks = [
            {"nTran": 10, "hEven": 90001, "pTran": 1000, "qTitTran": 10},
            {"nTran": 10, "hEven": 90001, "pTran": 1000, "qTitTran": 10},
            {"nTran": 11, "hEven": 90002, "pTran": 1001, "qTitTran": 5},
        ]
        bars = build_tick_minute_bars(ticks, symbol="TEST", trade_date=20261206)
        self.assertEqual(len(bars), 1)
        self.assertEqual(bars[0].volume_delta, 15)
        self.assertEqual(bars[0].trade_date, 20261206)

    def test_invalid_cancelled_and_out_of_session_ticks_are_rejected(self):
        ticks = [
            {"nTran": 1, "hEven": 85959, "pTran": 1000, "qTitTran": 10},
            {"nTran": 2, "hEven": 90001, "pTran": 1000, "qTitTran": 10, "canceled": 1},
            {"nTran": 3, "hEven": 123001, "pTran": 1000, "qTitTran": 10},
            {"nTran": 4, "hEven": 90002, "pTran": -1, "qTitTran": 10},
        ]
        self.assertEqual(
            build_tick_minute_bars(ticks, symbol="TEST", trade_date=20261206),
            [],
        )

    def test_minute_timestamps_are_tehran_local_epoch_values(self):
        ticks = [
            {"nTran": 1, "hEven": 91530, "pTran": 1000, "qTitTran": 1},
        ]
        bars = build_tick_minute_bars(ticks, symbol="TEST", trade_date=20261206)
        expected = int(datetime(2026, 12, 6, 9, 15, tzinfo=TEHRAN).timestamp() * 1000)
        self.assertEqual(bars[0].timestamp_ms, expected)

    def test_empty_input_is_safe(self):
        self.assertEqual(
            build_tick_minute_bars([], symbol="TEST", trade_date=20261206),
            [],
        )


if __name__ == "__main__":
    unittest.main()
