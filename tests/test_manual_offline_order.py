import unittest
from unittest.mock import patch

from mofid.order_execution import OrderDecision, OrderDraft, OrderSubmissionUncertain

from mofid.manual_offline_order import (
    available_buying_power_rial,
    offline_access_flags,
    select_ayar_symbol,
    validate_manual_intent,
    validate_offline_baseline,
    validate_prior_ayar_buy_order,
    submit_manual_offline_once,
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

    def test_allows_exact_three_unit_order_with_current_broker_limits(self):
        notional, required = validate_manual_intent(
            quantity=3,
            price_rial=653_500,
            buying_power_rial=3_000_000,
            low_allowed_price=600_000,
            high_allowed_price=700_000,
            min_quantity=1,
            max_quantity=10_000,
            price_tick_size=100,
        )
        self.assertEqual(notional, 1_960_500)
        self.assertEqual(required, 1_980_105)

    def test_rejects_quantity_price_cash_and_tick_mismatches(self):
        common = dict(
            price_rial=653_500, buying_power_rial=3_000_000,
            low_allowed_price=600_000, high_allowed_price=700_000,
            min_quantity=1, max_quantity=10_000, price_tick_size=100,
        )
        with self.assertRaisesRegex(ValueError, "THREE_UNIT"):
            validate_manual_intent(quantity=4, **common)
        with self.assertRaisesRegex(ValueError, "CURRENT_BROKER_LIMITS"):
            validate_manual_intent(quantity=3, **dict(common, price_rial=750_000))
        with self.assertRaisesRegex(ValueError, "TICK_SIZE"):
            validate_manual_intent(quantity=3, **dict(common, price_rial=653_550))
        with self.assertRaisesRegex(ValueError, "INSUFFICIENT"):
            validate_manual_intent(quantity=3, **dict(common, buying_power_rial=1_900_000))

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


    def test_requires_exactly_one_existing_three_unit_ayar_buy_before_addition(self):
        rows = [
            {"draft_id":"original-3","symbol_isin":"IRTKMOFD0001","side":"0",
             "volume":3,"price":659_659,"volume_done":0},
            {"draft_id":"other-symbol","symbol_isin":"IROTHER00001","side":"0",
             "volume":5,"price":100_000},
        ]
        all_ids, ayar_ids = validate_prior_ayar_buy_order(rows, "IRTKMOFD0001")
        self.assertEqual(all_ids, {"original-3", "other-symbol"})
        self.assertEqual(ayar_ids, {"original-3"})

    def test_blocks_when_prior_ayar_order_is_missing_duplicated_or_not_three_units(self):
        row = {"draft_id":"original-3","symbol_isin":"IRTKMOFD0001","side":"0",
               "volume":3,"price":659_659}
        with self.assertRaisesRegex(RuntimeError, "EXPECTED_ONE_EXISTING"):
            validate_prior_ayar_buy_order([], "IRTKMOFD0001")
        with self.assertRaisesRegex(RuntimeError, "EXPECTED_ONE_EXISTING"):
            validate_prior_ayar_buy_order([row, dict(row, draft_id="another")], "IRTKMOFD0001")
        with self.assertRaisesRegex(RuntimeError, "QUANTITY_NOT_THREE"):
            validate_prior_ayar_buy_order([dict(row, volume=4)], "IRTKMOFD0001")

    def test_submits_one_additional_three_unit_order_and_preserves_original_id(self):
        original = {"draft_id":"original-3","symbol_isin":"IRTKMOFD0001","side":"0",
                    "volume":3,"price":659_659,"volume_done":0}
        added = {"draft_id":"added-3","symbol_isin":"IRTKMOFD0001","side":"0",
                 "volume":3,"price":660_000,"volume_done":0}
        class SubmitControl:
            def __init__(self): self.click_count=0; self.first=self
            def count(self): return 1
            def is_visible(self): return True
            def is_enabled(self): return True
            def click(self, **kwargs): self.click_count += 1
        class FakePage:
            def __init__(self): self.control=SubmitControl()
            def locator(self, selector): return self.control
        draft = OrderDraft(
            side="BUY", isin="IRTKMOFD0001", symbol_name="عیار",
            asset_class="gold_fund", price=660_000, stop_price=None,
            commission_rate=None, low_allowed_price=600_000,
            high_allowed_price=700_000, min_quantity=1, max_quantity=100,
            requested_quantity=3, is_active=True,
        )
        decision = OrderDecision(
            allowed=True, reason="EXPLICIT_USER_DIRECTED_OFFLINE_ORDER",
            quantity=3, notional_rial=1_980_000,
        )
        page=FakePage()
        with patch("mofid.manual_offline_order._prepare_offline_order_form", return_value="#submit"):
            draft_id = submit_manual_offline_once(
                page, draft, decision, before_rows=[original],
                baseline_verified=True, reconcile=lambda: [original, added],
                pre_submit_validate=lambda: True, manual_confirmation=True,
            )
        self.assertEqual(draft_id, "added-3")
        self.assertEqual(page.control.click_count, 1)

    def test_ambiguous_second_order_is_not_retried_or_accepted(self):
        original = {"draft_id":"original-3","symbol_isin":"IRTKMOFD0001","side":"0",
                    "volume":3,"price":659_659}
        added = {"draft_id":"added-3","symbol_isin":"IRTKMOFD0001","side":"0",
                 "volume":3,"price":660_000}
        duplicate = dict(added, draft_id="added-3-second")
        class SubmitControl:
            def __init__(self): self.click_count=0; self.first=self
            def count(self): return 1
            def is_visible(self): return True
            def is_enabled(self): return True
            def click(self, **kwargs): self.click_count += 1
        class FakePage:
            def __init__(self): self.control=SubmitControl()
            def locator(self, selector): return self.control
        draft = OrderDraft(
            side="BUY", isin="IRTKMOFD0001", symbol_name="عیار",
            asset_class="gold_fund", price=660_000, stop_price=None,
            commission_rate=None, low_allowed_price=600_000,
            high_allowed_price=700_000, min_quantity=1, max_quantity=100,
            requested_quantity=3, is_active=True,
        )
        decision = OrderDecision(
            allowed=True, reason="EXPLICIT_USER_DIRECTED_OFFLINE_ORDER",
            quantity=3, notional_rial=1_980_000,
        )
        page=FakePage()
        with patch("mofid.manual_offline_order._prepare_offline_order_form", return_value="#submit"):
            with self.assertRaisesRegex(OrderSubmissionUncertain, "NOT_UNIQUELY_VERIFIED"):
                submit_manual_offline_once(
                    page, draft, decision, before_rows=[original],
                    baseline_verified=True, reconcile=lambda: [original, added, duplicate],
                    pre_submit_validate=lambda: True, manual_confirmation=True,
                )
        self.assertEqual(page.control.click_count, 1)


if __name__ == "__main__":
    unittest.main()
