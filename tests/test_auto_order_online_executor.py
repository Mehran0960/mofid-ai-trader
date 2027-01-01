import unittest
from types import SimpleNamespace
from unittest.mock import patch

from mofid.auto_order_online_executor import (
    OnlineExecutionAuthority,
    execute_online_order_once,
)
from mofid.order_form_probe import BUY_SUBMIT, PRICE_INPUT, QUANTITY_INPUT, FORM_SYMBOL, SELL_SUBMIT


class FakeElement:
    def __init__(self, value="", label="", css="active"):
        self.value = str(value)
        self.label = label
        self.css = css
        self.first = self
        self.clicked = 0
        self.fill_calls = 0

    def count(self): return 1
    def is_visible(self): return True
    def is_enabled(self): return True
    def inner_text(self, **kwargs): return self.label
    def get_attribute(self, name): return self.css if name == "class" else None
    def input_value(self): return self.value
    def fill(self, value):
        self.fill_calls += 1
        self.value = str(value)
    def click(self, **kwargs): self.clicked += 1


class FakeTabs:
    def __init__(self, tab):
        self.tab = tab
        self.first = tab
    def count(self): return 1
    def nth(self, _index): return self.tab


class FakeOnlinePage:
    url = "https://d.easytrader.ir/"

    def __init__(self, side="BUY"):
        self.button = FakeElement()
        self.tab = FakeElement(label="عادی", css="active")
        self.price = FakeElement(value="100000")
        self.quantity = FakeElement(value="2")
        self.symbol = FakeElement(label="عیار")
        self.side = side

    def locator(self, selector):
        if selector == BUY_SUBMIT and self.side == "BUY":
            return self.button
        if selector == SELL_SUBMIT and self.side == "SELL":
            return self.button
        if selector == f"button.order-form-{self.side.lower()}-tab":
            return FakeTabs(self.tab)
        if selector == PRICE_INPUT: return self.price
        if selector == QUANTITY_INPUT: return self.quantity
        if selector == FORM_SYMBOL: return self.symbol
        return FakeElement()


def plan(side="BUY", price_policy=None):
    return SimpleNamespace(
        status="PREPARED_NOT_SUBMITTED", channel="online", side=side,
        price_policy=price_policy,
        intent_id="intent_00000001", idempotency_key="a" * 64,
        profile_id="gold_rules_01", profile_version=1,
        isin="IRO3AYAR0001", symbol="عیار", price_rial=100000, quantity=2,
    )


def authority():
    return OnlineExecutionAuthority(True, False, True, True, True)


def limits():
    return {
        "instrument_active": True, "asset_class": "gold_fund", "commission_rate": 0.001,
        "low_allowed_price": 90000, "high_allowed_price": 110000, "price_tick_size": 100,
        "min_quantity": 1, "max_quantity": 100, "sellable_quantity": 5,
        "open_sell_quantity": 0,
        "minimum_partial_sell_order_value_rial": 5_000_000,
    }


def baseline(rows=None):
    return {"status": "ORDER_BOOK_READY", "unknown_count": 0, "rows": rows or []}


def new_order(side="BUY", order_id="online-order-123"):
    return {
        "order_id": order_id, "isin": "IRO3AYAR0001", "side": side,
        "state": "OPEN", "price": 100000, "quantity": 2,
    }


