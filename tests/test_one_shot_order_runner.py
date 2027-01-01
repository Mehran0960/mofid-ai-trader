import unittest
from datetime import datetime, timezone

from mofid.one_shot_order_runner import OneShotOrderRunError, build_offline_buy_material, calculate_budget_quantity


def valid_snapshot():
    return {
        "authenticated": True, "instrument_verified": True, "instrument_active": True,
        "held_in_portfolio": True, "total_holding_quantity": 100,
        "market_state": "CLOSED", "supported_channels": ["offline"],
        "online_order_book_verified": True, "offline_order_book_verified": True,
        "isin": "IRO3SANAM001", "symbol": "صنم",
        "broker_prefilled_price_rial": 10_000, "low_allowed_price_rial": 9_000,
        "high_allowed_price_rial": 11_000, "price_tick_size_rial": 100,
        "min_quantity": 1, "max_quantity": 1000, "minimum_notional_rial": 1_000_000,
        "available_cash_toman": 1_000_000, "active_orders": [],
        "observed_at": "2027-01-01T10:00:00+00:00",
    }


class OneShotOrderRunnerTests(unittest.TestCase):
    def test_budget_quantity_uses_prefilled_rial_price_and_fee_buffer(self):
        quantity = calculate_budget_quantity(
            budget_toman=200_000, broker_prefilled_price_rial=10_000,
            minimum_quantity=1, maximum_quantity=1000, minimum_notional_rial=1_000_000,
        )
        self.assertEqual(198, quantity)
        self.assertLessEqual(10_000 * quantity, 200_000 * 10)

    def test_builds_exact_one_shot_offline_buy_and_preserves_price(self):
        request, plan, limits = build_offline_buy_material(
            valid_snapshot(), budget_toman=200_000, run_id="1234567890",
            now=datetime(2027, 1, 1, 10, 0, tzinfo=timezone.utc),
        )
        self.assertEqual("BUY", request["side"])
        self.assertEqual("offline", request["channel"])
        self.assertEqual("broker_prefilled", request["price_policy"])
        self.assertEqual(10_000, request["limit_price"])
        self.assertEqual(198, request["quantity"])
        self.assertEqual("صنم", plan.symbol)
        self.assertEqual(15.0, plan.cash_reserve_pct)
        self.assertEqual(9_000, limits["low_allowed_price"])

    def test_rejects_open_market_or_unverified_offline_route(self):
        snapshot = valid_snapshot()
        snapshot["market_state"] = "OPEN"
        with self.assertRaisesRegex(OneShotOrderRunError, "OFFLINE_ORDER_REQUIRES_CLOSED_MARKET"):
            build_offline_buy_material(snapshot, budget_toman=200_000, run_id="1234567890")
        snapshot = valid_snapshot()
        snapshot["supported_channels"] = ["online"]
        with self.assertRaisesRegex(OneShotOrderRunError, "BROKER_OFFLINE_ROUTE_NOT_VERIFIED"):
            build_offline_buy_material(snapshot, budget_toman=200_000, run_id="1234567890")

    def test_requires_existing_portfolio_holding_and_verified_order_books(self):
        snapshot = valid_snapshot()
        snapshot["held_in_portfolio"] = False
        with self.assertRaisesRegex(OneShotOrderRunError, "INSTRUMENT_NOT_HELD_IN_MOFID_PORTFOLIO"):
            build_offline_buy_material(snapshot, budget_toman=200_000, run_id="1234567890")
        snapshot = valid_snapshot()
        snapshot["offline_order_book_verified"] = False
        with self.assertRaisesRegex(OneShotOrderRunError, "OFFLINE_ORDER_BOOK_NOT_VERIFIED"):
            build_offline_buy_material(snapshot, budget_toman=200_000, run_id="1234567890")

    def test_rejects_existing_or_ambiguous_orders_for_same_isin(self):
        snapshot = valid_snapshot()
        snapshot["active_orders"] = [{"isin": "IRO3SANAM001", "state": "UNKNOWN"}]
        with self.assertRaisesRegex(OneShotOrderRunError, "EXISTING_OR_AMBIGUOUS_ORDER_FOR_SYMBOL"):
            build_offline_buy_material(snapshot, budget_toman=200_000, run_id="1234567890")

    def test_rejects_missing_or_out_of_band_prefilled_price(self):
        snapshot = valid_snapshot()
        snapshot["broker_prefilled_price_rial"] = None
        with self.assertRaisesRegex(OneShotOrderRunError, "BROKER_PREFILLED_PRICE_INVALID"):
            build_offline_buy_material(snapshot, budget_toman=200_000, run_id="1234567890")
        snapshot = valid_snapshot()
        snapshot["broker_prefilled_price_rial"] = 11_100
        with self.assertRaisesRegex(OneShotOrderRunError, "BROKER_PREFILLED_PRICE_OUTSIDE_VALID_BAND"):
            build_offline_buy_material(snapshot, budget_toman=200_000, run_id="1234567890")

    def test_budget_and_minimum_lot_fail_closed(self):
        with self.assertRaisesRegex(OneShotOrderRunError, "BUDGET_MUST_BE_BETWEEN_100000_AND_200000_TOMAN"):
            build_offline_buy_material(valid_snapshot(), budget_toman=250_000, run_id="1234567890")
        with self.assertRaisesRegex(OneShotOrderRunError, "BUDGET_CANNOT_REACH_BROKER_MINIMUM_QUANTITY"):
            calculate_budget_quantity(
                budget_toman=100_000, broker_prefilled_price_rial=1_000_000,
                minimum_quantity=1, maximum_quantity=10, minimum_notional_rial=1_000_000,
            )

    def test_buying_power_after_reserve_must_cover_order_plus_fee_buffer(self):
        snapshot = valid_snapshot()
        snapshot["available_cash_toman"] = 100_000
        with self.assertRaisesRegex(OneShotOrderRunError, "ORDER_WOULD_BREACH_CASH_RESERVE"):
            build_offline_buy_material(snapshot, budget_toman=200_000, run_id="1234567890")


if __name__ == "__main__":
    unittest.main()
