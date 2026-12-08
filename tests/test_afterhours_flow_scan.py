import unittest
from datetime import datetime, timezone, timedelta

from mofid.afterhours_flow_scan import (
    afterhours_scan_is_allowed,
    build_afterhours_flow_report,
    select_historical_flow_universe,
)


def market(code, *, name="نمونه", yval=300, turnover=5_000_000_000, at=120000):
    return {
        "insCode": code, "lva": name, "lvc": "شرکت",
        "yVal": yval, "flow": 1, "qtc": turnover, "qtj": 100000,
        "pdv": 1000, "hEven": at,
    }


def flow_history(code="123456789", *, inflow=True):
    rows = []
    for date in (20261201, 20261202, 20261203, 20261204, 20261205):
        legal_net = 4_000_000 if inflow else -4_000_000
        real_net = -legal_net
        rows.append({
            "insCode": code, "recDate": date,
            "buy_N_Value": (50_000_000 + legal_net) / 2,
            "sell_N_Value": (50_000_000 - legal_net) / 2,
            "buy_I_Value": (50_000_000 + real_net) / 2,
            "sell_I_Value": (50_000_000 - real_net) / 2,
        })
    return rows


class AfterHoursFlowScanTests(unittest.TestCase):
    def test_push_scan_is_blocked_before_regular_markets_close(self):
        before_close = datetime(2026, 12, 7, 18, 29, 59, tzinfo=timezone(timedelta(hours=3, minutes=30)))
        self.assertFalse(afterhours_scan_is_allowed(before_close))

    def test_push_scan_is_allowed_after_regular_markets_close(self):
        after_close = datetime(2026, 12, 7, 18, 30, 0, tzinfo=timezone(timedelta(hours=3, minutes=30)))
        self.assertTrue(afterhours_scan_is_allowed(after_close))

    def test_afterhours_scan_remains_allowed_shortly_after_midnight(self):
        overnight = datetime(2026, 12, 9, 0, 15, 0, tzinfo=timezone(timedelta(hours=3, minutes=30)))
        cutoff = datetime(2026, 12, 9, 2, 0, 0, tzinfo=timezone(timedelta(hours=3, minutes=30)))
        self.assertTrue(afterhours_scan_is_allowed(overnight))
        self.assertFalse(afterhours_scan_is_allowed(cutoff))

    def test_push_scan_converts_utc_to_tehran_time(self):
        after_close_utc = datetime(2026, 12, 7, 15, 0, 0, tzinfo=timezone.utc)
        self.assertTrue(afterhours_scan_is_allowed(after_close_utc))

    def test_universe_is_turnover_ranked_and_asset_class_stratified(self):
        rows = [
            market("1", name="سهم اول", yval=300, turnover=10_000_000_000),
            market("2", name="سهم دوم", yval=300, turnover=20_000_000_000),
            market("3", name="صندوق طلا", yval=305, turnover=5_000_000_000),
            market("4", name="صندوق درآمد ثابت", yval=305, turnover=6_000_000_000),
        ]
        result = select_historical_flow_universe(
            rows, limits={"equity": 1, "gold_fund": 1, "fixed_income_fund": 1}
        )
        self.assertEqual(result["selected_count"], 3)
        selected = {item["ins_code"] for item in result["rows"]}
        self.assertEqual(selected, {"2", "3", "4"})

    def test_active_market_watch_is_rejected_to_avoid_partial_daily_data(self):
        rows = [market("123456789", at=110000)]
        with self.assertRaisesRegex(RuntimeError, "MARKET_STILL_ACTIVE"):
            build_afterhours_flow_report(
                rows,
                lambda code: {"rows": flow_history(code)},
                now=datetime(2026, 12, 6, 11, 0, 30, tzinfo=timezone(timedelta(hours=3, minutes=30))),
                request_delay_seconds=0,
            )

    def test_afterhours_report_builds_multi_session_class_and_symbol_watchlists(self):
        now = datetime(2026, 12, 6, 17, 0, 0, tzinfo=timezone(timedelta(hours=3, minutes=30)))
        rows = [
            market("123456789", name="نماد الف", at=120000),
            market("223456789", name="نماد ب", at=120000),
            market("323456789", name="نماد ج", at=120000),
            market("423456789", name="صندوق طلا", yval=305, turnover=6_000_000_000, at=120000),
        ]
        # Each instrument has the exact same completed five-session history.
        report = build_afterhours_flow_report(
            rows,
            lambda code: {"rows": flow_history(code)},
            limits={"equity": 3, "gold_fund": 1},
            now=now,
            request_delay_seconds=0,
        )
        self.assertEqual(report["data_status"], "DATA_COVERAGE_OK")
        self.assertEqual(len(report["sustained_accumulation_watchlist"]), 4)
        self.assertFalse(report["broker_orders_submitted"])
        self.assertEqual(report["asset_flows"]["equity"]["market_flow_state"], "LEGAL_INFLOW")

    def test_historical_requests_use_a_bounded_concurrency_pool(self):
        import threading
        import time

        now = datetime(2026, 12, 6, 17, 0, 0, tzinfo=timezone(timedelta(hours=3, minutes=30)))
        rows = [market(f"{100000000+i}", at=120000) for i in range(6)]
        lock = threading.Lock()
        active = 0
        maximum_active = 0

        def fetcher(code):
            nonlocal active, maximum_active
            with lock:
                active += 1
                maximum_active = max(maximum_active, active)
            try:
                time.sleep(0.03)
                return {"rows": flow_history(code)}
            finally:
                with lock:
                    active -= 1

        report = build_afterhours_flow_report(
            rows,
            fetcher,
            limits={"equity": 6},
            now=now,
            request_delay_seconds=0,
            max_workers=2,
        )
        self.assertEqual(report["market_universe"]["successful_history_requests"], 6)
        self.assertLessEqual(maximum_active, 2)
        self.assertGreaterEqual(maximum_active, 2)

    def test_historical_request_worker_limit_is_validated(self):
        with self.assertRaises(ValueError):
            build_afterhours_flow_report(
                [market("123456789", at=120000)],
                lambda code: {"rows": flow_history(code)},
                now=datetime(2026, 12, 6, 17, 0, 0, tzinfo=timezone(timedelta(hours=3, minutes=30))),
                request_delay_seconds=0,
                max_workers=0,
            )

    def test_mixed_or_missing_flow_history_never_becomes_an_order(self):
        now = datetime(2026, 12, 6, 17, 0, 0, tzinfo=timezone(timedelta(hours=3, minutes=30)))
        rows = [market("123456789", at=120000)]
        report = build_afterhours_flow_report(
            rows, lambda code: {"rows": []},
            limits={"equity": 1}, now=now, request_delay_seconds=0
        )
        self.assertEqual(report["data_status"], "DATA_COVERAGE_OK")
        self.assertEqual(report["sustained_accumulation_watchlist"], [])
        self.assertEqual(report["sustained_distribution_watchlist"], [])
        self.assertFalse(report["broker_orders_submitted"])


if __name__ == "__main__":
    unittest.main()
