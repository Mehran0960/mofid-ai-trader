import unittest
from datetime import datetime, timezone

from mofid.auto_order_profile import parse_profile_config
from mofid.auto_order_planner import plan_candidate_order


def profile_config():
    return {
        "schema_version": 1,
        "enabled": True,
        "market_classes": ["gold_silver"],
        "include_isins": [],
        "exclude_isins": [],
        "sides": ["BUY"],
        "channel_policy": "auto",
        "price_policy": "broker_prefilled",
        "explicit_limit_price_rial": None,
        "sizing": {"mode": "cash_budget_toman", "value": 200000},
        "filters": [{"metric": "score", "operator": "gte", "value": 70}],
        "risk": {
            "max_order_value_toman": 200000,
            "max_orders_per_day": 2,
            "max_open_orders": 2,
            "max_open_orders_per_symbol": 1,
            "cash_reserve_pct": 15,
            "quote_max_age_seconds": 60,
            "fee_buffer_pct": 1,
        },
    }


class AutoOrderPlannerTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2027, 1, 1, 10, 0, tzinfo=timezone.utc)
        self.profile = parse_profile_config(
            "gold-rules-01", 1, "Gold rules", profile_config()
        )
        self.candidate = {
            "symbol": "عیار",
            "isin": "IRO3AYAR0001",
            "market_class": "gold_silver",
            "observed_at": self.now.isoformat(),
            "metrics": {"score": 82},
        }
        self.broker = {
            "authenticated": True,
            "instrument_verified": True,
            "instrument_active": True,
            "online_order_book_verified": True,
            "offline_order_book_verified": True,
            "observed_at": self.now.isoformat(),
            "market_state": "CLOSED",
            "supported_channels": ["offline"],
            "broker_prefilled_price_rial": 100000,
            "low_allowed_price_rial": 90000,
            "high_allowed_price_rial": 110000,
            "price_tick_size_rial": 100,
            "min_quantity": 1,
            "max_quantity": 100,
            "minimum_notional_rial": 100000,
            "available_cash_toman": 500000,
            "sellable_quantity": 0,
            "open_order_count": 0,
            "daily_orders_count": 0,
            "active_orders": [],
        }

    def test_auto_routes_offline_when_market_closed(self):
        result = plan_candidate_order(
            self.profile, self.candidate, self.broker, side="BUY", now=self.now
        )
        self.assertEqual("PREPARED_NOT_SUBMITTED", result.status)
        self.assertEqual("offline", result.channel)
        self.assertEqual(100000, result.price_rial)
        self.assertEqual("broker_prefilled", result.price_policy)
        self.assertGreater(result.quantity, 0)
        self.assertTrue(result.idempotency_key)

    def test_bounded_stale_broker_snapshot_is_allowed_for_offline_ticket(self):
        now = self.now.replace(minute=30)
        candidate = dict(
            self.candidate,
            offline_reference_eligible=True,
            candidate_market_state="CLOSED",
            candidate_channel_hint="offline",
            market_trade_date=20270101,
        )
        broker = dict(
            self.broker,
            observed_at=self.now.isoformat(),
        )
        result = plan_candidate_order(
            self.profile, candidate, broker, side="BUY", now=now
        )
        self.assertEqual("PREPARED_NOT_SUBMITTED", result.status)
        self.assertEqual("offline", result.channel)
        self.assertEqual(100000, result.price_rial)

    def test_broker_prefilled_offline_ticket_price_is_mandatory_for_stale_snapshot(self):
        now = self.now.replace(minute=30)
        candidate = dict(
            self.candidate,
            offline_reference_eligible=True,
            candidate_market_state="CLOSED",
            candidate_channel_hint="offline",
            market_trade_date=20270101,
        )
        broker = dict(self.broker, observed_at=self.now.isoformat(),
                      broker_prefilled_price_rial=None)
        result = plan_candidate_order(
            self.profile, candidate, broker, side="BUY", now=now
        )
        self.assertIn("BROKER_OFFLINE_TICKET_PRICE_NOT_VERIFIED", result.reason_codes)

    def test_unverified_online_or_offline_orderbook_blocks(self):
        broker = dict(self.broker, offline_order_book_verified=False)
        result = plan_candidate_order(
            self.profile, self.candidate, broker, side="BUY", now=self.now
        )
        self.assertEqual("BLOCKED", result.status)
        self.assertIn("OFFLINE_ORDER_BOOK_NOT_VERIFIED", result.reason_codes)

    def test_broker_prefilled_price_required(self):
        broker = dict(self.broker, broker_prefilled_price_rial=None)
        result = plan_candidate_order(
            self.profile, self.candidate, broker, side="BUY", now=self.now
        )
        self.assertIn("ORDER_PRICE_UNAVAILABLE", result.reason_codes)

    def test_cash_reserve_is_preserved(self):
        fixed_config = profile_config()
        fixed_config["sizing"] = {"mode": "fixed_quantity", "value": 9}
        fixed_profile = parse_profile_config(
            "gold-rules-01", 1, "Gold rules", fixed_config
        )
        broker = dict(self.broker, available_cash_toman=100000)
        result = plan_candidate_order(
            fixed_profile, self.candidate, broker, side="BUY", now=self.now
        )
        self.assertEqual("BLOCKED", result.status)
        self.assertIn("ORDER_WOULD_BREACH_CASH_RESERVE", result.reason_codes)

    def test_existing_same_symbol_order_blocks(self):
        broker = dict(
            self.broker,
            active_orders=[{
                "isin": "IRO3AYAR0001",
                "state": "OPEN",
                "symbol": "عیار",
            }],
            open_order_count=1,
        )
        result = plan_candidate_order(
            self.profile, self.candidate, broker, side="BUY", now=self.now
        )
        self.assertIn("MAX_OPEN_ORDERS_FOR_SYMBOL_REACHED", result.reason_codes)

    def test_unknown_order_state_blocks(self):
        broker = dict(
            self.broker,
            active_orders=[{
                "isin": "IRO3AYAR0001",
                "state": "MAYBE",
                "symbol": "عیار",
            }],
            open_order_count=1,
        )
        result = plan_candidate_order(
            self.profile, self.candidate, broker, side="BUY", now=self.now
        )
        self.assertIn("ACTIVE_ORDER_BOOK_INCOMPLETE_OR_UNKNOWN", result.reason_codes)

    def test_no_unknown_channel_fallback(self):
        broker = dict(self.broker, supported_channels=["online"])
        result = plan_candidate_order(
            self.profile, self.candidate, broker, side="BUY", now=self.now
        )
        self.assertIn("NO_VERIFIED_ORDER_CHANNEL_AVAILABLE", result.reason_codes)

    def test_route_aware_uses_online_best_ask_during_open_session(self):
        config = profile_config()
        config["price_policy"] = "route_aware"
        profile = parse_profile_config("gold-rules-01", 1, "Gold rules", config)
        broker = dict(
            self.broker,
            market_state="OPEN",
            supported_channels=["online", "offline"],
            broker_prefilled_price_rial=None,
            broker_reference_buy_price_rial=100200,
        )
        result = plan_candidate_order(
            profile, self.candidate, broker, side="BUY", now=self.now
        )
        self.assertEqual("PREPARED_NOT_SUBMITTED", result.status)
        self.assertEqual("online", result.channel)
        self.assertEqual(100200, result.price_rial)

    def test_route_aware_uses_visible_prefilled_price_when_market_closed(self):
        config = profile_config()
        config["price_policy"] = "route_aware"
        profile = parse_profile_config("gold-rules-01", 1, "Gold rules", config)
        broker = dict(
            self.broker,
            market_state="CLOSED",
            supported_channels=["offline"],
            broker_prefilled_price_rial=100300,
        )
        result = plan_candidate_order(
            profile, self.candidate, broker, side="BUY", now=self.now
        )
        self.assertEqual("PREPARED_NOT_SUBMITTED", result.status)
        self.assertEqual("offline", result.channel)
        self.assertEqual(100300, result.price_rial)


if __name__ == "__main__":
    unittest.main()
