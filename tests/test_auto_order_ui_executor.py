import unittest
from types import SimpleNamespace
from unittest.mock import patch

from mofid.auto_order_ui_executor import (
    ExecutionAuthority,
    execute_offline_buy_once,
)
from mofid.order_form_probe import BUY_SUBMIT, PRICE_INPUT, QUANTITY_INPUT


class FakeValue:
    def __init__(self, value):
        self.value = str(value)
        self.first = self
    def input_value(self):
        return self.value
    def count(self):
        return 1


class FakeButton:
    def __init__(self):
        self.clicked = 0
        self.first = self
    def count(self):
        return 1
    def is_visible(self):
        return True
    def is_enabled(self):
        return True
    def click(self, **kwargs):
        self.clicked += 1


class FakePage:
    url = "https://d.easytrader.ir/"
    def __init__(self):
        self.button = FakeButton()
        self.price = FakeValue("100000")
        self.quantity = FakeValue("2")
    def locator(self, selector):
        if selector == BUY_SUBMIT:
            return self.button
        if selector == PRICE_INPUT:
            return self.price
        if selector == QUANTITY_INPUT:
            return self.quantity
        return FakeButton()


def plan():
    return SimpleNamespace(
        status="PREPARED_NOT_SUBMITTED",
        channel="offline",
        side="BUY",
        price_policy="broker_prefilled",
        intent_id="intent_00000001",
        idempotency_key="a" * 64,
        isin="IRO3AYAR0001",
        symbol="عیار",
        price_rial=100000,
        quantity=2,
    )


def authority():
    return ExecutionAuthority(
        live_submission_enabled=True,
        global_kill_switch_active=False,
        active_profile_matches=True,
        broker_session_verified=True,
        order_route_verified=True,
    )


def limits():
    return {
        "low_allowed_price": 90000,
        "high_allowed_price": 110000,
        "min_quantity": 1,
        "max_quantity": 100,
        "price_tick_size": 100,
    }


