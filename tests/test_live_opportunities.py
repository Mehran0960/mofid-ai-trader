import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from mofid.live_opportunities import LiveOpportunityEngine
from mofid.native_quote_signals import NativeSignalPolicy, qualify_native_quote_candidates


def quote(price, *, isin="ISIN1", value=5_000_000_000, bid=None, ask=None):
    return {
        "isin": isin,
        "symbol": isin,
        "market_class": "equity",
        "last_price": price,
        "close_price": 100.0,
        "traded_value_rial": value,
        "traded_shares": 100_000,
        "best_buy_price": bid if bid is not None else price * 0.999,
        "best_sell_price": ask if ask is not None else price * 1.001,
    }


class LiveOpportunityTests(unittest.TestCase):
    def test_waits_until_a_real_one_hour_baseline_exists(self):
        engine = LiveOpportunityEngine()
        engine.observe([quote(100)], observed_at=1_000)
        result = engine.rank(now=1_100)
        self.assertEqual(result[0]["watch_state"], "COLLECTING_1H_BASELINE")
        self.assertIsNone(result[0]["priority_score"])

    def test_ranks_positive_short_term_momentum_with_turnover(self):
        engine = LiveOpportunityEngine()
        engine.observe([quote(100, value=1_000_000_000)], observed_at=10_000)
        engine.observe([quote(101, value=1_500_000_000)], observed_at=10_300)
        engine.observe([quote(103, value=4_000_000_000)], observed_at=13_600)
        result = engine.rank(now=13_620)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["watch_state"], "SHORT_TERM_WATCH")
        self.assertGreater(result[0]["change_1h_pct"], 0)
        self.assertGreater(result[0]["priority_score"], 0)
        self.assertEqual(result[0]["evidence"], "BROKER_MARKET_FEED_QUOTES_NOT_BACKTEST_VALIDATED")

    def test_equities_do_not_claim_a_four_hour_intraday_change(self):
        engine = LiveOpportunityEngine()
        for index in range(15):  # 3.5 hours from first to last sample
            engine.observe(
                [quote(100 + index * 0.1)],
                observed_at=10_000 + index * 900,
            )
        result = engine.rank(now=10_000 + 14 * 900 + 10)
        self.assertEqual(len(result), 1)
        self.assertIsNone(result[0]["change_4h_pct"])

    def test_stale_latest_quote_is_excluded(self):
        engine = LiveOpportunityEngine(max_quote_age_seconds=300)
        engine.observe([quote(100)], observed_at=10_000)
        self.assertEqual(engine.rank(now=10_301), [])

    def test_wide_spread_blocks_short_term_watch_state(self):
        engine = LiveOpportunityEngine()
        engine.observe([quote(100, value=1_000_000_000)], observed_at=10_000)
        engine.observe([quote(102, value=3_000_000_000, bid=98, ask=106)], observed_at=13_600)
        result = engine.rank(now=13_610)
        self.assertEqual(result[0]["watch_state"], "OBSERVE_ONLY")
        self.assertGreater(result[0]["spread_pct"], 2.5)

    def test_mofid_native_quotes_produce_independent_candidate_without_tsetmc(self):
        engine = LiveOpportunityEngine()
        symbols = [f"ISIN{i:03d}" for i in range(20)]
        samples = [
            (10_000, 100.0, 1_000_000_000),
            (10_900, 100.8, 2_000_000_000),
            (11_800, 101.4, 3_000_000_000),
            (12_700, 102.0, 4_000_000_000),
            (13_600, 102.8, 5_000_000_000),
            (14_500, 103.2, 6_000_000_000),
            (15_400, 103.8, 8_000_000_000),
            (16_300, 104.5, 10_000_000_000),
            (17_200, 105.5, 15_000_000_000),
        ]
        for timestamp, price, value in samples:
            rows = [
                quote(
                    price,
                    isin=isin,
                    value=value,
                    bid=price * 0.999,
                    ask=price * 1.001,
                )
                for isin in symbols
            ]
            engine.observe(rows, observed_at=timestamp)

        ranked = engine.rank(now=17_220, limit=300)
        self.assertEqual(len(ranked), 20)
        self.assertEqual(ranked[0]["sample_count"], 9)
        self.assertGreater(ranked[0]["change_2h_pct"], 1.0)
        result = qualify_native_quote_candidates(
            ranked,
            market_class="equity",
            policy=NativeSignalPolicy(min_universe=20),
        )
        self.assertEqual(result["status"], "NATIVE_EVIDENCE_READY")
        self.assertGreaterEqual(len(result["candidates"]), 1)
        self.assertEqual(result["source"], "MOFID_NATIVE_QUOTES_NO_TSETMC")
        self.assertFalse(result["execution_authorized"])

    def test_native_mofid_signal_fails_closed_on_thin_or_weak_breadth(self):
        rows = [
            {
                "isin": f"ISIN{i}",
                "symbol": f"SYMBOL{i}",
                "market_class": "equity",
                "watch_state": "SHORT_TERM_WATCH",
                "priority_score": 90,
                "change_1h_pct": 2.0,
                "change_2h_pct": 3.0,
                "change_day_pct": 4.0,
                "turnover_1h_change_rial": 10_000_000_000,
                "spread_pct": 0.2,
                "sample_count": 8,
                "quote_age_seconds": 30,
            }
            for i in range(8)
        ]
        result = qualify_native_quote_candidates(
            rows,
            market_class="equity",
            policy=NativeSignalPolicy(min_universe=20),
        )
        self.assertEqual(result["status"], "BLOCKED_INSUFFICIENT_NATIVE_UNIVERSE")
        self.assertFalse(result["candidates"])

        broad_but_negative = [
            dict(rows[i % len(rows)], isin=f"NEG{i}", change_1h_pct=-0.2)
            for i in range(20)
        ]
        result = qualify_native_quote_candidates(
            broad_but_negative,
            market_class="equity",
            policy=NativeSignalPolicy(min_universe=20),
        )
        self.assertEqual(result["status"], "BLOCKED_WEAK_NATIVE_MARKET_BREADTH")
        self.assertFalse(result["candidates"])

    def test_older_observations_do_not_rewind_history(self):
        engine = LiveOpportunityEngine()
        engine.observe([quote(102)], observed_at=10_300)
        accepted = engine.observe([quote(100)], observed_at=10_000)
        self.assertEqual(accepted, 0)
        self.assertEqual(engine.rank(now=10_320)[0]["change_day_pct"], 2.0)

    def test_same_day_closed_market_can_use_last_session_quote_for_offline_watch(self):
        tehran = ZoneInfo("Asia/Tehran")
        close_samples = [
            (datetime(2026, 12, 30, 9, 0, tzinfo=tehran), 100.0, 1_000_000_000),
            (datetime(2026, 12, 30, 9, 45, tzinfo=tehran), 100.4, 1_500_000_000),
            (datetime(2026, 12, 30, 10, 30, tzinfo=tehran), 100.8, 2_000_000_000),
            (datetime(2026, 12, 30, 11, 15, tzinfo=tehran), 101.2, 2_500_000_000),
            (datetime(2026, 12, 30, 12, 0, tzinfo=tehran), 101.6, 3_000_000_000),
            (datetime(2026, 12, 30, 13, 0, tzinfo=tehran), 102.0, 4_000_000_000),
        ]
        engine = LiveOpportunityEngine(max_history_seconds=12 * 60 * 60)
        for observed, price, turnover in close_samples:
            row = quote(price, value=turnover)
            row["trade_date"] = 20261230
            engine.observe([row], observed_at=observed.timestamp())

        after_close = datetime(2026, 12, 30, 20, 0, tzinfo=tehran).timestamp()
        result = engine.rank(
            now=after_close,
            allow_closed_market_reference=True,
            max_offline_reference_age_seconds=72 * 60 * 60,
        )
        self.assertEqual(len(result), 1)
        self.assertTrue(result[0]["offline_reference_eligible"])
        self.assertEqual(result[0]["market_trade_date"], 20261230)
        self.assertEqual(result[0]["quote_age_seconds"], 7 * 60 * 60)
        self.assertIsNotNone(result[0]["change_1h_pct"])

    def test_closed_market_reference_does_not_expire_after_72_hours(self):
        tehran = ZoneInfo("Asia/Tehran")
        engine = LiveOpportunityEngine(max_history_seconds=8 * 24 * 60 * 60)
        old = datetime(2026, 12, 25, 13, 0, tzinfo=tehran)
        row = quote(102.0)
        row["trade_date"] = 20261225
        engine.observe([row], observed_at=old.timestamp())
        now = datetime(2026, 12, 31, 20, 0, tzinfo=tehran).timestamp()
        result = engine.rank(now=now, allow_closed_market_reference=True)
        self.assertEqual(len(result), 1)
        self.assertTrue(result[0]["offline_reference_eligible"])
        self.assertGreater(result[0]["quote_age_seconds"], 72 * 60 * 60)


if __name__ == "__main__":
    unittest.main()
