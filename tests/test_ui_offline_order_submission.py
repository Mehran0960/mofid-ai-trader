import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from mofid.autonomous_policy import AutonomousReleaseContext
from mofid.order_execution import OrderDecision, OrderDraft, OrderSubmissionUncertain
from mofid.order_form_probe import BUY_SUBMIT
from mofid.ui_offline_order_submission import submit_offline_order_once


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
    @property
    def first(self): return self
    def nth(self, index): return self
    def count(self): return 1
    def is_visible(self): return True
    def is_enabled(self): return True
    def inner_text(self, timeout=None):
        return "آفلاین" if self.selector.endswith("-tab") else ""
    def get_attribute(self, name):
        if name == "type": return "button"
        if name == "class": return "order-form-buy-tab tab-button active"
        return None
    def click(self, timeout=None): self.page.clicks.append(self.selector)
    def fill(self, value): self.page.values[self.selector] = str(value)
    def input_value(self): return self.page.values.get(self.selector, "")


class Page:
    def __init__(self): self.clicks=[]; self.values={}
    def locator(self, selector): return Locator(self, selector)
    def wait_for_timeout(self, ms): pass


MATCH = {
    "draft_id": "new-2", "symbol_isin": "IR0TEST00001", "side": "0",
    "volume": 100, "price": 10000, "state": "9",
}


class OfflineOrderSubmissionTests(unittest.TestCase):
    @patch("mofid.ui_offline_order_submission.prepare_ui_order",
           return_value=SimpleNamespace(submitted=False, submit_button_ready=True))
    def test_submits_once_and_verifies_new_offline_draft(self, _prepare):
        page = Page()
        result = submit_offline_order_once(
            page, draft(), decision(), release(), before_draft_ids=["old-1"],
            reconcile=lambda p: {"status": "OFFLINE_ORDER_LIST_READY", "rows": [MATCH]},
        )
        self.assertEqual(result.status, "BROKER_OFFLINE_ORDER_VISIBLE")
        self.assertEqual(result.draft_id, "new-2")
        self.assertEqual(page.clicks.count(BUY_SUBMIT), 1)

    @patch("mofid.ui_offline_order_submission.prepare_ui_order",
           return_value=SimpleNamespace(submitted=False, submit_button_ready=True))
    def test_online_channel_is_blocked_before_any_click(self, _prepare):
        page = Page()
        result = submit_offline_order_once(
            page, draft(), decision(), release(channel="online"),
            before_draft_ids=["old-1"],
            reconcile=lambda p: {"status": "OFFLINE_ORDER_LIST_READY", "rows": [MATCH]},
        )
        self.assertEqual(result.reason, "LIVE_OFFLINE_CHANNEL_REQUIRED")
        self.assertEqual(page.clicks, [])

    @patch("mofid.ui_offline_order_submission.prepare_ui_order",
           return_value=SimpleNamespace(submitted=False, submit_button_ready=True))
    def test_missing_preopen_cancel_or_revalidation_proof_blocks_before_click(self, _prepare):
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
            self.assertEqual(page.clicks, [])

    @patch("mofid.ui_offline_order_submission.prepare_ui_order",
           return_value=SimpleNamespace(submitted=False, submit_button_ready=True))
    def test_missing_baseline_blocks_submit(self, _prepare):
        page = Page()
        result = submit_offline_order_once(
            page, draft(), decision(), release(), before_draft_ids=[],
            reconcile=lambda p: {"status": "OFFLINE_ORDER_LIST_READY", "rows": [MATCH]},
        )
        self.assertEqual(result.reason, "FRESH_OFFLINE_DRAFT_ID_SNAPSHOT_REQUIRED")
        self.assertEqual(page.clicks, [])

    @patch("mofid.ui_offline_order_submission.prepare_ui_order",
           return_value=SimpleNamespace(submitted=False, submit_button_ready=True))
    def test_ambiguous_result_is_uncertain_and_never_retried(self, _prepare):
        page = Page()
        with self.assertRaises(OrderSubmissionUncertain):
            submit_offline_order_once(
                page, draft(), decision(), release(), before_draft_ids=["new-2"],
                reconcile=lambda p: {"status": "OFFLINE_ORDER_LIST_READY", "rows": [MATCH]},
            )
        self.assertEqual(page.clicks.count(BUY_SUBMIT), 1)

    @patch("mofid.ui_offline_order_submission.prepare_ui_order",
           return_value=SimpleNamespace(submitted=False, submit_button_ready=True))
    def test_wrong_side_or_price_is_not_verified(self, _prepare):
        page = Page()
        bad = dict(MATCH, side="1")
        with self.assertRaises(OrderSubmissionUncertain):
            submit_offline_order_once(
                page, draft(), decision(), release(), before_draft_ids=["old-1"],
                reconcile=lambda p: {"status": "OFFLINE_ORDER_LIST_READY", "rows": [bad]},
            )
        self.assertEqual(page.clicks.count(BUY_SUBMIT), 1)


if __name__ == "__main__":
    unittest.main()
