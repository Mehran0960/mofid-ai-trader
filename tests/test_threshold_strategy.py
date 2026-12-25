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


NOW = datetime(2026, 12, 25, 9, 0, tzinfo=timezone.utc)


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
        min_order_value_rial=1_500_000,
        low_allowed_price=900,
        high_allowed_price=1_100,
        price_tick=1,
    )
    values.update(overrides)
    return QuoteSnapshot(**values)


def state(**overrides):
    values = dict(isin="IRTEST000001", symbol="نمونه", reference_price=1_000)
    values.update(overrides)
    return InstrumentState(**values)


class ThresholdStrategyTests(unittest.TestCase):
    def test_first_observation_seeds_anchor_without_order(self):
        current, signal = evaluate_threshold(
            InstrumentState("IRTEST000001", "نمونه"),
            quote(1_000),
            now=NOW,
            sellable_quantity=5000,
            buying_power_rial=5_000_000,
        )
        self.assertEqual(signal.action, "SEED_REFERENCE")
        self.assertEqual(current.reference_price, 1_000)
        self.assertEqual(signal.quantity, 0)

    def test_no_trade_inside_one_percent_band(self):
        current, signal = evaluate_threshold(
            state(), quote(1_005), now=NOW,
            sellable_quantity=5000, buying_power_rial=5_000_000,
        )
        self.assertEqual(signal.action, "WAIT")
        self.assertEqual(signal.reason, "WITHIN_THRESHOLD")
        self.assertEqual(current.reference_price, 1_000)

    def test_one_percent_rise_emits_fixed_notional_sell_capped_by_free_holding(self):
        _, signal = evaluate_threshold(
            state(), quote(1_010, min_order_value_rial=1_000_000), now=NOW,
            sellable_quantity=1_250, buying_power_rial=5_000_000,
        )
        self.assertEqual(signal.action, "SELL")
        self.assertEqual(signal.quantity, 1_250)
        self.assertEqual(signal.notional_rial, 1_262_500)
        self.assertEqual(signal.reason, "PRICE_THRESHOLD_CROSSED")

    def test_one_percent_fall_emits_fixed_notional_buy_capped_by_cash(self):
        _, signal = evaluate_threshold(
            state(), quote(990), now=NOW,
            sellable_quantity=5_000, buying_power_rial=1_200_000,
            policy=ThresholdPolicy(order_notional_rial=2_000_000),
        )
        self.assertEqual(signal.action, "WAIT")
        self.assertEqual(signal.reason, "ORDER_BELOW_BROKER_MINIMUM_NOTIONAL")

    def test_one_percent_fall_generates_buy_when_order_is_fundable(self):
        _, signal = evaluate_threshold(
            state(), quote(990), now=NOW,
            sellable_quantity=0, buying_power_rial=5_000_000,
        )
        self.assertEqual(signal.action, "BUY")
        self.assertEqual(signal.quantity, 2_020)
        self.assertEqual(signal.notional_rial, 1_999_800)

    def test_pending_order_blocks_new_signal_even_after_more_price_movement(self):
        pending = mark_order_pending(state(), order_id="ord-1", side="BUY")
        _, signal = evaluate_threshold(
            pending, quote(1_020), now=NOW,
            sellable_quantity=5_000, buying_power_rial=5_000_000,
        )
        self.assertEqual(signal.action, "WAIT")
        self.assertEqual(signal.reason, "ORDER_ALREADY_PENDING")

    def test_external_broker_order_blocks_signal_for_same_instrument(self):
        _, signal = evaluate_threshold(
            state(), quote(990), now=NOW,
            sellable_quantity=5_000, buying_power_rial=5_000_000,
            instrument_has_active_broker_order=True,
        )
        self.assertEqual(signal.action, "WAIT")
        self.assertEqual(signal.reason, "BROKER_ORDER_ALREADY_PENDING")

    def test_fill_price_not_order_limit_price_becomes_new_anchor(self):
        pending = mark_order_pending(state(), order_id="ord-1", side="BUY")
        updated = record_execution(
            pending,
            order_id="ord-1",
            side="BUY",
            cumulative_filled_quantity=1_000,
            cumulative_average_fill_price=985,
            order_terminal=False,
        )
        self.assertEqual(updated.last_fill_price, 985)
        self.assertEqual(updated.anchor_price, 985)
        self.assertEqual(updated.pending_order_id, "ord-1")
        _, signal = evaluate_threshold(
            updated, quote(994), now=NOW,
            sellable_quantity=5000, buying_power_rial=5_000_000,
        )
        self.assertEqual(signal.action, "WAIT")

    def test_terminal_partial_fill_updates_anchor_and_releases_order_slot(self):
        pending = mark_order_pending(state(), order_id="ord-2", side="SELL")
        updated = record_execution(
            pending,
            order_id="ord-2",
            side="SELL",
            cumulative_filled_quantity=500,
            cumulative_average_fill_price=1_015,
            order_terminal=True,
        )
        self.assertEqual(updated.last_fill_price, 1_015)
        self.assertIsNone(updated.pending_order_id)
        self.assertIsNone(updated.pending_side)

    def test_cancelled_unfilled_order_can_be_cleared_without_changing_anchor(self):
        pending = mark_order_pending(state(), order_id="ord-3", side="BUY")
        updated = close_order_without_fill(pending, order_id="ord-3")
        self.assertEqual(updated.anchor_price, 1_000)
        self.assertIsNone(updated.pending_order_id)

    def test_partially_filled_order_cannot_be_closed_as_unfilled(self):
        pending = mark_order_pending(state(), order_id="ord-6", side="BUY")
        partially_filled = record_execution(
            pending,
            order_id="ord-6",
            side="BUY",
            cumulative_filled_quantity=100,
            cumulative_average_fill_price=990,
            order_terminal=False,
        )
        with self.assertRaisesRegex(ValueError, "ORDER_HAS_CONFIRMED_PARTIAL_FILL"):
            close_order_without_fill(partially_filled, order_id="ord-6")

    def test_execution_must_match_the_pending_order_and_side(self):
        pending = mark_order_pending(state(), order_id="ord-7", side="SELL")
        with self.assertRaisesRegex(ValueError, "EXECUTION_ORDER_ID_MISMATCH"):
            record_execution(
                pending,
                order_id="different-order",
                side="SELL",
                cumulative_filled_quantity=10,
                cumulative_average_fill_price=1_010,
                order_terminal=True,
            )
        with self.assertRaisesRegex(ValueError, "EXECUTION_SIDE_MISMATCH"):
            record_execution(
                pending,
                order_id="ord-7",
                side="BUY",
                cumulative_filled_quantity=10,
                cumulative_average_fill_price=1_010,
                order_terminal=True,
            )

    def test_stale_quote_blocks_signal(self):
        old_quote = replace(quote(1_020), observed_at=NOW - timedelta(seconds=121))
        _, signal = evaluate_threshold(
            state(), old_quote, now=NOW,
            sellable_quantity=5000, buying_power_rial=5_000_000,
        )
        self.assertEqual(signal.action, "WAIT")
        self.assertEqual(signal.reason, "STALE_OR_FUTURE_QUOTE")

    def test_order_minimum_notional_is_symbol_specific(self):
        _, signal = evaluate_threshold(
            state(), quote(1_010, min_order_value_rial=2_500_000),
            now=NOW, sellable_quantity=5000, buying_power_rial=5_000_000,
        )
        self.assertEqual(signal.action, "WAIT")
        self.assertEqual(signal.reason, "ORDER_BELOW_BROKER_MINIMUM_NOTIONAL")

    def test_missing_sellable_quantity_does_not_create_sell_order(self):
        _, signal = evaluate_threshold(
            state(), quote(1_010), now=NOW,
            sellable_quantity=0, buying_power_rial=5_000_000,
        )
        self.assertEqual(signal.action, "WAIT")
        self.assertEqual(signal.reason, "ORDER_BELOW_BROKER_MINIMUM_QUANTITY")

    def test_same_execution_cannot_report_lower_cumulative_fill_quantity(self):
        pending = mark_order_pending(state(), order_id="ord-5", side="BUY")
        updated = record_execution(
            pending,
            order_id="ord-5",
            side="BUY",
            cumulative_filled_quantity=500,
            cumulative_average_fill_price=990,
            order_terminal=False,
        )
        with self.assertRaisesRegex(ValueError, "EXECUTION_QUANTITY_REGRESSION"):
            record_execution(
                updated,
                order_id="ord-5",
                side="BUY",
                cumulative_filled_quantity=400,
                cumulative_average_fill_price=990,
                order_terminal=True,
            )

    def test_policy_accepts_numeric_threshold_and_fee_inputs(self):
        policy = ThresholdPolicy(
            order_notional_rial=2_000_000,
            threshold_pct=1,
            commission_rate=0.01,
        )
        _, signal = evaluate_threshold(
            state(), quote(990), now=NOW,
            sellable_quantity=0, buying_power_rial=2_000_000,
            policy=policy,
        )
        self.assertEqual(signal.action, "BUY")
        self.assertLessEqual(signal.notional_rial, 2_000_000)

    def test_unconfirmed_execution_cannot_move_anchor(self):
        pending = mark_order_pending(state(), order_id="ord-4", side="BUY")
        with self.assertRaises(ValueError):
            record_execution(
                pending,
                order_id="ord-4",
                side="BUY",
                cumulative_filled_quantity=0,
                cumulative_average_fill_price=990,
                order_terminal=True,
            )
        self.assertEqual(pending.anchor_price, 1_000)


if __name__ == "__main__":
    unittest.main()
