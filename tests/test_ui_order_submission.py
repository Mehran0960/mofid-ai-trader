import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from mofid.autonomous_policy import AutonomousReleaseContext
from mofid.order_execution import OrderDecision, OrderDraft
from mofid.order_form_probe import BUY_SUBMIT, SELL_SUBMIT
from mofid.ui_order_submission import submit_ui_order_once


class NeverTouchPage:
    url = "https://d.easytrader.ir/"
    def locator(self, selector):
        raise AssertionError("retired submitter must not inspect or click the browser")


def fixtures(side="BUY"):
    now = datetime(2027, 1, 1, 10, 0, tzinfo=timezone.utc)
    draft = OrderDraft(
        side=side, isin="IR0TEST00001", symbol_name="نمونه",
        asset_class="equity", price=10000, stop_price=9500,
        commission_rate=0.0037, low_allowed_price=9000,
        high_allowed_price=11000, min_quantity=1, max_quantity=100000,
        requested_quantity=10, is_active=True,
    )
    decision = OrderDecision(True, "OK", 10, 100000, 5000)
    release = AutonomousReleaseContext(
        mode="live", channel="online", now=now,
        intent_expires_at=now+timedelta(minutes=2), quote_age_seconds=2,
        max_quote_age_seconds=20, account_state_verified=True,
        route_authorized=True, algorithm_permission_confirmed=True,
        ui_adapter_verified=True, reconciliation_verified=True,
        kill_switch_active=False, idempotency_key="retired-online-key-001",
    )
    return draft, decision, release, now


class UiOrderSubmissionTests(unittest.TestCase):
    def _call(self, side="BUY"):
        draft, decision, release, now = fixtures(side)
        return submit_ui_order_once(
            NeverTouchPage(), draft, decision, release,
            read_open_orders=lambda: [],
            read_offline_orders=lambda: [],
            pre_submit_revalidate=lambda *_: True,
            catalogue=[{"name":"نمونه","isin":"IR0TEST00001","isActive":True}],
            reconcile=lambda *_: {"status":"ORDER_BOOK_READY","rows":[]},
            now=now,
        )

    def test_legacy_online_buy_is_hard_blocked_even_when_previous_switches_would_be_open(self):
        with patch.dict("os.environ", {
            "MOFID_LIVE_ORDERS_ENABLED":"true",
            "MOFID_KILL_SWITCH_ACTIVE":"false",
        }):
            result = self._call("BUY")
        self.assertEqual(result.status, "BLOCKED")
        self.assertEqual(result.reason, "LEGACY_ONLINE_SUBMIT_DISABLED_USE_UNIFIED_ORDER_ENGINE")

    def test_legacy_online_sell_is_hard_blocked(self):
        result = self._call("SELL")
        self.assertEqual(result.status, "BLOCKED")
        self.assertEqual(result.reason, "LEGACY_ONLINE_SUBMIT_DISABLED_USE_UNIFIED_ORDER_ENGINE")


if __name__ == "__main__":
    unittest.main()
