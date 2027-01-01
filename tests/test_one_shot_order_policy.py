import unittest

from mofid.one_shot_order_policy import (
    evaluate_smart_order_eligibility,
    validate_one_shot_identity,
)


class OneShotOrderPolicyTests(unittest.TestCase):
    def test_accepts_exact_buy_identity_for_online_and_offline(self):
        for channel in ("online", "offline"):
            decision = validate_one_shot_identity(
                symbol="صنم",
                isin="IRO3SANAM001",
                side="BUY",
                channel=channel,
                quantity=1,
                price_rial=125000,
            )
            self.assertTrue(decision.allowed, decision.reason_code)

    def test_rejects_sell_until_sellable_quantity_adapter_is_verified(self):
        decision = validate_one_shot_identity(
            symbol="صنم", isin="IRO3SANAM001", side="SELL",
            channel="offline", quantity=1, price_rial=125000,
        )
        self.assertFalse(decision.allowed)
        self.assertEqual("ONE_SHOT_BUY_ONLY_IN_THIS_RELEASE", decision.reason_code)

    def test_rejects_unknown_channel_and_invalid_identity(self):
        for kwargs, expected in [
            ({"channel": "smart"}, "CHANNEL_ADAPTER_NOT_RELEASED"),
            ({"isin": "not-an-isin"}, "BROKER_ISIN_INVALID"),
            ({"quantity": 0}, "QUANTITY_INVALID"),
            ({"price_rial": 0}, "BROKER_PREFILLED_PRICE_REQUIRED"),
        ]:
            base = dict(
                symbol="صنم", isin="IRO3SANAM001", side="BUY",
                channel="offline", quantity=1, price_rial=125000,
            )
            base.update(kwargs)
            result = validate_one_shot_identity(**base)
            self.assertFalse(result.allowed)
            self.assertEqual(expected, result.reason_code)

    def test_smart_order_accepts_inclusive_mofid_value_bounds(self):
        for value in (500_000_000, 200_000_000_000):
            result = evaluate_smart_order_eligibility(
                side="BUY", order_value_rial=value, market_state="OPEN",
                market_class="equity", ipo_age_days=10, queue_state="NONE",
                agreement_confirmed=True, same_side_order_exists=False,
            )
            self.assertTrue(result.allowed, result.reason_code)

    def test_smart_order_rejects_outside_value_bounds(self):
        for value in (499_999_999, 200_000_000_001):
            result = evaluate_smart_order_eligibility(
                side="BUY", order_value_rial=value, market_state="OPEN",
                market_class="equity", ipo_age_days=10, queue_state="NONE",
                agreement_confirmed=True, same_side_order_exists=False,
            )
            self.assertFalse(result.allowed)
            self.assertEqual("SMART_ORDER_VALUE_OUTSIDE_MOFID_LIMITS", result.reason_code)


    def test_smart_order_requires_agreement_and_no_existing_same_side_order(self):
        base = dict(
            side="BUY", order_value_rial=1_000_000_000,
            market_state="OPEN", market_class="equity",
            ipo_age_days=10, queue_state="NONE",
        )
        missing_agreement = evaluate_smart_order_eligibility(
            **base, agreement_confirmed=False, same_side_order_exists=False
        )
        self.assertFalse(missing_agreement.allowed)
        self.assertEqual("SMART_ORDER_AGREEMENT_NOT_CONFIRMED", missing_agreement.reason_code)
        duplicate = evaluate_smart_order_eligibility(
            **base, agreement_confirmed=True, same_side_order_exists=True
        )
        self.assertFalse(duplicate.allowed)
        self.assertEqual("SMART_ORDER_ALREADY_EXISTS_FOR_SYMBOL_AND_SIDE", duplicate.reason_code)

    def test_smart_order_rejects_unverified_asset_class(self):
        result = evaluate_smart_order_eligibility(
            side="BUY", order_value_rial=1_000_000_000,
            market_state="OPEN", market_class="commodity_receipt",
            ipo_age_days=10, queue_state="NONE",
            agreement_confirmed=True, same_side_order_exists=False,
        )
        self.assertFalse(result.allowed)
        self.assertEqual("SMART_ORDER_ASSET_CLASS_NOT_VERIFIED", result.reason_code)

    def test_smart_order_rejects_closed_market_options_recent_ipo_and_queue(self):
        scenarios = [
            ({"market_state": "CLOSED"}, "SMART_ORDERS_NOT_ALLOWED_OUTSIDE_CONTINUOUS_SESSION"),
            ({"market_class": "option"}, "SMART_ORDERS_UNAVAILABLE_FOR_OPTIONS"),
            ({"ipo_age_days": 9}, "SMART_ORDERS_BLOCKED_FOR_RECENT_IPO"),
            ({"queue_state": "BUY_QUEUE"}, "SMART_ORDERS_BLOCKED_IN_PRICE_QUEUE"),
        ]
        for change, expected in scenarios:
            params = dict(
                side="BUY", order_value_rial=1_000_000_000,
                market_state="OPEN", market_class="equity",
                ipo_age_days=10, queue_state="NONE", agreement_confirmed=True,
                same_side_order_exists=False,
            )
            params.update(change)
            result = evaluate_smart_order_eligibility(**params)
            self.assertFalse(result.allowed)
            self.assertEqual(expected, result.reason_code)


if __name__ == "__main__":
    unittest.main()
