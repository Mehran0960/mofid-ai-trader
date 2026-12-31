import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from mofid.threshold_strategy import (
    InstrumentState,
    QuoteSnapshot,
    ThresholdPolicy,
    close_order_without_fill,
    evaluate_threshold,
    mark_order_pending,
    record_execution,
)

UTC = timezone.utc
NOW = datetime(2026, 12, 31, 5, 0, tzinfo=UTC)


def quote(price=1_000, **overrides):
    values = dict(
        isin="IRTEST000001",
        symbol="نمونه",
        last_price=price,
        observed_at=NOW,
        is_active=True,
        is_tradable=True,
        min_quantity=10,
        max_quantity=100_000,
        lot_size=10,
        min_order_value_rial=5_000_000,
        low_allowed_price=900,
        high_allowed_price=1_100,
        spread_pct=Decimal("0.1"),
        price_tick=1,
    )
    values.update(overrides)
    return QuoteSnapshot(**values)


def state(**overrides):
    values = dict(
        isin="IRTEST000001",
        symbol="نمونه",
        reference_price=1_000,
        reference_at=NOW,
    )
    values.update(overrides)
    return InstrumentState(**values)


def account(**overrides):
    values = dict(
        held_quantity=0,
        sellable_quantity=0,
        buying_power_rial=30_000_000,
        account_equity_rial=30_000_000,
        current_symbol_value_rial=0,
        current_gross_exposure_rial=0,
    )
    values.update(overrides)
    return values


def evaluate(current_state=None, current_quote=None, **kwargs):
    policy = kwargs.pop("policy", ThresholdPolicy())
    args = account()
    args.update(kwargs)
    return evaluate_threshold(
        current_state or state(),
        current_quote or quote(),
        now=NOW,
        policy=policy,
        **args,
    )


