import unittest
from datetime import datetime, timedelta, timezone

from mofid.threshold_strategy import (
    InstrumentState,
    QuoteSnapshot,
    close_order_without_fill,
    evaluate_threshold,
    mark_order_pending,
    record_execution,
)

UTC = timezone.utc
NOW = datetime(2026, 12, 31, 5, 0, tzinfo=UTC)


def position_state():
    return InstrumentState(
        isin="IRTEST000001",
        symbol="نمونه",
        last_fill_price=980,
        last_fill_side="BUY",
        last_fill_order_id="previous-buy",
        last_fill_at=NOW,
        position_cost_basis_price=980,
        position_cost_basis_at=NOW,
    )


def current_quote(price=1_030):
    return QuoteSnapshot(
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
        spread_pct=0.1,
        price_tick=1,
    )


class PositionAccountingTests(unittest.TestCase):
    def test_partial_sell_preserves_basis_of_remaining_holding(self):
        pending = mark_order_pending(position_state(), order_id="sell-0001", side="SELL")
        updated = record_execution(
            pending,
            order_id="sell-0001",
            side="SELL",
            cumulative_filled_quantity=500,
            cumulative_average_fill_price=1_020,
            filled_at=NOW + timedelta(minutes=1),
            order_terminal=True,
            remaining_position_quantity=500,
        )
        self.assertEqual(updated.position_cost_basis_price, 980)
        self.assertEqual(updated.anchor_price, 980)
        self.assertIsNone(updated.pending_order_id)

    def test_final_sell_clears_basis_and_seeds_next_entry_reference(self):
        pending = mark_order_pending(position_state(), order_id="sell-0002", side="SELL")
        updated = record_execution(
            pending,
            order_id="sell-0002",
            side="SELL",
            cumulative_filled_quantity=1_000,
            cumulative_average_fill_price=1_020,
            filled_at=NOW + timedelta(minutes=1),
            order_terminal=True,
            remaining_position_quantity=0,
        )
        self.assertIsNone(updated.position_cost_basis_price)
        self.assertEqual(updated.reference_price, 1_020)
        self.assertEqual(updated.anchor_price, 1_020)

    def test_terminal_sell_requires_verified_remaining_quantity(self):
        pending = mark_order_pending(position_state(), order_id="sell-0003", side="SELL")
        with self.assertRaisesRegex(ValueError, "REMAINING_POSITION_QUANTITY_NOT_VERIFIED"):
            record_execution(
                pending,
                order_id="sell-0003",
                side="SELL",
                cumulative_filled_quantity=100,
                cumulative_average_fill_price=1_020,
                filled_at=NOW,
                order_terminal=True,
            )

    def test_position_with_unknown_cost_basis_cannot_trigger_exit(self):
        state = InstrumentState(
            isin="IRTEST000001",
            symbol="نمونه",
            last_fill_price=1_000,
            last_fill_side="SELL",
            last_fill_at=NOW,
        )
        _, signal = evaluate_threshold(
            state,
            current_quote(),
            now=NOW,
            held_quantity=1_000,
            sellable_quantity=1_000,
            buying_power_rial=30_000_000,
            account_equity_rial=30_000_000,
            current_symbol_value_rial=1_000_000,
            current_gross_exposure_rial=1_000_000,
        )
        self.assertEqual(signal.action, "WAIT")
        self.assertEqual(signal.reason, "POSITION_COST_BASIS_UNVERIFIED")


if __name__ == "__main__":
    unittest.main()
