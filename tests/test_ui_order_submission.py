import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from mofid.autonomous_policy import AutonomousReleaseContext
from mofid.order_execution import OrderDecision, OrderDraft, OrderSubmissionUncertain
from mofid.order_form_probe import BUY_SUBMIT, SELL_SUBMIT
from mofid.ui_order_submission import submit_ui_order_once


def draft(**overrides):
    values = dict(
        side="BUY", isin="IR0TEST00001", symbol_name="نمونه",
        asset_class="equity", price=10000, stop_price=9500,
        commission_rate=0.0037, low_allowed_price=9000,
        high_allowed_price=11000, min_quantity=1, max_quantity=100000,
        requested_quantity=100, is_active=True,
    )
    values.update(overrides)
    return OrderDraft(**values)


def decision():
    return OrderDecision(True, "BUY_RISK_GATES_PASSED", 100, 1000000, 50000)


def release(**overrides):
    now = datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)
    values = dict(
        mode="live", channel="online", now=now,
        intent_expires_at=now + timedelta(minutes=2),
        quote_age_seconds=2, max_quote_age_seconds=20,
        account_state_verified=True, route_authorized=True,
        algorithm_permission_confirmed=True, ui_adapter_verified=True,
        reconciliation_verified=True, kill_switch_active=False,
        idempotency_key="test-001",
    )
    values.update(overrides)
    return AutonomousReleaseContext(**values)


class Locator:
    def __init__(self, page, selector):
        self.page, self.selector = page, selector
    @property
    def first(self): return self
    def nth(self, index): return self
    def count(self): return 1
    def is_visible(self): return True
    def is_enabled(self): return True
    def click(self, timeout=None): self.page.clicks.append(self.selector)
    def wait_for(self, state=None, timeout=None): pass
    def fill(self, value): self.page.values[self.selector] = str(value)
    def input_value(self): return self.page.values.get(self.selector, "")
    def get_attribute(self, name):
        if self.selector == '[data-cy^="search-item-name-"]' and name == "data-cy":
            return "search-item-name-نمونه"
        return None
    def inner_text(self, timeout=None): return "نمونه"


class Page:
    url = "https://d.easytrader.ir/"
    def __init__(self): self.clicks=[]; self.values={}
    def locator(self, selector): return Locator(self, selector)
    def wait_for_timeout(self, ms): pass


CATALOGUE = [{"name":"نمونه","isin":"IR0TEST00001","isActive":True}]
BASE = {
    "status":"ORDER_BOOK_READY",
    "rows":[{
        "order_id":"new-1", "symbol":"نمونه", "isin":"IR0TEST00001",
        "side":"BUY", "quantity":100, "price":10000, "state":"OPEN",
    }],
}


def submit(page, d=None, dec=None, rel=None, **kwargs):
    return submit_ui_order_once(
        page, d or draft(), dec or decision(), rel or release(),
        read_open_orders=kwargs.pop("read_open_orders", lambda: []),
        read_offline_orders=kwargs.pop("read_offline_orders", lambda: []),
        pre_submit_revalidate=kwargs.pop("pre_submit_revalidate", lambda draft, decision: True),
        catalogue=CATALOGUE,
        reconcile=kwargs.pop("reconcile", lambda p, c: BASE),
        now=kwargs.pop("now", release().now),
        **kwargs,
    )


