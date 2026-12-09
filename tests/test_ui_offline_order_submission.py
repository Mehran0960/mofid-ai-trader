import unittest
from datetime import datetime, timedelta, timezone

from mofid.autonomous_policy import AutonomousReleaseContext
from mofid.order_execution import OrderDecision, OrderDraft, OrderSubmissionUncertain
from mofid.order_form_probe import BUY_SUBMIT
from mofid.ui_offline_order_submission import submit_offline_order_once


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


def decision(**overrides):
    values = dict(allowed=True, reason="BUY_RISK_GATES_PASSED", quantity=100,
                  notional_rial=1000000, max_loss_rial=50000)
    values.update(overrides)
    return OrderDecision(**values)


def release(**overrides):
    now = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)
    values = dict(
        mode="live", channel="offline", now=now,
        intent_expires_at=now + timedelta(minutes=2),
        quote_age_seconds=2, max_quote_age_seconds=20,
        account_state_verified=True, route_authorized=True,
        algorithm_permission_confirmed=True, ui_adapter_verified=True,
        reconciliation_verified=True, kill_switch_active=False,
        idempotency_key="offline-test-001",
        offline_cancel_adapter_verified=True,
        preopen_revalidation_verified=True,
    )
    values.update(overrides)
    return AutonomousReleaseContext(**values)


class Locator:
    def __init__(self, page, selector):
        self.page, self.selector = page, selector
        self.index = 0

    @property
    def first(self):
        return self

    def nth(self, index):
        item = Locator(self.page, self.selector)
        item.index = index
        return item

    def count(self):
        return 1

    def is_visible(self):
        if self.selector == self.page.offline_selector:
            return self.page.offline_tab_visible
        return True

    def is_enabled(self):
        return True

    def wait_for(self, state=None, timeout=None):
        return None

    def inner_text(self, timeout=None):
        if self.selector == self.page.offline_selector:
            return "آفلاین"
        if self.selector.startswith('[data-cy^="search-item-name-"]'):
            return "نمونه"
        if self.selector == '[data-cy="order-form-header-symbol-name"]':
            return "نمونه"
        return ""

    def get_attribute(self, name):
        if self.selector.startswith('[data-cy^="search-item-name-"]') and name == "data-cy":
            return "search-item-name-نمونه"
        if self.selector == self.page.offline_selector:
            if name == "type":
                return "button"
            if name == "class":
                return (
                    "order-form-buy-tab tab-button active"
                    if self.page.offline_active else "order-form-buy-tab tab-button"
                )
        return None

    def click(self, timeout=None):
        self.page.events.append(("click", self.selector))
        if self.selector == self.page.offline_selector:
            self.page.offline_active = True

    def fill(self, value):
        self.page.events.append(("fill", self.selector, str(value)))
        self.page.values[self.selector] = str(value)

    def input_value(self):
        return self.page.values.get(self.selector, "")


class Page:
    def __init__(self, *, has_offline_tab=True):
        self.url = "https://d.easytrader.ir/"
        self.events = []
        self.values = {}
        self.offline_active = False
        self.offline_tab_visible = has_offline_tab
        self.offline_selector = "button.order-form-buy-tab"

    def locator(self, selector):
        if selector == "button.order-form-buy-tab":
            return Tabs(self)
        return Locator(self, selector)

    def wait_for_timeout(self, ms):
        self.events.append(("wait", ms))


class Tabs:
    def __init__(self, page):
        self.page = page
        self.first = self

    def count(self):
        return 1

    def nth(self, index):
        return self

    def is_visible(self):
        return self.page.offline_tab_visible

    def inner_text(self, timeout=None):
        return "آفلاین"

    def get_attribute(self, name):
        if name == "type":
            return "button"
        if name == "class":
            return (
                "order-form-buy-tab tab-button active"
                if self.page.offline_active else "order-form-buy-tab tab-button"
            )
        return None

    def click(self, timeout=None):
        self.page.events.append(("click", self.page.offline_selector))
        self.page.offline_active = True


MATCH = {
    "draft_id": "new-2", "symbol_isin": "IR0TEST00001", "side": "0",
    "volume": 100, "price": 10000, "state": "9",
}