class AutoOrderOnlineExecutorTests(unittest.TestCase):
    def test_one_click_and_exact_broker_reconciliation(self):
        page, events = FakeOnlinePage(), []
        with (
            patch("mofid.auto_order_online_executor.prepare_ui_order", return_value=SimpleNamespace(submitted=False)),
            patch("mofid.auto_order_online_executor.inspect_visible_order_book", return_value=baseline([new_order()])),
        ):
            result = execute_online_order_once(
                page, plan(), limits(), baseline(), [], authority(),
                begin_submission=lambda i, k, p: events.append(("begin", i, k)) or True,
                pre_submit_revalidate=lambda _plan: True,
                record_result=lambda i, s, r, *extra: events.append((s, r, *extra)),
                sleeper=lambda _seconds: None,
            )
        self.assertEqual("ACKNOWLEDGED", result.status)
        self.assertEqual("online-order-123", result.broker_order_id)
        self.assertEqual(1, page.button.clicked)
        self.assertEqual("ACKNOWLEDGED", events[-1][0])
        self.assertEqual("online-order-123", events[-1][2])
        self.assertFalse(result.retry_allowed)


    def test_scoped_one_shot_authority_works_with_global_kill_still_active(self):
        page = FakeOnlinePage()
        scoped = OnlineExecutionAuthority(
            live_submission_enabled=False,
            global_kill_switch_active=True,
            active_profile_matches=False,
            broker_session_verified=True,
            order_route_verified=True,
            one_shot_order_authorized=True,
        )
        with (
            patch("mofid.auto_order_online_executor.prepare_ui_order", return_value=SimpleNamespace(submitted=False)),
            patch("mofid.auto_order_online_executor.inspect_visible_order_book", return_value=baseline([new_order()])),
        ):
            result = execute_online_order_once(
                page, plan(), limits(), baseline(), [], scoped,
                begin_submission=lambda *_: True,
                pre_submit_revalidate=lambda _plan: True,
                record_result=lambda *_: None,
                sleeper=lambda _seconds: None,
            )
        self.assertEqual("ACKNOWLEDGED", result.status)
        self.assertEqual(1, page.button.clicked)


    def test_broker_prefilled_price_is_not_overwritten_by_online_executor(self):
        page = FakeOnlinePage()
        with (
            patch("mofid.auto_order_online_executor.prepare_ui_order", return_value=SimpleNamespace(submitted=False)) as prepare,
            patch("mofid.auto_order_online_executor.inspect_visible_order_book", return_value=baseline([new_order()])),
        ):
            result = execute_online_order_once(
                page, plan(price_policy="broker_prefilled"), limits(),
                baseline(), [], authority(),
                begin_submission=lambda *_: True,
                pre_submit_revalidate=lambda _plan: True,
                record_result=lambda *_: None,
                sleeper=lambda _seconds: None,
            )
        self.assertEqual("ACKNOWLEDGED", result.status)
        self.assertTrue(prepare.call_args.kwargs["preserve_prefilled_price"])
        self.assertEqual(0, page.price.fill_calls)
        self.assertEqual(1, page.quantity.fill_calls)

    def test_online_sell_is_supported_and_uses_sell_button(self):
        page = FakeOnlinePage("SELL")
        with (
            patch("mofid.auto_order_online_executor.prepare_ui_order", return_value=SimpleNamespace(submitted=False)),
            patch("mofid.auto_order_online_executor.inspect_visible_order_book", return_value=baseline([new_order("SELL","sell-1")])),
        ):
            result = execute_online_order_once(
                page, plan("SELL"), dict(limits(), sellable_quantity=2), baseline(), [], authority(),
                begin_submission=lambda *_: True,
                pre_submit_revalidate=lambda _plan: True,
                record_result=lambda *_: None,
                sleeper=lambda _seconds: None,
            )
        self.assertEqual("ACKNOWLEDGED", result.status)
        self.assertEqual(1, page.button.clicked)

    def test_partial_sell_below_500k_minimum_is_blocked(self):
        page = FakeOnlinePage("SELL")
        with patch("mofid.auto_order_online_executor.prepare_ui_order") as prepare:
            result = execute_online_order_once(
                page, plan("SELL"), dict(limits(), sellable_quantity=5),
                baseline(), [], authority(),
                begin_submission=lambda *_: True,
                pre_submit_revalidate=lambda _plan: True,
                record_result=lambda *_: None,
            )
        self.assertEqual("BLOCKED", result.status)
        self.assertEqual(
            "PARTIAL_SELL_BELOW_MINIMUM_FULL_EXIT_REQUIRED",
            result.reason_code,
        )
        self.assertEqual(0, page.button.clicked)
        prepare.assert_not_called()

    def test_insufficient_sellable_holding_blocks_before_form(self):
        page = FakeOnlinePage("SELL")
        broker = dict(limits(), sellable_quantity=1)
        with patch("mofid.auto_order_online_executor.prepare_ui_order") as prepare:
            result = execute_online_order_once(
                page, plan("SELL"), broker, baseline(), [], authority(),
                begin_submission=lambda *_: True,
                pre_submit_revalidate=lambda _plan: True,
                record_result=lambda *_: None,
            )
        self.assertEqual("BLOCKED", result.status)
        self.assertEqual("SELLABLE_HOLDING_AFTER_OPEN_SELLS_INSUFFICIENT", result.reason_code)
        self.assertEqual(0, page.button.clicked)
        prepare.assert_not_called()

    def test_pre_submit_revalidation_failure_never_clicks(self):
        page, reserved = FakeOnlinePage(), []
        with patch(
            "mofid.auto_order_online_executor.prepare_ui_order",
            return_value=SimpleNamespace(submitted=False),
        ):
            result = execute_online_order_once(
                page, plan(), limits(), baseline(), [], authority(),
                begin_submission=lambda *args: reserved.append(args) or True,
                pre_submit_revalidate=lambda _plan: False,
                record_result=lambda *_: None,
            )
        self.assertEqual("BLOCKED", result.status)
        self.assertEqual("PRE_SUBMIT_REVALIDATION_REJECTED", result.reason_code)
        self.assertEqual(0, page.button.clicked)
        self.assertEqual([], reserved)

    def test_existing_open_same_symbol_order_blocks_before_form(self):
        report = baseline([new_order(order_id="existing-1")])
        page = FakeOnlinePage()
        with patch("mofid.auto_order_online_executor.prepare_ui_order") as prepare:
            result = execute_online_order_once(
                page, plan(), limits(), report, [], authority(),
                begin_submission=lambda *_: True,
                pre_submit_revalidate=lambda _plan: True,
                record_result=lambda *_: None,
            )
        self.assertEqual("BLOCKED", result.status)
        self.assertEqual("ACTIVE_ONLINE_ORDER_ALREADY_EXISTS_FOR_ISIN", result.reason_code)
        self.assertEqual(0, page.button.clicked)
        prepare.assert_not_called()


if __name__ == "__main__":
    unittest.main()
