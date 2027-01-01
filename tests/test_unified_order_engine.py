import unittest
from datetime import datetime, timedelta, timezone

from mofid.unified_order_engine import ExecutionEvidence, OrderIntent, evaluate_order_intent


NOW = datetime(2027, 1, 1, 10, 0, tzinfo=timezone.utc)


def intent(**changes):
    values = dict(
        intent_id="intent-0001",
        idempotency_key="intent-key-00000001",
        channel="online",
        side="BUY",
        symbol="نمونه",
        isin="IR0TEST00001",
        limit_price=10000,
        quantity=10,
        created_at=NOW - timedelta(seconds=5),
        expires_at=NOW + timedelta(minutes=2),
    )
    values.update(changes)
    return OrderIntent(**values)


def evidence(**changes):
    values = dict(
        broker_authenticated=True,
        instrument_verified=True,
        instrument_active=True,
        channel_supported=True,
        online_order_book_verified=True,
        offline_order_book_verified=True,
        market_state="OPEN",
        quote_observed_at=NOW - timedelta(seconds=2),
        max_quote_age_seconds=20,
        low_allowed_price=9000,
        high_allowed_price=11000,
        price_tick_size=100,
        min_quantity=1,
        max_quantity=1000,
        minimum_notional_rial=50000,
        required_cash_rial=101000,
        available_cash_rial=200000,
        available_sell_quantity=10,
        risk_approved=True,
        kill_switch_active=False,
        existing_order_isins=(),
        used_idempotency_keys=(),
    )
    values.update(changes)
    return ExecutionEvidence(**values)


class UnifiedOrderEngineTests(unittest.TestCase):
    def test_online_plan_is_prepared_but_never_submitted(self):
        plan = evaluate_order_intent(intent(), evidence(), now=NOW)
        self.assertEqual(plan.status, "PREPARED_NOT_SUBMITTED")
        self.assertFalse(plan.can_submit)
        self.assertFalse(plan.live_submission_enabled)

    def test_offline_order_can_be_prepared_outside_continuous_session(self):
        plan = evaluate_order_intent(
            intent(channel="offline"), evidence(market_state="CLOSED"), now=NOW
        )
        self.assertEqual(plan.status, "PREPARED_NOT_SUBMITTED")
        self.assertFalse(plan.can_submit)

    def test_online_order_is_blocked_outside_continuous_session(self):
        plan = evaluate_order_intent(intent(), evidence(market_state="CLOSED"), now=NOW)
        self.assertIn("ONLINE_CONTINUOUS_SESSION_NOT_OPEN", plan.reason_codes)

    def test_unverified_offline_channel_is_blocked(self):
        plan = evaluate_order_intent(
            intent(channel="offline"), evidence(channel_supported=False), now=NOW
        )
        self.assertIn("ORDER_CHANNEL_NOT_VERIFIED", plan.reason_codes)

    def test_both_order_books_are_required_for_either_channel(self):
        plan = evaluate_order_intent(
            intent(), evidence(offline_order_book_verified=False), now=NOW
        )
        self.assertIn("BOTH_ORDER_BOOKS_MUST_BE_VERIFIED", plan.reason_codes)

    def test_existing_order_in_either_channel_blocks_duplicate(self):
        plan = evaluate_order_intent(
            intent(channel="offline"),
            evidence(existing_order_isins=("IR0TEST00001",)),
            now=NOW,
        )
        self.assertIn("EXISTING_ORDER_FOR_SYMBOL_BLOCKS_BOTH_CHANNELS", plan.reason_codes)

    def test_used_idempotency_key_is_blocked(self):
        plan = evaluate_order_intent(
            intent(), evidence(used_idempotency_keys=("intent-key-00000001",)), now=NOW
        )
        self.assertIn("DUPLICATE_IDEMPOTENCY_KEY", plan.reason_codes)

    def test_expired_intent_is_blocked(self):
        plan = evaluate_order_intent(
            intent(expires_at=NOW - timedelta(seconds=1)), evidence(), now=NOW
        )
        self.assertIn("INTENT_EXPIRED", plan.reason_codes)

    def test_stale_and_future_quotes_are_blocked(self):
        stale = evaluate_order_intent(
            intent(), evidence(quote_observed_at=NOW - timedelta(seconds=30)), now=NOW
        )
        future = evaluate_order_intent(
            intent(), evidence(quote_observed_at=NOW + timedelta(seconds=1)), now=NOW
        )
        self.assertIn("QUOTE_TOO_OLD", stale.reason_codes)
        self.assertIn("QUOTE_TIMESTAMP_IN_FUTURE", future.reason_codes)

    def test_price_band_and_tick_are_enforced(self):
        plan = evaluate_order_intent(intent(limit_price=11050), evidence(), now=NOW)
        self.assertIn("PRICE_OUTSIDE_VERIFIED_BROKER_LIMITS", plan.reason_codes)
        self.assertIn("PRICE_TICK_SIZE_INVALID_OR_MISMATCH", plan.reason_codes)

    def test_cash_and_available_holdings_are_enforced(self):
        buy = evaluate_order_intent(
            intent(), evidence(available_cash_rial=100000), now=NOW
        )
        sell = evaluate_order_intent(
            intent(side="SELL"), evidence(available_sell_quantity=9), now=NOW
        )
        self.assertIn("AVAILABLE_CASH_BELOW_REQUIRED_CASH", buy.reason_codes)
        self.assertIn("SELL_QUANTITY_EXCEEDS_VERIFIED_AVAILABLE_HOLDING", sell.reason_codes)

    def test_kill_switch_and_risk_gate_are_mandatory(self):
        plan = evaluate_order_intent(
            intent(), evidence(kill_switch_active=True, risk_approved=False), now=NOW
        )
        self.assertIn("GLOBAL_KILL_SWITCH_ACTIVE", plan.reason_codes)
        self.assertIn("RISK_APPROVAL_MISSING", plan.reason_codes)

    def test_missing_authentication_or_active_symbol_blocks(self):
        plan = evaluate_order_intent(
            intent(), evidence(broker_authenticated=False, instrument_active=False), now=NOW
        )
        self.assertIn("BROKER_AUTHENTICATION_NOT_VERIFIED", plan.reason_codes)
        self.assertIn("ACTIVE_BROKER_INSTRUMENT_NOT_VERIFIED", plan.reason_codes)


if __name__ == "__main__":
    unittest.main()
