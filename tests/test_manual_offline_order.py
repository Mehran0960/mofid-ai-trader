import unittest

from mofid.manual_offline_order import (
    available_buying_power_rial,
    offline_access_flags,
    merge_offline_access_state,
    select_ayar_symbol,
    validate_manual_intent,
    validate_offline_baseline,
    submit_manual_offline_once,
)


class ManualOfflineOrderTests(unittest.TestCase):
    def test_retired_manual_submit_helper_is_hard_disabled_before_page_access(self):
        from mofid.order_execution import LiveTradingDisabled

        class NeverTouchPage:
            def locator(self, selector):
                raise AssertionError("legacy helper must not inspect the UI")

        with self.assertRaisesRegex(
            LiveTradingDisabled, "LEGACY_MANUAL_OFFLINE_SUBMIT_DISABLED"
        ):
            submit_manual_offline_once(
                NeverTouchPage(),
                draft=None,
                decision=None,
                before_rows=[],
                baseline_verified=True,
                reconcile=lambda: [],
                pre_submit_validate=lambda: True,
                manual_confirmation=True,
            )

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

    def test_positive_entitlement_evidence_is_not_erased_by_later_responses(self):
        self.assertEqual(
            merge_offline_access_state(
                {"claim": False, "feature": None},
                {"claim": True, "feature": False},
            ),
            {"claim": True, "feature": False},
        )
        self.assertEqual(
            merge_offline_access_state(
                {"claim": True, "feature": True},
                {"claim": False, "feature": False},
            ),
            {"claim": True, "feature": True},
        )

    def test_access_state_stays_unknown_until_evidence_is_observed(self):
        self.assertEqual(
            merge_offline_access_state(
                {"claim": None, "feature": None},
                {"claim": None, "feature": False},
            ),
            {"claim": None, "feature": False},
        )

    def test_positive_account_contract_survives_unrelated_contract_list(self):
        claim, _feature = offline_access_flags({
            "unrelated": {"contracts": ["OTHER"]},
            "userAccountInfo": {"contracts": ["OfflineOrder_1.0"]},
        })
        self.assertIs(claim, True)

    def test_positive_feature_flag_survives_unrelated_disabled_feature(self):
        _claim, feature = offline_access_flags({
            "unrelated": {"name": "OfflineOrder", "enabled": False},
            "features": [{"name": "OfflineOrder", "enabled": True}],
        })
        self.assertIs(feature, True)

    def test_missing_or_disabled_offline_access_is_not_authorised(self):
        claim, feature = offline_access_flags({
            "userAccountInfo": {"contracts": ["OTHER"]},
            "features": [{"name": "offline-order", "enabled": False}],
        })
        self.assertIs(claim, False)
        self.assertIs(feature, False)
        self.assertEqual(offline_access_flags({"unknown": []}), (None, None))

    def test_allows_exact_four_unit_order_with_current_broker_limits(self):
        notional, required = validate_manual_intent(
            quantity=4,
            price_rial=653_500,
            buying_power_rial=3_000_000,
            low_allowed_price=600_000,
            high_allowed_price=700_000,
            min_quantity=1,
            max_quantity=10_000,
            price_tick_size=100,
        )
        self.assertEqual(notional, 2_614_000)
        self.assertEqual(required, 2_640_140)

    def test_rejects_quantity_price_cash_and_tick_mismatches(self):
        common = dict(
            price_rial=653_500, buying_power_rial=3_000_000,
            low_allowed_price=600_000, high_allowed_price=700_000,
            min_quantity=1, max_quantity=10_000, price_tick_size=100,
        )
        with self.assertRaisesRegex(ValueError, "FOUR_UNIT"):
            validate_manual_intent(quantity=5, **common)
        with self.assertRaisesRegex(ValueError, "CURRENT_BROKER_LIMITS"):
            validate_manual_intent(quantity=4, **dict(common, price_rial=750_000))
        with self.assertRaisesRegex(ValueError, "TICK_SIZE"):
            validate_manual_intent(quantity=4, **dict(common, price_rial=653_550))
        with self.assertRaisesRegex(ValueError, "INSUFFICIENT"):
            validate_manual_intent(quantity=4, **dict(common, buying_power_rial=2_600_000))

    def test_offline_order_baseline_requires_unique_complete_ids(self):
        self.assertEqual(validate_offline_baseline([], "IRTKMOFD0001"), set())
        rows = [{"draft_id":"draft-1","symbol_isin":"IRTKMOFD0001","side":"0"}]
        self.assertEqual(validate_offline_baseline(rows, "IRTKMOFD0001"), {"draft-1"})
        with self.assertRaisesRegex(RuntimeError, "INCOMPLETE"):
            validate_offline_baseline([{"symbol_isin":"IRTKMOFD0001","side":"0"}], "IRTKMOFD0001")
        with self.assertRaisesRegex(RuntimeError, "INCOMPLETE"):
            validate_offline_baseline([
                {"draft_id":"draft-1","symbol_isin":"IRTKMOFD0001","side":"0"},
                {"draft_id":"draft-1","symbol_isin":"IRTKMOFD0001","side":"0"},
            ], "IRTKMOFD0001")


if __name__ == "__main__":
    unittest.main()
