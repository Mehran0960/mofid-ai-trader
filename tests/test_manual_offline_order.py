import unittest

from mofid.manual_offline_order import (
    MAX_BUDGET_TOMAN,
    available_buying_power_rial,
    offline_access_flags,
    select_ayar_symbol,
    validate_manual_intent,
    validate_offline_baseline,
)


class ManualOfflineOrderTests(unittest.TestCase):
    def test_resolves_exact_active_ayar_symbol_from_live_catalogue(self):
        row = {
            "symbolIsin": "IRTKMOFD0001",
            "symbolName": "عیار",
            "symbolTitle": "صندوق سرمایه‌گذاری عیار",
            "isActive": True,
        }
        selected = select_ayar_symbol({"symbols": [row]})
        self.assertEqual(selected["broker_symbol_name"], "عیار")
        self.assertEqual(selected["broker_symbol_isin"], "IRTKMOFD0001")

    def test_rejects_missing_inactive_or_ambiguous_symbol(self):
        inactive = {
            "symbolIsin": "IRTKMOFD0001",
            "symbolName": "عیار",
            "isActive": False,
        }
        with self.assertRaisesRegex(ValueError, "NOT_UNIQUE"):
            select_ayar_symbol({"symbols": [inactive]})
        with self.assertRaisesRegex(ValueError, "NOT_UNIQUE"):
            select_ayar_symbol({"symbols": [
                dict(inactive, isActive=True),
                dict(inactive, isActive=True),
            ]})

    def test_uses_same_day_buying_power_not_later_settlement_or_credit(self):
        self.assertEqual(
            available_buying_power_rial({
                "buyPowerT0": "1,000,000",
                "buyPowerT1": "2,000,000.0",
                "buyPowerT2": 9_000_000,
                "t0": 1_500_000,
                "credit": 99_000_000,
            }),
            1_000_000,
        )

    def test_requires_same_day_buying_power(self):
        with self.assertRaisesRegex(ValueError, "T0"):
            available_buying_power_rial({
                "buyPowerT1": 9_000_000,
                "buyPowerT2": 12_000_000,
                "credit": 99_000_000,
            })

    def test_offline_order_access_requires_both_account_claim_and_feature_flag(self):
        claim, feature = offline_access_flags({
            "userAccountInfo": {"contracts": ["OTHER", "OfflineOrder_1.0"]},
            "features": [{"name": "OfflineOrder", "enabled": True}],
        })
        self.assertIs(claim, True)
        self.assertIs(feature, True)

    def test_missing_or_disabled_offline_access_is_not_authorised(self):
        claim, feature = offline_access_flags({
            "userAccountInfo": {"contracts": ["OTHER"]},
            "features": [{"name": "offline-order", "enabled": False}],
        })
        self.assertIs(claim, False)
        self.assertIs(feature, False)
        self.assertEqual(offline_access_flags({"unknown": []}), (None, None))

    def test_sizes_ayar_order_under_200k_toman_including_fee_buffer(self):
        notional, required, quantity = validate_manual_intent(
            budget_toman=200_000,
            price_rial=653_500,
            buying_power_rial=3_000_000,
            low_allowed_price=600_000,
            high_allowed_price=700_000,
            min_quantity=1,
            max_quantity=10_000,
            price_tick_size=100,
        )
        self.assertEqual(quantity, 3)
        self.assertEqual(notional, 1_960_500)
        self.assertEqual(required, 1_980_105)
        self.assertLessEqual(required, 200_000 * 10)

    def test_caps_quantity_at_broker_maximum_and_rejects_minimum_above_budget(self):
        _, required, quantity = validate_manual_intent(
            budget_toman=200_000,
            price_rial=10_000,
            buying_power_rial=3_000_000,
            low_allowed_price=9_000,
            high_allowed_price=11_000,
            min_quantity=1,
            max_quantity=5,
            price_tick_size=100,
        )
        self.assertEqual(quantity, 5)
        self.assertEqual(required, 50_500)

        with self.assertRaisesRegex(ValueError, "MINIMUM_ORDER"):
            validate_manual_intent(
                budget_toman=200_000,
                price_rial=653_500,
                buying_power_rial=3_000_000,
                low_allowed_price=600_000,
                high_allowed_price=700_000,
                min_quantity=4,
                max_quantity=10_000,
                price_tick_size=100,
            )

    def test_rejects_budget_over_cap_price_quantity_cash_and_tick_mismatches(self):
        common = dict(
            price_rial=653_500,
            buying_power_rial=3_000_000,
            low_allowed_price=600_000,
            high_allowed_price=700_000,
            min_quantity=1,
            max_quantity=10_000,
            price_tick_size=100,
        )
        with self.assertRaisesRegex(ValueError, "BUDGET_OVER_CAP"):
            validate_manual_intent(budget_toman=MAX_BUDGET_TOMAN + 1, **common)
        with self.assertRaisesRegex(ValueError, "CURRENT_BROKER_LIMITS"):
            validate_manual_intent(
                budget_toman=200_000,
                **dict(common, price_rial=750_000),
            )
        with self.assertRaisesRegex(ValueError, "TICK_SIZE"):
            validate_manual_intent(
                budget_toman=200_000,
                **dict(common, price_rial=653_550),
            )
        with self.assertRaisesRegex(ValueError, "INSUFFICIENT"):
            validate_manual_intent(
                budget_toman=200_000,
                **dict(common, buying_power_rial=1_900_000),
            )

    def test_offline_order_baseline_requires_unique_complete_ids(self):
        self.assertEqual(validate_offline_baseline([], "IRTKMOFD0001"), set())
        rows = [{"draft_id": "draft-1", "symbol_isin": "IRTKMOFD0001", "side": "0"}]
        self.assertEqual(
            validate_offline_baseline(rows, "IRTKMOFD0001"),
            {"draft-1"},
        )
        with self.assertRaisesRegex(RuntimeError, "INCOMPLETE"):
            validate_offline_baseline(
                [{"symbol_isin": "IRTKMOFD0001", "side": "0"}],
                "IRTKMOFD0001",
            )
        with self.assertRaisesRegex(RuntimeError, "INCOMPLETE"):
            validate_offline_baseline([
                {"draft_id": "draft-1", "symbol_isin": "IRTKMOFD0001", "side": "0"},
                {"draft_id": "draft-1", "symbol_isin": "IRTKMOFD0001", "side": "0"},
            ], "IRTKMOFD0001")


if __name__ == "__main__":
    unittest.main()
