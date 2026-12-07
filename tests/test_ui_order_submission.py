import unittest
from datetime import datetime, timedelta, timezone

from mofid.autonomous_policy import AutonomousReleaseContext
from mofid.order_execution import OrderDecision, OrderDraft, OrderSubmissionUncertain
from mofid.order_form_probe import BUY_SUBMIT
from mofid.ui_order_submission import submit_ui_order_once


def draft():
    return OrderDraft(
        side="BUY", isin="IR0TEST00001", symbol_name="نمونه",
        asset_class="equity", price=10000, stop_price=9500,
        commission_rate=0.0037, low_allowed_price=9000,
        high_allowed_price=11000, min_quantity=1, max_quantity=100000,
        requested_quantity=100, is_active=True,
    )


def decision():
    return OrderDecision(True, "BUY_RISK_GATES_PASSED", 100, 1000000, 50000)


def release(**overrides):
    now = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)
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


class UiOrderSubmissionTests(unittest.TestCase):
    def test_submits_once_and_requires_new_matching_broker_order(self):
        page=Page()
        result=submit_ui_order_once(
            page,draft(),decision(),release(),before_order_ids=["old-1"],
            catalogue=CATALOGUE,reconcile=lambda p,c: BASE,
        )
        self.assertEqual(result.status,"BROKER_ORDER_VISIBLE")
        self.assertEqual(result.broker_order_id,"new-1")
        self.assertEqual(page.clicks.count(BUY_SUBMIT),1)

    def test_release_gate_blocks_before_submit(self):
        page=Page()
        result=submit_ui_order_once(
            page,draft(),decision(),release(route_authorized=False),
            before_order_ids=["old-1"],catalogue=CATALOGUE,
            reconcile=lambda p,c: BASE,
        )
        self.assertEqual(result.status,"BLOCKED")
        self.assertNotIn(BUY_SUBMIT,page.clicks)

    def test_missing_baseline_blocks_submit(self):
        page=Page()
        result=submit_ui_order_once(
            page,draft(),decision(),release(),before_order_ids=[],
            catalogue=CATALOGUE,reconcile=lambda p,c: BASE,
        )
        self.assertEqual(result.reason,"FRESH_PRE_SUBMIT_ORDER_ID_SNAPSHOT_REQUIRED")
        self.assertNotIn(BUY_SUBMIT,page.clicks)

    def test_unmatched_order_after_click_is_uncertain_not_retried(self):
        page=Page()
        with self.assertRaises(OrderSubmissionUncertain):
            submit_ui_order_once(
                page,draft(),decision(),release(),before_order_ids=["new-1"],
                catalogue=CATALOGUE,reconcile=lambda p,c: BASE,
            )
        self.assertEqual(page.clicks.count(BUY_SUBMIT),1)

    def test_offline_channel_is_not_misrouted_to_online_ticket(self):
        page=Page()
        result=submit_ui_order_once(
            page,draft(),decision(),release(channel="offline"),
            before_order_ids=["old-1"],catalogue=CATALOGUE,
            reconcile=lambda p,c: BASE,
        )
        self.assertEqual(result.reason,"LIVE_ONLINE_CHANNEL_REQUIRED")
        self.assertNotIn(BUY_SUBMIT,page.clicks)


if __name__ == "__main__":
    unittest.main()
