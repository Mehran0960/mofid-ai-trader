import unittest

from mofid.manual_offline_order import (
    EXPECTED_ISIN,
    available_buying_power_rial,
    offline_access_flags,
    select_ayar_symbol,
    validate_manual_intent,
)


class ManualOfflineOrderTests(unittest.TestCase):
    def test_selects_exact_active_ayar_isin(self):
        row = {
            "symbolIsin": EXPECTED_ISIN,
            "symbolName": "عیار",
            "symbolTitle": "صندوق سرمایه‌گذاری عیار",
            "isActive": True,
        }
        selected = select_ayar_symbol({"symbols": [row]})
        self.assertEqual(selected["broker_symbol_name"], "عیار")

    def test_rejects_missing_inactive_or_ambiguous_symbol(self):
        inactive = {
            "symbolIsin": EXPECTED_ISIN,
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

    def test_allows_exact_four_unit_order_with_funds_and_etf_minimum(self):
        notional, required = validate_manual_intent(
            quantity=4,
            price_rial=653_490,
            buying_power_rial=3_000_000,
        )
        self.assertEqual(notional, 2_613_960)
        self.assertEqual(required, 2_640_100)

    def test_rejects_wrong_quantity_price_and_insufficient_funds(self):
        with self.assertRaisesRegex(ValueError, "FOUR_UNIT"):
            validate_manual_intent(
                quantity=5,
                price_rial=653_490,
                buying_power_rial=3_000_000,
            )
        with self.assertRaisesRegex(ValueError, "PRICE_OUTSIDE"):
            validate_manual_intent(
                quantity=4,
                price_rial=900_000,
                buying_power_rial=3_000_000,
            )
        with self.assertRaisesRegex(ValueError, "INSUFFICIENT"):
            validate_manual_intent(
                quantity=4,
                price_rial=653_490,
                buying_power_rial=2_600_000,
            )


if __name__ == "__main__":
    unittest.main()
