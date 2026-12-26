from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class SessionSupervisorWorkflowTests(unittest.TestCase):
    def test_long_running_supervisor_is_scheduled_only_in_market_windows(self):
        workflow = (ROOT / ".github/workflows/mofid-session-supervisor.yml").read_text(encoding="utf-8")
        # Read-only supervisors warm up before the session, restart for
        # extended hours, and have a dedicated Thursday commodity window.
        self.assertIn("# Explicit UTC cron times (Tehran is UTC+03:30)", workflow)
        self.assertIn('cron: "50 4 * * 6,0,1,2,3"', workflow)
        self.assertIn('cron: "45 9 * * 6,0,1,2,3"', workflow)
        self.assertIn('cron: "10 8 * * 4"', workflow)
        self.assertNotIn('timezone: "Asia/Tehran"', workflow)
        self.assertIn("workflow_dispatch", workflow)
        self.assertIn("python -m mofid.session_supervisor", workflow)
        self.assertIn("timeout-minutes: 360", workflow)
        self.assertIn("runner_window(now)", workflow)
        self.assertIn("verify_ingest_oidc_without_write", workflow)
        self.assertIn("verify_ingest_schema_without_write", workflow)
        self.assertIn("MARKET_FEED_DATABASE_WRITE=false", workflow)

    def test_supervisor_requires_credentials_and_oidc_but_never_enables_orders(self):
        workflow = (ROOT / ".github/workflows/mofid-session-supervisor.yml").read_text(encoding="utf-8")
        worker = (ROOT / "cloudflare/mofid-broker-market-feed/index.js").read_text(encoding="utf-8")
        self.assertIn("MOFID_USERNAME", workflow)
        self.assertIn("MOFID_PASSWORD", workflow)
        self.assertIn("id-token: write", workflow)
        self.assertIn("python -m mofid.session_supervisor", workflow)
        self.assertIn("mofid-session-supervisor.yml@refs/heads/main", worker)
        self.assertNotIn("LIVE_ORDERS_ENABLED=true", workflow)
        self.assertNotIn("FINAL_SUBMIT_CLICKED=true", workflow)

    def test_artifact_contains_only_the_market_aggregate_report(self):
        workflow = (ROOT / ".github/workflows/mofid-session-supervisor.yml").read_text(encoding="utf-8")
        self.assertIn("reports/capital-flow-session.jsonl", workflow)
        self.assertIn("retention-days: 7", workflow)


if __name__ == "__main__":
    unittest.main()