class MixedHorizonThresholdTests(unittest.TestCase):
    def test_initial_observation_seeds_reference_without_order(self):
        current, signal = evaluate(
            InstrumentState("IRTEST000001", "نمونه"),
            quote(),
        )
        self.assertEqual(signal.action, "SEED_REFERENCE")
        self.assertEqual(current.reference_price, 1_000)
        self.assertEqual(current.reference_at, NOW)
        self.assertEqual(signal.quantity, 0)

    def test_small_move_does_not_trigger_before_cost_adjusted_threshold(self):
        _, signal = evaluate(current_quote=quote(985))
        self.assertEqual(signal.action, "WAIT")
        self.assertEqual(signal.reason, "WITHIN_BUY_THRESHOLD")

    def test_intraday_drop_triggers_buy_after_cost_floor(self):
        policy = ThresholdPolicy(intraday_threshold_pct=Decimal("1.0"))
        _, signal = evaluate(current_quote=quote(980), policy=policy)
        self.assertEqual(signal.action, "BUY")
        self.assertEqual(signal.horizon, "INTRADAY")
        self.assertGreater(signal.trigger_pct, Decimal("1.5"))
        self.assertGreaterEqual(signal.change_pct.copy_abs(), signal.trigger_pct)

    def test_swing_threshold_is_used_after_tehran_date_changes(self):
        prior = datetime(2026, 12, 30, 5, 0, tzinfo=UTC)
        _, signal = evaluate(
            current_state=state(reference_at=prior),
            current_quote=quote(975),
        )
        self.assertEqual(signal.action, "WAIT")
        self.assertEqual(signal.horizon, "SWING")
        self.assertEqual(signal.trigger_pct, Decimal("3.0"))

    def test_three_percent_swing_drop_generates_buy_candidate(self):
        prior = datetime(2026, 12, 30, 5, 0, tzinfo=UTC)
        _, signal = evaluate(
            current_state=state(reference_at=prior),
            current_quote=quote(970),
        )
        self.assertEqual(signal.action, "BUY")
        self.assertEqual(signal.horizon, "SWING")

    def test_order_size_is_capped_by_single_symbol_exposure(self):
        _, signal = evaluate(
            current_quote=quote(980),
            account_equity_rial=20_000_000,
        )
        self.assertEqual(signal.action, "BUY")
        self.assertLessEqual(signal.notional_rial, 7_000_000)
        self.assertGreaterEqual(signal.notional_rial, 5_000_000)

    def test_existing_online_minimum_order_value_is_enforced(self):
        _, signal = evaluate(current_quote=quote(980, min_order_value_rial=12_000_000))
        self.assertEqual(signal.action, "WAIT")
        self.assertEqual(signal.reason, "ORDER_BELOW_BROKER_MINIMUM_NOTIONAL")

    def test_incomplete_equity_state_blocks_buy(self):
        _, signal = evaluate(
            current_quote=quote(970),
            account_equity_rial=None,
        )
        self.assertEqual(signal.action, "WAIT")
        self.assertEqual(signal.reason, "ACCOUNT_EQUITY_NOT_VERIFIED")

    def test_existing_holding_is_not_averaged_down(self):
        position = state(last_fill_price=1_000, last_fill_at=NOW, last_fill_side="BUY")
        _, signal = evaluate(
            current_state=position,
            current_quote=quote(970),
            held_quantity=1_000,
            sellable_quantity=1_000,
        )
        self.assertEqual(signal.action, "WAIT")
        self.assertEqual(signal.reason, "WITHIN_SELL_OR_STOP_THRESHOLD")

    def test_existing_holding_sells_only_verified_sellable_quantity(self):
        position = state(last_fill_price=1_000, last_fill_at=NOW, last_fill_side="BUY")
        _, signal = evaluate(
            current_state=position,
            current_quote=quote(1_020),
            held_quantity=6_000,
            sellable_quantity=6_000,
        )
        self.assertEqual(signal.action, "SELL")
        self.assertEqual(signal.quantity, 6_000)
        self.assertEqual(signal.notional_rial, 6_120_000)

    def test_stop_loss_can_trigger_exit(self):
        position = state(last_fill_price=1_000, last_fill_at=NOW, last_fill_side="BUY")
        _, signal = evaluate(
            current_state=position,
            current_quote=quote(949),
            held_quantity=6_000,
            sellable_quantity=6_000,
        )
        self.assertEqual(signal.action, "SELL")
        self.assertEqual(signal.reason, "STOP_LOSS_TRIGGERED")

    def test_unknown_or_wide_spread_blocks_signal(self):
        _, missing = evaluate(current_quote=quote(970, spread_pct=None))
        _, wide = evaluate(current_quote=quote(970, spread_pct=Decimal("1.2")))
        self.assertEqual(missing.reason, "SPREAD_NOT_VERIFIED")
        self.assertEqual(wide.reason, "SPREAD_TOO_WIDE_OR_INVALID")

    def test_spread_is_added_to_transaction_cost_floor(self):
        _, narrow = evaluate(current_quote=quote(980, spread_pct=Decimal("0.1")))
        _, wider = evaluate(current_quote=quote(980, spread_pct=Decimal("0.8")))
        self.assertEqual(narrow.action, "BUY")
        self.assertGreater(wider.trigger_pct, narrow.trigger_pct)

    def test_stale_quote_blocks_signal(self):
        old = replace(quote(970), observed_at=NOW - timedelta(seconds=121))
        _, signal = evaluate(current_quote=old)
        self.assertEqual(signal.reason, "STALE_OR_FUTURE_QUOTE")

    def test_unknown_holdings_block_signal(self):
        _, signal = evaluate(held_quantity=None, sellable_quantity=None)
        self.assertEqual(signal.reason, "HOLDINGS_NOT_VERIFIED")

    def test_unknown_sellable_quantity_blocks_exit(self):
        position = state(last_fill_price=1_000, last_fill_at=NOW, last_fill_side="BUY")
        _, signal = evaluate(
            current_state=position,
            current_quote=quote(1_030),
            held_quantity=1_000,
            sellable_quantity=None,
        )
        self.assertEqual(signal.reason, "SELLABLE_QUANTITY_NOT_VERIFIED")

    def test_active_or_unknown_broker_order_blocks_signal(self):
        _, signal = evaluate(
            current_quote=quote(970),
            broker_has_active_or_unknown_order=True,
        )
        self.assertEqual(signal.reason, "BROKER_ORDER_ALREADY_PENDING")

    def test_fill_anchor_changes_only_after_confirmed_broker_fill(self):
        pending = mark_order_pending(state(), order_id="order-0001", side="BUY")
        updated = record_execution(
            pending,
            order_id="order-0001",
            side="BUY",
            cumulative_filled_quantity=1_000,
            cumulative_average_fill_price=980,
            filled_at=NOW,
            order_terminal=False,
        )
        self.assertEqual(updated.anchor_price, 980)
        self.assertEqual(updated.anchor_at, NOW)
        self.assertEqual(updated.pending_order_id, "order-0001")

    def test_partial_fill_blocks_unfilled_clear(self):
        pending = mark_order_pending(state(), order_id="order-0002", side="BUY")
        filled = record_execution(
            pending,
            order_id="order-0002",
            side="BUY",
            cumulative_filled_quantity=10,
            cumulative_average_fill_price=980,
            filled_at=NOW,
            order_terminal=False,
        )
        with self.assertRaisesRegex(ValueError, "ORDER_HAS_CONFIRMED_PARTIAL_FILL"):
            close_order_without_fill(filled, order_id="order-0002")

    def test_future_reference_timestamp_blocks_signal(self):
        _, signal = evaluate(
            current_state=state(reference_at=NOW + timedelta(seconds=30)),
            current_quote=quote(970),
        )
        self.assertEqual(signal.reason, "REFERENCE_TIMESTAMP_IN_FUTURE")


if __name__ == "__main__":
    unittest.main()
