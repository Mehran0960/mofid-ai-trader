import unittest
from datetime import datetime, timedelta, timezone

from mofid.offline_order_review import review_pending_offline_order

UTC=timezone.utc
NOW=datetime(2026,12,9,6,0,tzinfo=UTC)
OPEN=NOW+timedelta(hours=2)
QUOTE=NOW-timedelta(seconds=30)


def review(**overrides):
    values=dict(
        order_state="ACTIVE", now=NOW, market_open_at=OPEN,
        intent_expires_at=NOW+timedelta(hours=1), quote_at=QUOTE,
        quote_price=101.0, entry_min=99.0, entry_max=103.0,
        expected_net_edge_pct=1.2, thesis_valid=True,
    )
    values.update(overrides)
    return review_pending_offline_order(**values)


class OfflineOrderReviewTests(unittest.TestCase):
    def test_keeps_only_when_thesis_net_edge_and_fresh_quote_remain_valid(self):
        self.assertEqual(review().action,"KEEP_PENDING")

    def test_cancels_when_thesis_is_invalidated(self):
        self.assertEqual(review(thesis_valid=False).action,"CANCEL_BEFORE_OPEN")

    def test_cancels_when_net_edge_disappears_or_price_leaves_entry_band(self):
        self.assertEqual(review(expected_net_edge_pct=0.0).action,"CANCEL_BEFORE_OPEN")
        self.assertEqual(review(quote_price=105.0).action,"CANCEL_BEFORE_OPEN")

    def test_cancels_stale_preopen_quote_and_expired_order_intent(self):
        self.assertEqual(review(quote_at=NOW-timedelta(minutes=5)).reason,"PREOPEN_QUOTE_STALE")
        self.assertEqual(review(intent_expires_at=NOW-timedelta(seconds=1)).reason,"ORDER_INTENT_EXPIRED")

    def test_does_not_blind_cancel_after_market_open(self):
        self.assertEqual(review(now=OPEN).action,"RECONCILE_REQUIRED")

    def test_partial_or_unknown_order_state_requires_reconciliation(self):
        self.assertEqual(review(order_state="PARTIAL").action,"RECONCILE_REQUIRED")
        self.assertEqual(review(order_state="UNKNOWN").action,"RECONCILE_REQUIRED")

    def test_terminal_order_needs_no_action(self):
        self.assertEqual(review(order_state="CANCELLED").action,"NO_ACTION")
        self.assertEqual(review(order_state="FILLED").action,"NO_ACTION")

    def test_missing_timezone_or_thesis_validation_fails_closed(self):
        naive=datetime(2026,12,9,6,0)
        self.assertEqual(review(now=naive).action,"RECONCILE_REQUIRED")
        self.assertEqual(review(thesis_valid=None).action,"RECONCILE_REQUIRED")


if __name__=="__main__":
    unittest.main()
