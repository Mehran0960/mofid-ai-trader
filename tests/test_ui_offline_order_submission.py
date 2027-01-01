import unittest
from datetime import datetime, timedelta, timezone

from mofid.autonomous_policy import AutonomousReleaseContext
from mofid.order_execution import OrderDecision, OrderDraft
from mofid.ui_offline_order_submission import submit_offline_order_once


class NeverTouchPage:
    url = "https://d.easytrader.ir/"
    def locator(self, selector):
        raise AssertionError("retired submitter must not inspect or click the browser")


def fixtures():
    now=datetime(2027,1,1,10,0,tzinfo=timezone.utc)
    draft=OrderDraft(
        side="BUY",isin="IR0TEST00001",symbol_name="نمونه",
        asset_class="equity",price=10000,stop_price=9500,
        commission_rate=0.0037,low_allowed_price=9000,
        high_allowed_price=11000,min_quantity=1,max_quantity=1000,
        requested_quantity=10,is_active=True,
    )
    decision=OrderDecision(True,"OK",10,100000,5000)
    release=AutonomousReleaseContext(
        mode="live",channel="offline",now=now,
        intent_expires_at=now+timedelta(minutes=2),quote_age_seconds=2,
        max_quote_age_seconds=20,account_state_verified=True,
        route_authorized=True,algorithm_permission_confirmed=True,
        ui_adapter_verified=True,reconciliation_verified=True,
        kill_switch_active=False,idempotency_key="retired-offline-key-01",
        offline_cancel_adapter_verified=True,preopen_revalidation_verified=True,
    )
    return draft,decision,release


class UiOfflineOrderSubmissionTests(unittest.TestCase):
    def test_legacy_offline_submit_is_hard_blocked_without_touching_browser(self):
        draft,decision,release=fixtures()
        result=submit_offline_order_once(
            NeverTouchPage(),draft,decision,release,
            before_draft_ids=["old-draft"],
            reconcile=lambda *_:{"status":"OFFLINE_ORDER_LIST_READY","rows":[]},
        )
        self.assertEqual(result.status,"BLOCKED")
        self.assertEqual(result.reason,"LEGACY_OFFLINE_SUBMIT_DISABLED_USE_UNIFIED_ORDER_ENGINE")


if __name__ == "__main__":
    unittest.main()
