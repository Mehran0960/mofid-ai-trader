import json
import unittest
from urllib.error import URLError
from unittest.mock import patch

from mofid.shared_macro_context import (
    fetch_shared_macro_context,
    normalize_shared_macro_context,
)


NOW = 1_796_934_000_000


def valid_payload():
    return {
        "schema_version": 1,
        "service": "mofid-cross-asset-watch",
        "status": "RESEARCH_CONTEXT_READY",
        "as_of_ms": NOW - 60_000,
        "as_of": "2026-12-10T20:19:00.000Z",
        "freshness": {
            "successful_source_count": 10,
            "fresh_primary_source_count": 7,
            "fresh_aggregated_source_count": 3,
            "ai_analysis_status": "INVALID_OUTPUT",
            "quality_checks": {
                "monitor": True,
                "quotes": True,
                "news": True,
                "ai": False,
                "calendar": True,
                "primary_sources": True,
            },
        },
        "market_regime": {
            "status": "RESEARCH_CONTEXT_ONLY",
            "direction": "RISK_OFF",
        },
        "event_analysis": None,
        "recent_headlines": [{
            "title": "Central bank policy update",
            "source": "Federal Reserve",
            "url": "https://www.federalreserve.gov/newsevents/test.htm",
            "published_at_ms": NOW - 30_000,
            "captured_at_ms": NOW - 20_000,
        }],
        "calendar": {
            "upcoming_events": [{
                "event_name": "CPI release",
                "event_category": "INFLATION",
                "country_code": "US",
                "scheduled_date": "2026-12-15",
                "scheduled_at_ms": NOW + 5 * 86400_000,
                "time_zone": "America/New_York",
                "time_precision": "MINUTE",
            }]
        },
        "historical_event_study": {
            "status": "DESCRIPTIVE_READY",
            "generated_at_ms": NOW - 60_000,
            "lookback_days": 180,
            "eligible_event_count": 98,
            "independently_corroborated_event_count": 83,
            "market_observation_count": 2004,
            "minimum_sample_size": 20,
            "forecast_authorized": False,
            "trade_authority": False,
        },
        "local_market_references": {
            "provider": "Arzbin", "status": "READY", "captured_at_ms": NOW - 30_000,
            "fiat": [{"code": "USD", "name": "US Dollar", "buy_toman": 291000,
                      "sell_toman": 293000, "change": "up",
                      "canonical_url": "https://www.arzbin.com/currency/usd-to-toman"}],
            "gold": [{"code": "GOLD_GRAM", "name": "Gold", "buy_toman": 0,
                      "sell_toman": 26000000, "canonical_url": "https://www.arzbin.com/gold"}],
            "crypto": [{"code": "USDT", "name": "Tether", "toman_price": 298000,
                        "usd_price": 1.0, "change_24h_pct": 0.2, "change_7d_pct": 0.1,
                        "is_stale": False, "updated_at": "2026-12-10T20:00:00Z",
                        "canonical_url": "https://www.arzbin.com/crypto"}],
        },
        "decision_authority": {
            "buy_sell_instruction": None,
            "order_authorized": False,
            "live_orders_enabled": False,
            "probability": None,
        },
    }


class Response:
    status = 200

    def __init__(self, value):
        self.body = json.dumps(value).encode("utf-8")

    def read(self, size=-1):
        return self.body[:size]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class SharedMacroContextTests(unittest.TestCase):
    def test_ai_is_optional_when_core_sources_are_fresh(self):
        result = normalize_shared_macro_context(valid_payload(), now_ms=NOW)
        self.assertEqual(result["status"], "RESEARCH_CONTEXT_READY")
        self.assertEqual(result["global_regime"], "RISK_OFF")
        self.assertEqual(result["analysis_status"], "INVALID_OUTPUT")
        self.assertFalse(result["analysis_available"])
        self.assertEqual(result["events"], [])
        self.assertEqual(len(result["recent_headlines"]), 1)
        self.assertEqual(len(result["upcoming_events"]), 1)
        self.assertEqual(result["historical_event_study"]["status"], "DESCRIPTIVE_READY")
        self.assertEqual(result["local_market_references"]["provider"], "Arzbin")
        self.assertEqual(result["local_market_references"]["fiat"][0]["sell_toman"], 293000)
        self.assertIsNone(result["local_market_references"]["gold"][0]["buy_toman"])
        self.assertTrue(result["local_market_references"]["indicative_only"])
        self.assertFalse(result["local_market_references"]["affects_trade_direction"])
        self.assertFalse(result["order_authorized"])
        self.assertFalse(result["live_trading_enabled"])

    def test_stale_or_incomplete_context_is_degraded_and_cannot_set_regime(self):
        stale = valid_payload()
        stale["as_of_ms"] = NOW - 60 * 60_000
        result = normalize_shared_macro_context(stale, now_ms=NOW)
        self.assertEqual(result["status"], "DEGRADED")
        self.assertEqual(result["global_regime"], "UNCONFIRMED")

        incomplete = valid_payload()
        incomplete["freshness"]["quality_checks"]["quotes"] = False
        result = normalize_shared_macro_context(incomplete, now_ms=NOW)
        self.assertEqual(result["status"], "DEGRADED")
        self.assertEqual(result["global_regime"], "UNCONFIRMED")

    def test_rejects_context_that_claims_order_authority(self):
        unsafe = valid_payload()
        unsafe["decision_authority"]["order_authorized"] = True
        result = normalize_shared_macro_context(unsafe, now_ms=NOW)
        self.assertEqual(result["status"], "UNAVAILABLE")
        self.assertFalse(result["order_authorized"])

    def test_network_failure_is_fail_soft(self):
        def fail(*args, **kwargs):
            raise URLError("temporary upstream failure")
        result = fetch_shared_macro_context(opener=fail, now_ms=NOW)
        self.assertEqual(result["status"], "UNAVAILABLE")
        self.assertEqual(result["reason"], "shared_context_network_error")
        self.assertFalse(result["live_trading_enabled"])

    def test_fetcher_uses_read_only_trading_context_route(self):
        seen = {}
        def opener(request, timeout):
            seen["url"] = request.full_url
            seen["method"] = request.get_method()
            return Response(valid_payload())
        result = fetch_shared_macro_context(
            base_url="https://macro.example",
            opener=opener,
            now_ms=NOW,
        )
        self.assertEqual(seen["url"], "https://macro.example/trading-context")
        self.assertEqual(seen["method"], "GET")
        self.assertEqual(result["status"], "RESEARCH_CONTEXT_READY")


if __name__ == "__main__":
    unittest.main()
