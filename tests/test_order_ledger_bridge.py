import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from mofid.order_ledger_bridge import build_prepared_intent_payload, reserve_prepared_intent
from mofid.unified_order_engine import ExecutionEvidence, ExecutionPlan, OrderIntent


class CapturingClient:
    def __init__(self):
        self.payload = None

    def reserve_intent(self, payload):
        self.payload = payload
        return {"ok": True, "status": "PREPARED_NOT_SUBMITTED"}


def sample():
    now = datetime.now(timezone.utc)
    intent = OrderIntent(
        intent_id="intent_0001",
        idempotency_key="mofid:unique-intent-0001",
        channel="online",
        side="BUY",
        symbol="AYAR",
        isin="IRO1AYAR0001",
        limit_price=100_000,
        quantity=10,
        created_at=now,
        expires_at=now + timedelta(minutes=2),
    )
    evidence = ExecutionEvidence(
        broker_authenticated=True,
        instrument_verified=True,
        instrument_active=True,
        channel_supported=True,
        online_order_book_verified=True,
        offline_order_book_verified=True,
        market_state="OPEN",
        quote_observed_at=now,
        max_quote_age_seconds=10,
        low_allowed_price=90_000,
        high_allowed_price=110_000,
        price_tick_size=100,
        min_quantity=1,
        max_quantity=1000,
        minimum_notional_rial=1_000_000,
        required_cash_rial=1_000_000,
        available_cash_rial=5_000_000,
        available_sell_quantity=0,
        risk_approved=True,
        kill_switch_active=False,
    )
    plan = ExecutionPlan(
        status="PREPARED_NOT_SUBMITTED",
        channel="online",
        intent_id=intent.intent_id,
        reason_codes=("LIVE_SUBMISSION_LOCKED_PENDING_POLICY_AND_ADAPTER_REVIEW",),
        can_submit=False,
        live_submission_enabled=False,
    )
    return intent, evidence, plan


class OrderLedgerBridgeTests(unittest.TestCase):
    def test_builds_minimal_payload_with_evidence_hash(self):
        intent, evidence, plan = sample()
        payload = build_prepared_intent_payload(
            intent, evidence, plan,
            profile_id="main_filters", profile_version=1, strategy="intraday",
        )
        self.assertEqual(payload["pretrade_status"], "PREPARED_NOT_SUBMITTED")
        self.assertEqual(payload["intent_id"], intent.intent_id)
        self.assertEqual(len(payload["evidence_sha256"]), 64)
        self.assertNotIn("available_cash_rial", payload)
        self.assertNotIn("broker_authenticated", payload)

    def test_blocked_plan_never_reaches_ledger(self):
        intent, evidence, plan = sample()
        client = CapturingClient()
        blocked = replace(plan, status="BLOCKED")
        with self.assertRaisesRegex(ValueError, "PRETRADE_GATE_DID_NOT_PREPARE_INTENT"):
            reserve_prepared_intent(
                client, intent, evidence, blocked,
                profile_id="main_filters", profile_version=1, strategy="intraday",
            )
        self.assertIsNone(client.payload)

    def test_bridge_never_accepts_live_submission_flags(self):
        intent, evidence, plan = sample()
        unsafe = replace(plan, can_submit=True)
        with self.assertRaisesRegex(ValueError, "LIVE_SUBMISSION_MUST_REMAIN_DISABLED"):
            build_prepared_intent_payload(
                intent, evidence, unsafe,
                profile_id="main_filters", profile_version=1, strategy="intraday",
            )

    def test_reserves_only_after_safe_plan(self):
        intent, evidence, plan = sample()
        client = CapturingClient()
        result = reserve_prepared_intent(
            client, intent, evidence, plan,
            profile_id="main_filters", profile_version=1, strategy="intraday",
        )
        self.assertTrue(result["ok"])
        self.assertEqual(client.payload["channel"], "online")
        self.assertEqual(client.payload["profile_version"], 1)


if __name__ == "__main__":
    unittest.main()
