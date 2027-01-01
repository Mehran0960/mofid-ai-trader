import unittest
from datetime import datetime, timezone

from mofid.auto_order_supervisor import candidate_for_profile, run_supervisor


class NeverOpenSession:
    def __init__(self, *args, **kwargs):
        raise AssertionError("Broker login must not happen while execution is disarmed")


class FakeClient:
    def __init__(self, status, profiles=None):
        self._status = status
        self._profiles = profiles or {"profiles": []}
        self.calls = []

    def status(self):
        self.calls.append("status")
        return self._status

    def profiles(self):
        self.calls.append("profiles")
        return self._profiles


class AutoOrderSupervisorSafetyTests(unittest.TestCase):
    def test_disarmed_ledger_never_logs_into_broker(self):
        client = FakeClient({
            "live_submission_enabled": False,
            "global_kill_switch_active": True,
            "active_filter_profile": None,
        })
        result = run_supervisor(
            client=client,
            username="not-used",
            password="not-used",
            session_factory=NeverOpenSession,
        )
        self.assertEqual("LIVE_EXECUTION_DISARMED", result["status"])
        self.assertEqual(["status", "profiles"], client.calls)

    def test_missing_active_profile_never_logs_into_broker(self):
        client = FakeClient({
            "live_submission_enabled": True,
            "global_kill_switch_active": False,
            "active_filter_profile": None,
        })
        result = run_supervisor(
            client=client,
            username="not-used",
            password="not-used",
            session_factory=NeverOpenSession,
        )
        self.assertEqual("NO_ACTIVE_PROFILE", result["status"])

    def test_invalid_active_profile_does_not_start_broker_session(self):
        client = FakeClient(
            {
                "live_submission_enabled": True,
                "global_kill_switch_active": False,
                "active_filter_profile": {"profile_id": "gold-rules-01", "version": 1},
            },
            {"profiles": [{
                "profile_id": "gold-rules-01",
                "version": 1,
                "name": "Gold rules",
                "status": "ACTIVE",
                "config": {"schema_version": 1},
            }]},
        )
        result = run_supervisor(
            client=client,
            username="not-used",
            password="not-used",
            session_factory=NeverOpenSession,
        )
        self.assertEqual("BLOCKED", result["status"])
        self.assertEqual("ACTIVE_PROFILE_INVALID", result["reason_code"])

    def test_candidate_maps_public_scan_metrics_and_quote_age(self):
        observed = "2027-01-01T10:00:00+03:30"
        raw = {
            "symbol": "عیار",
            "isin": "IRO3AYAR0001",
            "market_class": "gold_silver",
            "priority_score": 83.5,
            "change_1h_pct": 1.2,
            "change_2h_pct": 2.4,
            "change_day_pct": 3.1,
            "spread_pct": 0.2,
            "quote_age_seconds": 30,
        }
        candidate = candidate_for_profile(raw, report_observed_at=observed)
        self.assertEqual("عیار", candidate["symbol"])
        self.assertEqual("IRO3AYAR0001", candidate["isin"])
        self.assertEqual("gold_silver", candidate["market_class"])
        self.assertEqual(83.5, candidate["metrics"]["score"])
        self.assertEqual(1.2, candidate["metrics"]["one_hour_change_pct"])
        parsed = datetime.fromisoformat(candidate["observed_at"])
        self.assertEqual(datetime(2027, 1, 1, 6, 29, 30, tzinfo=timezone.utc), parsed)

    def test_candidate_preserves_offline_reference_provenance(self):
        candidate = candidate_for_profile(
            {
                "symbol": "عیار",
                "isin": "IRO3AYAR0001",
                "market_class": "gold_silver",
                "quote_age_seconds": 7200,
                "candidate_market_state": "CLOSED",
                "candidate_channel_hint": "offline",
                "offline_reference_eligible": True,
                "market_trade_date": 20270101,
            },
            report_observed_at="2027-01-01T20:00:00+03:30",
        )
        self.assertTrue(candidate["offline_reference_eligible"])
        self.assertEqual(candidate["candidate_channel_hint"], "offline")
        self.assertEqual(candidate["market_trade_date"], 20270101)

    def test_invalid_candidate_timestamp_fails_closed(self):
        candidate = candidate_for_profile(
            {"symbol": "عیار", "isin": "IRO3AYAR0001", "quote_age_seconds": "bad"},
            report_observed_at="not-a-time",
        )
        self.assertIsNone(candidate["observed_at"])


if __name__ == "__main__":
    unittest.main()
