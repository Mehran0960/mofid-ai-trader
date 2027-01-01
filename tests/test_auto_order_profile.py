import unittest
from datetime import datetime, timedelta, timezone

from mofid.auto_order_profile import (
    ProfileValidationError,
    evaluate_candidate,
    parse_profile_config,
)


def profile_config(**overrides):
    value = {
        "schema_version": 1,
        "enabled": True,
        "market_classes": ["gold_silver"],
        "include_isins": [],
        "exclude_isins": [],
        "sides": ["BUY"],
        "channel_policy": "auto",
        "price_policy": "broker_prefilled",
        "explicit_limit_price_rial": None,
        "sizing": {"mode": "cash_budget_toman", "value": 500000},
        "filters": [
            {"metric": "score", "operator": "gte", "value": 70},
            {"metric": "spread_pct", "operator": "lte", "value": 1.0},
        ],
        "risk": {
            "max_order_value_toman": 500000,
            "max_orders_per_day": 2,
            "max_open_orders": 2,
            "max_open_orders_per_symbol": 1,
            "cash_reserve_pct": 15,
            "quote_max_age_seconds": 30,
            "fee_buffer_pct": 1.0,
        },
    }
    value.update(overrides)
    return value


class AutoOrderProfileTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2027, 1, 1, 10, 0, tzinfo=timezone.utc)
        self.profile = parse_profile_config(
            "gold-rules-01", 1, "Gold fund filter", profile_config()
        )
        self.candidate = {
            "symbol": "عیار",
            "isin": "IRO3AYAR0001",
            "market_class": "gold_silver",
            "observed_at": self.now.isoformat(),
            "metrics": {"score": 82, "spread_pct": 0.4},
        }

    def test_all_conditions_must_pass(self):
        result = evaluate_candidate(self.profile, self.candidate, now=self.now)
        self.assertTrue(result.eligible)
        self.assertEqual((), result.reason_codes)

    def test_missing_metric_fails_closed(self):
        candidate = dict(self.candidate)
        candidate["metrics"] = {"score": 82}
        result = evaluate_candidate(self.profile, candidate, now=self.now)
        self.assertFalse(result.eligible)
        self.assertIn("FILTER_1_SPREAD_PCT_NOT_MET", result.reason_codes)

    def test_stale_candidate_fails_closed(self):
        candidate = dict(self.candidate)
        candidate["observed_at"] = (self.now - timedelta(seconds=31)).isoformat()
        result = evaluate_candidate(self.profile, candidate, now=self.now)
        self.assertIn("CANDIDATE_DATA_STALE", result.reason_codes)

    def test_tagged_previous_session_offline_reference_can_be_older_than_online_ttl(self):
        candidate = dict(self.candidate)
        candidate.update({
            "observed_at": "2026-12-31T14:00:00+00:00",
            "candidate_market_state": "CLOSED",
            "candidate_channel_hint": "offline",
            "offline_reference_eligible": True,
            "market_trade_date": 20261231,
        })
        result = evaluate_candidate(self.profile, candidate, now=self.now)
        self.assertTrue(result.eligible, result.reason_codes)

    def test_offline_reference_trade_date_must_match_observation_date(self):
        candidate = dict(self.candidate)
        candidate.update({
            "observed_at": (self.now - timedelta(hours=2)).isoformat(),
            "candidate_market_state": "CLOSED",
            "candidate_channel_hint": "offline",
            "offline_reference_eligible": True,
            "market_trade_date": 20261231,
        })
        result = evaluate_candidate(self.profile, candidate, now=self.now)
        self.assertIn("OFFLINE_REFERENCE_TRADE_DATE_MISMATCH", result.reason_codes)

    def test_offline_reference_does_not_expire_by_wall_clock(self):
        candidate = dict(self.candidate)
        old_observation = datetime(2026,12,20,14,0,tzinfo=timezone.utc)
        candidate.update({
            "observed_at": old_observation.isoformat(),
            "candidate_market_state": "CLOSED",
            "candidate_channel_hint": "offline",
            "offline_reference_eligible": True,
            "market_trade_date": 20261220,
        })
        result = evaluate_candidate(self.profile, candidate, now=self.now)
        self.assertTrue(result.eligible, result.reason_codes)

    def test_blocklisted_isin_fails(self):
        cfg = profile_config(exclude_isins=["IRO3AYAR0001"])
        profile = parse_profile_config("gold-rules-01", 1, "Gold fund filter", cfg)
        result = evaluate_candidate(profile, self.candidate, now=self.now)
        self.assertIn("ISIN_BLOCKLISTED", result.reason_codes)

    def test_unknown_profile_field_rejected(self):
        cfg = profile_config(unlimited=True)
        with self.assertRaisesRegex(ProfileValidationError, "PROFILE_CONFIG_FIELDS_INVALID"):
            parse_profile_config("gold-rules-01", 1, "Gold fund filter", cfg)

    def test_enabled_profile_requires_real_filter(self):
        cfg = profile_config(filters=[])
        with self.assertRaisesRegex(ProfileValidationError, "ENABLED_PROFILE_REQUIRES_AT_LEAST_ONE_FILTER"):
            parse_profile_config("gold-rules-01", 1, "Gold fund filter", cfg)

    def test_invalid_budget_ceiling_rejected(self):
        cfg = profile_config(
            sizing={"mode": "cash_budget_toman", "value": 700000}
        )
        with self.assertRaisesRegex(ProfileValidationError, "SIZING_BUDGET_EXCEEDS_MAX_ORDER_VALUE"):
            parse_profile_config("gold-rules-01", 1, "Gold fund filter", cfg)


if __name__ == "__main__":
    unittest.main()