class OfflineOrderSubmissionTests(unittest.TestCase):
    def test_submits_once_only_after_offline_mode_is_active_and_verifies_new_draft(self):
        page = Page()
        result = submit_offline_order_once(
            page, draft(), decision(), release(), before_draft_ids=["old-1"],
            reconcile=lambda p: {"status": "OFFLINE_ORDER_LIST_READY", "rows": [MATCH]},
        )
        self.assertEqual(result.status, "BROKER_OFFLINE_ORDER_VISIBLE")
        self.assertEqual(result.draft_id, "new-2")
        self.assertEqual(page.events.count(("click", BUY_SUBMIT)), 1)
        offline_click = page.events.index(("click", page.offline_selector))
        price_fill = next(i for i, event in enumerate(page.events)
                          if event[0] == "fill" and event[1] == 'input[data-cy="order-form-input-price"]')
        self.assertLess(offline_click, price_fill)

    def test_online_channel_is_blocked_before_any_click(self):
        page = Page()
        result = submit_offline_order_once(
            page, draft(), decision(), release(channel="online"),
            before_draft_ids=["old-1"],
            reconcile=lambda p: {"status": "OFFLINE_ORDER_LIST_READY", "rows": [MATCH]},
        )
        self.assertEqual(result.reason, "LIVE_OFFLINE_CHANNEL_REQUIRED")
        self.assertEqual(page.events, [])

    def test_missing_preopen_cancel_or_revalidation_proof_blocks_before_click(self):
        for field in ("offline_cancel_adapter_verified", "preopen_revalidation_verified"):
            page = Page()
            result = submit_offline_order_once(
                page, draft(), decision(), release(**{field: False}),
                before_draft_ids=["old-1"],
                reconcile=lambda p: {"status": "OFFLINE_ORDER_LIST_READY", "rows": [MATCH]},
            )
            self.assertEqual(result.status, "BLOCKED")
            expected = (
                "OFFLINE_CANCEL_ADAPTER_NOT_VERIFIED"
                if field == "offline_cancel_adapter_verified"
                else "PREOPEN_REVALIDATION_NOT_VERIFIED"
            )
            self.assertIn(expected, result.reason)
            self.assertEqual(page.events, [])

    def test_missing_baseline_blocks_submit(self):
        page = Page()
        result = submit_offline_order_once(
            page, draft(), decision(), release(), before_draft_ids=[],
            reconcile=lambda p: {"status": "OFFLINE_ORDER_LIST_READY", "rows": [MATCH]},
        )
        self.assertEqual(result.reason, "FRESH_OFFLINE_DRAFT_ID_SNAPSHOT_REQUIRED")
        self.assertEqual(page.events, [])

    def test_missing_offline_tab_blocks_without_clicking_submit(self):
        page = Page(has_offline_tab=False)
        result = submit_offline_order_once(
            page, draft(), decision(), release(), before_draft_ids=["old-1"],
            reconcile=lambda p: {"status": "OFFLINE_ORDER_LIST_READY", "rows": [MATCH]},
        )
        self.assertEqual(result.reason, "OFFLINE_TAB_NOT_FOUND")
        self.assertNotIn(("click", BUY_SUBMIT), page.events)

    def test_price_or_quantity_outside_catalogue_limits_blocks(self):
        page = Page()
        result = submit_offline_order_once(
            page, draft(price=12000), decision(), release(), before_draft_ids=["old-1"],
            reconcile=lambda p: {"status": "OFFLINE_ORDER_LIST_READY", "rows": [MATCH]},
        )
        self.assertEqual(result.reason, "PRICE_OUTSIDE_BROKER_LIMITS")
        self.assertEqual(page.events, [])

        page = Page()
        result = submit_offline_order_once(
            page, draft(), decision(quantity=100001), release(), before_draft_ids=["old-1"],
            reconcile=lambda p: {"status": "OFFLINE_ORDER_LIST_READY", "rows": [MATCH]},
        )
        self.assertEqual(result.reason, "QUANTITY_OUTSIDE_BROKER_LIMITS")
        self.assertEqual(page.events, [])

    def test_ambiguous_result_is_uncertain_and_never_retried(self):
        page = Page()
        with self.assertRaises(OrderSubmissionUncertain):
            submit_offline_order_once(
                page, draft(), decision(), release(), before_draft_ids=["new-2"],
                reconcile=lambda p: {"status": "OFFLINE_ORDER_LIST_READY", "rows": [MATCH]},
            )
        self.assertEqual(page.events.count(("click", BUY_SUBMIT)), 1)

    def test_wrong_side_or_price_is_not_verified(self):
        page = Page()
        bad = dict(MATCH, side="1")
        with self.assertRaises(OrderSubmissionUncertain):
            submit_offline_order_once(
                page, draft(), decision(), release(), before_draft_ids=["old-1"],
                reconcile=lambda p: {"status": "OFFLINE_ORDER_LIST_READY", "rows": [bad]},
            )
        self.assertEqual(page.events.count(("click", BUY_SUBMIT)), 1)


if __name__ == "__main__":
    unittest.main()