class AutoOrderUiExecutorTests(unittest.TestCase):
    def test_one_click_and_unique_broker_reconciliation(self):
        page = FakePage()
        events = []
        def read_orders(_ctx, _token):
            return [{
                "draft_id": "draft-new-1",
                "symbol_isin": "IRO3AYAR0001",
                "side": "0",
                "price": 100000,
                "volume": 2,
                "draft_state": "ACTIVE",
            }]
        with (
            patch("mofid.auto_order_ui_executor.open_offline_order_form_with_prefilled_price", return_value=(BUY_SUBMIT, 100000)),
            patch("mofid.auto_order_ui_executor.fill_offline_quantity_without_price_change", return_value=BUY_SUBMIT),
            patch("mofid.auto_order_ui_executor.read_active_offline_order_rows", side_effect=read_orders),
        ):
            result = execute_offline_buy_once(
                page, object(), "token", plan(), limits(), [], authority(),
                begin_submission=lambda i, k, p: events.append(("begin", i, k, p)) or True,
                pre_submit_revalidate=lambda _plan: True,
                record_result=lambda i, s, r, *extra: events.append((s, r, *extra)),
                sleeper=lambda _seconds: None,
            )
        self.assertEqual("ACKNOWLEDGED", result.status)
        self.assertEqual("draft-new-1", result.broker_draft_id)
        self.assertEqual(1, page.button.clicked)
        self.assertEqual("begin", events[0][0])
        self.assertEqual("ACKNOWLEDGED", events[-1][0])
        self.assertEqual("draft-new-1", events[-1][2])
        self.assertFalse(result.retry_allowed)


    def test_scoped_one_shot_authority_works_while_global_kill_switch_stays_active(self):
        page = FakePage()
        events = []
        def read_orders(_ctx, _token):
            return [{
                "draft_id": "draft-scoped-1",
                "symbol_isin": "IRO3AYAR0001",
                "side": "0",
                "price": 100000,
                "volume": 2,
                "draft_state": "ACTIVE",
            }]
        scoped = ExecutionAuthority(
            live_submission_enabled=False,
            global_kill_switch_active=True,
            active_profile_matches=False,
            broker_session_verified=True,
            order_route_verified=True,
            one_shot_order_authorized=True,
        )
        with (
            patch("mofid.auto_order_ui_executor.open_offline_order_form_with_prefilled_price", return_value=(BUY_SUBMIT, 100000)),
            patch("mofid.auto_order_ui_executor.fill_offline_quantity_without_price_change", return_value=BUY_SUBMIT),
            patch("mofid.auto_order_ui_executor.read_active_offline_order_rows", side_effect=read_orders),
        ):
            result = execute_offline_buy_once(
                page, object(), "token", plan(), limits(), [], scoped,
                begin_submission=lambda *args: events.append(("begin", args)) or True,
                pre_submit_revalidate=lambda _plan: True,
                record_result=lambda *args: events.append(("result", args)),
                sleeper=lambda _seconds: None,
            )
        self.assertEqual("ACKNOWLEDGED", result.status)
        self.assertEqual(1, page.button.clicked)
        self.assertFalse(result.retry_allowed)

    def test_one_shot_flag_cannot_bypass_global_switch_or_broker_checks(self):
        for changes in (
            {"global_kill_switch_active": False},
            {"live_submission_enabled": True},
            {"broker_session_verified": False},
            {"order_route_verified": False},
        ):
            page = FakePage()
            base = {
                "live_submission_enabled": False,
                "global_kill_switch_active": True,
                "active_profile_matches": False,
                "broker_session_verified": True,
                "order_route_verified": True,
                "one_shot_order_authorized": True,
            }
            base.update(changes)
            blocked = ExecutionAuthority(**base)
            result = execute_offline_buy_once(
                page, object(), "token", plan(), limits(), [], blocked,
                begin_submission=lambda *_: True,
                pre_submit_revalidate=lambda _plan: True,
                record_result=lambda *_: None,
            )
            self.assertEqual("BLOCKED", result.status)
            self.assertEqual(0, page.button.clicked)

    def test_authority_failure_never_clicks(self):
        page = FakePage()
        blocked = ExecutionAuthority(
            live_submission_enabled=False,
            global_kill_switch_active=False,
            active_profile_matches=True,
            broker_session_verified=True,
            order_route_verified=True,
        )
        with (
            patch("mofid.auto_order_ui_executor.open_offline_order_form_with_prefilled_price") as open_form,
            patch("mofid.auto_order_ui_executor.fill_offline_quantity_without_price_change") as fill,
        ):
            result = execute_offline_buy_once(
                page, object(), "token", plan(), limits(), [], blocked,
                begin_submission=lambda *_: True,
                pre_submit_revalidate=lambda _plan: True,
                record_result=lambda *_: None,
            )
        self.assertEqual("BLOCKED", result.status)
        self.assertEqual(0, page.button.clicked)
        open_form.assert_not_called()
        fill.assert_not_called()

    def test_idempotent_reservation_rejected_never_clicks(self):
        page = FakePage()
        with (
            patch("mofid.auto_order_ui_executor.open_offline_order_form_with_prefilled_price", return_value=(BUY_SUBMIT, 100000)),
            patch("mofid.auto_order_ui_executor.fill_offline_quantity_without_price_change", return_value=BUY_SUBMIT),
        ):
            result = execute_offline_buy_once(
                page, object(), "token", plan(), limits(), [], authority(),
                begin_submission=lambda *_: False,
                pre_submit_revalidate=lambda _plan: True,
                record_result=lambda *_: None,
            )
        self.assertEqual("BLOCKED", result.status)
        self.assertEqual(0, page.button.clicked)

    def test_ambiguous_reconciliation_is_unknown_and_never_retried(self):
        page = FakePage()
        read_count = {"n": 0}
        def read_orders(_ctx, _token):
            read_count["n"] += 1
            return []
        events = []
        with (
            patch("mofid.auto_order_ui_executor.open_offline_order_form_with_prefilled_price", return_value=(BUY_SUBMIT, 100000)),
            patch("mofid.auto_order_ui_executor.fill_offline_quantity_without_price_change", return_value=BUY_SUBMIT),
            patch("mofid.auto_order_ui_executor.read_active_offline_order_rows", side_effect=read_orders),
        ):
            result = execute_offline_buy_once(
                page, object(), "token", plan(), limits(), [], authority(),
                begin_submission=lambda *_: True,
                pre_submit_revalidate=lambda _plan: True,
                record_result=lambda i, s, r, *extra: events.append((s, r, *extra)),
                reconcile_attempts=3,
                sleeper=lambda _seconds: None,
            )
        self.assertEqual("UNKNOWN", result.status)
        self.assertFalse(result.retry_allowed)
        self.assertEqual(1, page.button.clicked)
        self.assertEqual(3, read_count["n"])
        self.assertEqual("UNKNOWN", events[-1][0])

    def test_pre_submit_revalidation_failure_never_reserves_or_clicks(self):
        page = FakePage()
        began = []
        with (
            patch("mofid.auto_order_ui_executor.open_offline_order_form_with_prefilled_price", return_value=(BUY_SUBMIT, 100000)),
            patch("mofid.auto_order_ui_executor.fill_offline_quantity_without_price_change", return_value=BUY_SUBMIT),
        ):
            result = execute_offline_buy_once(
                page, object(), "token", plan(), limits(), [], authority(),
                begin_submission=lambda *args: began.append(args) or True,
                pre_submit_revalidate=lambda _plan: False,
                record_result=lambda *_: None,
            )
        self.assertEqual("BLOCKED", result.status)
        self.assertEqual("PRE_SUBMIT_REVALIDATION_REJECTED", result.reason_code)
        self.assertEqual(0, page.button.clicked)
        self.assertEqual([], began)

    def test_existing_same_symbol_buy_blocks_before_reservation(self):
        page = FakePage()
        began = []
        baseline = [{
            "draft_id": "draft-old-1",
            "symbol_isin": "IRO3AYAR0001",
            "side": "0",
            "price": 100000,
            "volume": 2,
        }]
        result = execute_offline_buy_once(
            page, object(), "token", plan(), limits(), baseline, authority(),
            begin_submission=lambda *args: began.append(args) or True,
            pre_submit_revalidate=lambda _plan: True,
            record_result=lambda *_: None,
        )
        self.assertEqual("BLOCKED", result.status)
        self.assertEqual(0, page.button.clicked)
        self.assertEqual([], began)


if __name__ == "__main__":
    unittest.main()
