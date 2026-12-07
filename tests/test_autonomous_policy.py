"""Tests for unattended execution release guardrails."""
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from mofid.autonomous_policy import (
    AutonomousReleaseContext,
    evaluate_autonomous_release,
)


class AutonomousPolicyTests(unittest.TestCase):
    def setUp(self):
        now = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)
        self.context = AutonomousReleaseContext(
            mode="paper",
            channel="online",
            now=now,
            intent_expires_at=now + timedelta(minutes=2),
            quote_age_seconds=5,
            max_quote_age_seconds=30,
            account_state_verified=False,
            route_authorized=False,
            algorithm_permission_confirmed=False,
            ui_adapter_verified=False,
            reconciliation_verified=False,
            kill_switch_active=False,
            idempotency_key="intent-001",
        )

    def test_paper_mode_can_pass_without_broker_write_permissions(self):
        result = evaluate_autonomous_release(self.context)
        self.assertTrue(result.allowed)
        self.assertEqual(result.reasons, ())

    def test_live_mode_fails_closed_until_every_live_gate_is_verified(self):
        result = evaluate_autonomous_release(replace(self.context, mode="live"))
        self.assertFalse(result.allowed)
        self.assertIn("BROKER_ROUTE_NOT_AUTHORIZED", result.reasons)
        self.assertIn("VISIBLE_UI_ADAPTER_NOT_VERIFIED", result.reasons)

    def test_live_mode_passes_only_when_all_gates_are_verified(self):
        live = replace(
            self.context,
            mode="live",
            account_state_verified=True,
            route_authorized=True,
            algorithm_permission_confirmed=True,
            ui_adapter_verified=True,
            reconciliation_verified=True,
        )
        self.assertTrue(evaluate_autonomous_release(live).allowed)

    def test_stale_quote_blocks_both_modes(self):
        result = evaluate_autonomous_release(
            replace(self.context, quote_age_seconds=31)
        )
        self.assertIn("STALE_MARKET_DATA", result.reasons)

    def test_kill_switch_blocks(self):
        result = evaluate_autonomous_release(
            replace(self.context, kill_switch_active=True)
        )
        self.assertIn("KILL_SWITCH_ACTIVE", result.reasons)

    def test_duplicate_intent_blocks(self):
        result = evaluate_autonomous_release(
            replace(self.context, already_submitted=True)
        )
        self.assertIn("DUPLICATE_INTENT_ALREADY_SUBMITTED", result.reasons)

    def test_expired_intent_blocks(self):
        result = evaluate_autonomous_release(
            replace(self.context, intent_expires_at=self.context.now)
        )
        self.assertIn("ORDER_INTENT_EXPIRED", result.reasons)


if __name__ == "__main__":
    unittest.main()
