import unittest
import os
import tempfile
from pathlib import Path
from unittest.mock import patch
from datetime import datetime, timezone, timedelta

from mofid.always_on_health_probe import (
    HealthProbeError,
    evaluate_health,
    recovery_required_for_error,
    _write_recovery_output,
    scheduled_runner_url,
)


class AlwaysOnHealthProbeTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
        self.ledger = {
            "ok": True, "service": "mofid-order-ledger",
            "mode": "LEDGER_ONLY", "storage_ready": True,
        }
        self.feed = {
            "service": "mofid-broker-market-feed",
            "mode": "public-market-data-only",
            "live_orders_enabled": False,
            "rows": 250, "instruments": 50,
        }
        self.runs = {"workflow_runs": [{
            "id": 123, "event": "schedule", "head_branch": "main",
            "created_at": (self.now - timedelta(minutes=5)).isoformat(),
            "status": "completed", "conclusion": "success",
        }]}

    def test_all_public_services_and_scheduled_runner_healthy(self):
        result = evaluate_health(self.ledger, self.feed, self.runs, now=self.now)
        self.assertEqual("HEALTHY", result["status"])
        self.assertEqual(300, result["scheduled_run_age_seconds"])
        self.assertFalse(result["live_orders_enabled"])
        self.assertFalse(result["private_account_data_read"])
        self.assertFalse(result["broker_session_started"])
        self.assertFalse(result["orders_submitted"])

    def test_stale_scheduled_runner_is_detected(self):
        runs = {"workflow_runs": [{
            **self.runs["workflow_runs"][0],
            "created_at": (self.now - timedelta(minutes=21)).isoformat(),
        }]}
        with self.assertRaisesRegex(HealthProbeError, "SCHEDULED_ORDER_RUN_STALE"):
            evaluate_health(self.ledger, self.feed, runs, now=self.now)

    def test_failed_scheduled_runner_is_detected(self):
        runs = {"workflow_runs": [{
            **self.runs["workflow_runs"][0],
            "conclusion": "failure",
        }]}
        with self.assertRaisesRegex(HealthProbeError, "LATEST_SCHEDULED_ORDER_RUN_FAILED"):
            evaluate_health(self.ledger, self.feed, runs, now=self.now)

    def test_ledger_or_public_feed_contract_mismatch_is_detected(self):
        with self.assertRaisesRegex(HealthProbeError, "ORDER_LEDGER_HEALTH_INVALID"):
            evaluate_health({**self.ledger, "storage_ready": False}, self.feed, self.runs, now=self.now)
        with self.assertRaisesRegex(HealthProbeError, "PUBLIC_MARKET_FEED_HEALTH_INVALID"):
            evaluate_health(self.ledger, {**self.feed, "live_orders_enabled": True}, self.runs, now=self.now)

    def test_recovery_is_requested_only_for_stale_or_failed_runner_schedules(self):
        self.assertTrue(recovery_required_for_error("SCHEDULED_ORDER_RUN_STALE"))
        self.assertTrue(recovery_required_for_error("LATEST_SCHEDULED_ORDER_RUN_FAILED"))
        self.assertTrue(recovery_required_for_error("NO_SCHEDULED_ORDER_RUN_FOUND"))
        self.assertFalse(recovery_required_for_error("ORDER_LEDGER_HEALTH_INVALID"))
        self.assertFalse(recovery_required_for_error("PUBLIC_MARKET_FEED_HEALTH_INVALID"))


    def test_recovery_output_uses_github_output_newline_format(self):
        with tempfile.TemporaryDirectory() as directory:
            output_path = Path(directory) / "github_output"
            with patch.dict(os.environ, {"GITHUB_OUTPUT": str(output_path)}):
                _write_recovery_output(True)
                _write_recovery_output(False)
            self.assertEqual(
                "recovery_required=true\\nrecovery_required=false\\n",
                output_path.read_text(encoding="utf-8"),
            )

    def test_runner_url_is_repository_scoped_and_schedule_only(self):
        url = scheduled_runner_url("https://api.github.com/", "Mehran0960/mofid-ai-trader")
        self.assertIn("/actions/workflows/mofid-automatic-order-runner.yml/runs?", url)
        self.assertIn("branch=main", url)
        self.assertIn("per_page=1", url)
        self.assertNotIn("event=", url)
        with self.assertRaisesRegex(HealthProbeError, "GITHUB_REPOSITORY_INVALID"):
            scheduled_runner_url("https://api.github.com", "not-a-repository")


if __name__ == "__main__":
    unittest.main()
