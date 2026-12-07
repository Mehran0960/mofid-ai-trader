import json
import unittest
from unittest.mock import patch

from mofid.fundai_data import (
    FundaiError,
    FundaiStaleData,
    build_daily_bars,
    configured_symbols,
    market_context_from_money_flow,
    request_json,
    to_historical_flow_rows,
)


class FakeResponse:
    def __init__(self, payload, headers=None, status=200):
        self.body = json.dumps(payload).encode("utf-8")
        self.headers = headers or {}
        self.status = status

    def read(self, _limit=-1):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class FundaiRequestTests(unittest.TestCase):
    def test_api_key_is_required(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(FundaiError, "FUNDAI_API_KEY_MISSING"):
                request_json("me/")

    def test_request_uses_bearer_auth_and_returns_credit_headers(self):
        response = FakeResponse(
            {"data": {"client": "demo"}, "meta": {"updated_at": "2026-12-07T18:00:00+03:30"}},
            {"X-Credits-Charged": "0", "X-Credits-Remaining": "100", "X-Request-Id": "req-1"},
        )
        with patch("mofid.fundai_data.urllib.request.urlopen", return_value=response) as urlopen:
            result = request_json("me/", api_key="fai-api-test-key")
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer fai-api-test-key")
        self.assertEqual(result.credits_charged, 0)
        self.assertEqual(result.credits_remaining, 100)
        self.assertEqual(result.request_id, "req-1")

    def test_stale_source_is_rejected_by_default(self):
        response = FakeResponse(
            {"data": [{"date": "2026-12-07"}], "meta": {"stale": "source-unavailable"}}
        )
        with patch("mofid.fundai_data.urllib.request.urlopen", return_value=response):
            with self.assertRaisesRegex(FundaiStaleData, "FUNDAI_SOURCE_STALE"):
                request_json("market/money-flow/", api_key="fai-api-test-key")

    def test_non_stale_response_is_accepted(self):
        response = FakeResponse({"data": [{"date": "2026-12-07"}], "meta": {"updated_at": "now"}})
        with patch("mofid.fundai_data.urllib.request.urlopen", return_value=response):
            result = request_json("market/money-flow/", api_key="fai-api-test-key")
        self.assertEqual(result.payload["data"][0]["date"], "2026-12-07")


class FundaiNormalizationTests(unittest.TestCase):
    def test_institutional_and_individual_traded_values_map_to_shared_flow_schema(self):
        source = [{
            "date": "2026-12-07",
            "individual_buy_traded_value_rial": 1200,
            "individual_sell_traded_value_rial": 1700,
            "institutional_buy_traded_value_rial": 2200,
            "institutional_sell_traded_value_rial": 1700,
        }]
        rows = to_historical_flow_rows(source, ins_code="123456789")
        self.assertEqual(rows, [{
            "insCode": "123456789",
            "recDate": 20261207,
            "buy_I_Value": 1200,
            "sell_I_Value": 1700,
            "buy_N_Value": 2200,
            "sell_N_Value": 1700,
        }])

    def test_flow_normalization_drops_incomplete_and_invalid_dates(self):
        rows = to_historical_flow_rows([
            {"date": "2026-12-07", "individual_buy_traded_value_rial": 1},
            {
                "date": "bad-date",
                "individual_buy_traded_value_rial": 1,
                "individual_sell_traded_value_rial": 1,
                "institutional_buy_traded_value_rial": 1,
                "institutional_sell_traded_value_rial": 1,
            },
        ], ins_code="123456789")
        self.assertEqual(rows, [])

    def test_daily_bars_are_sorted_and_reference_adjusted(self):
        rows = [
            {"date": "2026-12-07", "open_rial": 56, "high_rial": 60, "low_rial": 54,
             "close_rial": 58, "previous_close_rial": 50, "volume": 100, "value_rial": 5800},
            {"date": "2026-12-06", "open_rial": 98, "high_rial": 110, "low_rial": 90,
             "close_rial": 100, "previous_close_rial": 95, "volume": 200, "value_rial": 20000},
        ]
        bars = build_daily_bars(rows, symbol="نماد")
        self.assertEqual([bar.trade_date for bar in bars], [20261206, 20261207])
        self.assertAlmostEqual(bars[0].candle.close, 50 * (95 / 100))
        self.assertAlmostEqual(bars[1].candle.close, 58)

    def test_market_context_uses_only_valid_breadth(self):
        context = market_context_from_money_flow([
            {"date": "2026-12-06", "advancers": 30, "decliners": 20},
            {"date": "2026-12-07", "advancers": 80, "decliners": 20,
             "individual_net_flow_rial": 1000},
        ])
        self.assertEqual(context["trade_date"], 20261207)
        self.assertEqual(context["advance_ratio"], 0.8)
        self.assertEqual(context["individual_net_flow_rial"], 1000)

    def test_configured_symbols_are_deduplicated_and_bounded(self):
        self.assertEqual(configured_symbols("فولاد,عیار,فولاد"), ["فولاد", "عیار"])
        with self.assertRaises(ValueError):
            configured_symbols(",".join(f"S{i}" for i in range(51)))


if __name__ == "__main__":
    unittest.main()