class UiOrderSubmissionTests(unittest.TestCase):
    def setUp(self):
        self.switches = patch.dict(os.environ, {
            "MOFID_LIVE_ORDERS_ENABLED": "true",
            "MOFID_KILL_SWITCH_ACTIVE": "false",
        })
        self.switches.start()

    def tearDown(self):
        self.switches.stop()

    def test_submits_once_and_requires_new_matching_broker_order(self):
        page=Page()
        result=submit(page)
        self.assertEqual(result.status,"BROKER_ORDER_VISIBLE")
        self.assertEqual(result.broker_order_id,"new-1")
        self.assertEqual(page.clicks.count(BUY_SUBMIT),1)

    def test_live_submit_switch_is_off_by_default(self):
        page=Page()
        with patch.dict(os.environ, {"MOFID_LIVE_ORDERS_ENABLED":"false"}):
            result=submit(page)
        self.assertEqual(result.status,"BLOCKED")
        self.assertEqual(result.reason,"LIVE_SUBMIT_SWITCH_OFF_OR_KILL_SWITCH_ON")
        self.assertNotIn(BUY_SUBMIT,page.clicks)

    def test_kill_switch_blocks_live_submit(self):
        page=Page()
        with patch.dict(os.environ, {"MOFID_KILL_SWITCH_ACTIVE":"true"}):
            result=submit(page)
        self.assertEqual(result.status,"BLOCKED")
        self.assertNotIn(BUY_SUBMIT,page.clicks)

    def test_release_gate_blocks_before_submit(self):
        page=Page()
        result=submit(page,rel=release(route_authorized=False))
        self.assertEqual(result.status,"BLOCKED")
        self.assertNotIn(BUY_SUBMIT,page.clicks)

    def test_existing_open_order_for_same_symbol_blocks_any_side(self):
        page=Page()
        open_order={"orderId":"old-1","symbolIsin":"IR0TEST00001","side":1,"state":6}
        result=submit(page,read_open_orders=lambda:[open_order])
        self.assertEqual(result.reason,"EXISTING_OR_UNKNOWN_ONLINE_OR_OFFLINE_ORDER_FOR_SYMBOL")
        self.assertNotIn(BUY_SUBMIT,page.clicks)

    def test_unknown_order_state_for_same_symbol_blocks(self):
        page=Page()
        open_order={"orderId":"old-1","symbolIsin":"IR0TEST00001","side":1,"state":"unrecognised"}
        result=submit(page,read_open_orders=lambda:[open_order])
        self.assertEqual(result.reason,"EXISTING_OR_UNKNOWN_ONLINE_OR_OFFLINE_ORDER_FOR_SYMBOL")
        self.assertNotIn(BUY_SUBMIT,page.clicks)

    def test_order_book_change_during_form_preparation_blocks(self):
        page=Page()
        snapshots=iter([[],[{"orderId":"newer","symbolIsin":"IR0OTHER00001","side":0,"state":6}]])
        result=submit(page,read_open_orders=lambda:next(snapshots))
        self.assertEqual(result.reason,"ORDER_BOOK_CHANGED_DURING_FORM_PREPARATION")
        self.assertNotIn(BUY_SUBMIT,page.clicks)

    def test_active_offline_order_for_same_isin_blocks_online_submit(self):
        page=Page()
        offline=[{
            "draft_id":"draft-1","symbol_isin":"IR0TEST00001",
            "side":"0","state":"9","volume":91,"price":10000,
        }]
        result=submit(page,read_offline_orders=lambda:offline)
        self.assertEqual(
            result.reason,
            "EXISTING_OR_UNKNOWN_ONLINE_OR_OFFLINE_ORDER_FOR_SYMBOL",
        )
        self.assertNotIn(BUY_SUBMIT,page.clicks)

    def test_malformed_offline_order_list_blocks_online_submit(self):
        page=Page()
        result=submit(page,read_offline_orders=lambda:[{"draft_id":"draft-2","side":"0"}])
        self.assertEqual(
            result.reason,
            "EXISTING_OR_UNKNOWN_ONLINE_OR_OFFLINE_ORDER_FOR_SYMBOL",
        )
        self.assertNotIn(BUY_SUBMIT,page.clicks)

    def test_offline_order_change_during_form_preparation_blocks(self):
        page=Page()
        snapshots=iter([[],[{
            "draft_id":"draft-3","symbol_isin":"IR0OTHER00001",
            "side":"0","state":"9",
        }]])
        result=submit(page,read_offline_orders=lambda:next(snapshots))
        self.assertEqual(result.reason,"ORDER_BOOK_CHANGED_DURING_FORM_PREPARATION")
        self.assertNotIn(BUY_SUBMIT,page.clicks)

    def test_missing_offline_order_snapshot_callback_blocks(self):
        page=Page()
        result=submit(page,read_offline_orders=None)
        self.assertEqual(
            result.reason,
            "ONLINE_OFFLINE_ORDER_AND_ACCOUNT_REVALIDATION_REQUIRED",
        )
        self.assertNotIn(BUY_SUBMIT,page.clicks)

    def test_pre_submit_quote_and_account_revalidation_is_mandatory(self):
        page=Page()
        result=submit(page,pre_submit_revalidate=lambda draft, decision:False)
        self.assertEqual(result.reason,"LIVE_MARKET_OR_ACCOUNT_REVALIDATION_FAILED")
        self.assertNotIn(BUY_SUBMIT,page.clicks)

    def test_stale_quote_blocks_after_form_preparation(self):
        page=Page()
        rel=release(quote_age_seconds=18,max_quote_age_seconds=20)
        result=submit(page,rel=rel,now=rel.now+timedelta(seconds=5))
        self.assertEqual(result.reason,"STALE_MARKET_DATA")
        self.assertNotIn(BUY_SUBMIT,page.clicks)

    def test_expired_intent_blocks_after_form_preparation(self):
        page=Page()
        rel=release(intent_expires_at=release().now+timedelta(seconds=2))
        result=submit(page,rel=rel,now=rel.now+timedelta(seconds=3))
        self.assertEqual(result.reason,"ORDER_INTENT_EXPIRED")
        self.assertNotIn(BUY_SUBMIT,page.clicks)

    def test_missing_order_snapshot_callback_blocks(self):
        page=Page()
        result=submit_ui_order_once(
            page,draft(),decision(),release(),
            read_open_orders=None,
            pre_submit_revalidate=lambda d,x: True,
            catalogue=CATALOGUE,reconcile=lambda p,c:BASE,now=release().now,
        )
        self.assertEqual(result.reason,"ONLINE_OFFLINE_ORDER_AND_ACCOUNT_REVALIDATION_REQUIRED")
        self.assertNotIn(BUY_SUBMIT,page.clicks)

    def test_unmatched_order_after_click_is_uncertain_not_retried(self):
        page=Page()
        with self.assertRaises(OrderSubmissionUncertain):
            submit(
                page,
                read_open_orders=lambda:[],
                reconcile=lambda p,c:{"status":"ORDER_BOOK_READY","rows":[]},
            )
        self.assertEqual(page.clicks.count(BUY_SUBMIT),1)

    def test_sell_orders_use_sell_submit_control(self):
        page=Page()
        sell = draft(side="SELL",stop_price=None,available_holding_quantity=100)
        sell_decision = OrderDecision(True,"SELL_EXIT_ALLOWED",100,1000000,0)
        sell_base = {
            "status":"ORDER_BOOK_READY",
            "rows":[{
                "order_id":"new-sell-1","symbol":"نمونه","isin":"IR0TEST00001",
                "side":"SELL","quantity":100,"price":10000,"state":"OPEN",
            }],
        }
        result=submit(
            page,d=sell,dec=sell_decision,
            reconcile=lambda p,c:sell_base,
        )
        self.assertEqual(result.status,"BROKER_ORDER_VISIBLE")
        self.assertEqual(page.clicks.count(SELL_SUBMIT),1)
        self.assertNotIn(BUY_SUBMIT,page.clicks)


if __name__ == "__main__":
    unittest.main()
