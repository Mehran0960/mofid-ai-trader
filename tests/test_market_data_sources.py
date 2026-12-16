import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse

from mofid.market_data import (
    MarketDataUnavailable,
    fetch_client_type_all,
    fetch_client_type_snapshot,
    fetch_client_type_snapshots,
    fetch_client_type_history_day,
    fetch_client_type_history_days,
    fetch_client_type_history,
    fetch_market_watch,
)


class FakeResponse:
    def __init__(self, body, status=200, headers=None):
        self.body = body
        self.status = status
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, _limit):
        return self.body


class MarketDataSourceTests(unittest.TestCase):
    @patch("mofid.market_data.urlopen")
    def test_bulk_client_type_feed_parses_rows_and_uses_browser_headers(self, urlopen):
        payload = {
            "clientTypeAllDto": [{
                "insCode": "123",
                "buy_I_Volume": 100,
                "sell_I_Volume": 50,
                "buy_N_Volume": 200,
                "sell_N_Volume": 100,
                "buy_CountI": 3,
                "sell_CountI": 2,
                "buy_CountN": 1,
                "sell_CountN": 1,
            }]
        }
        urlopen.return_value = FakeResponse(json.dumps(payload).encode())
        result = fetch_client_type_all()
        self.assertEqual(result["row_count"], 1)
        self.assertEqual(result["rows"][0]["insCode"], "123")
        request = urlopen.call_args.args[0]
        self.assertIn("/api/ClientType/GetClientTypeAll", request.full_url)
        self.assertIn("Mozilla", request.headers["User-agent"])
        self.assertEqual(request.headers["Origin"], "https://www.tsetmc.com")

    @patch("mofid.market_data.urlopen")
    def test_client_type_empty_payload_fails_closed(self, urlopen):
        urlopen.return_value = FakeResponse(b'{"clientTypeAllDto":[]}')
        with self.assertRaises(MarketDataUnavailable):
            fetch_client_type_all()

    @patch("mofid.market_data.urlopen")
    def test_market_watch_sends_origin_header(self, urlopen):
        urlopen.return_value = FakeResponse(b'{"marketwatch":[{"insCode":"123"}]}')
        fetch_market_watch()
        request = urlopen.call_args.args[0]
        self.assertEqual(request.headers["Origin"], "https://www.tsetmc.com")
        self.assertEqual(request.headers["Referer"], "https://www.tsetmc.com/")

    @patch("mofid.market_data.urlopen")
    def test_market_watch_captures_freshness_metadata_from_http_date(self, urlopen):
        date_header = "Wed, 09 Dec 2026 06:30:00 GMT"
        urlopen.return_value = FakeResponse(
            b'{"marketwatch":[{"insCode":"123","dEven":0,"hEven":100000}]}',
            headers={"Date": date_header},
        )
        result = fetch_market_watch()
        self.assertEqual(result["source_date_header"], date_header)
        self.assertEqual(result["source_response_tehran_date"], 20261209)
        self.assertIsInstance(result["source_date_age_seconds"], float)

    @patch("mofid.market_data.urlopen")
    def test_market_watch_without_http_date_does_not_invent_response_date(self, urlopen):
        urlopen.return_value = FakeResponse(b'{"marketwatch":[{"insCode":"123"}]}')
        result = fetch_market_watch()
        self.assertIsNone(result["source_response_tehran_date"])
        self.assertIsNone(result["source_date_age_seconds"])

    @patch("mofid.market_data.urlopen")
    def test_market_watch_retries_temporary_http_error(self, urlopen):
        urlopen.side_effect = [
            HTTPError("https://cdn.tsetmc.com/api", 503, "Busy", None, None),
            FakeResponse(b'{"marketwatch":[{"insCode":"123"}]}'),
        ]
        with patch("mofid.market_data.time.sleep") as sleep:
            result = fetch_market_watch(retries=2, retry_delay_seconds=0)
        self.assertEqual(result["row_count"], 1)
        self.assertEqual(urlopen.call_count, 2)
        sleep.assert_not_called()

    @patch("mofid.market_data.urlopen")
    def test_market_watch_falls_back_to_secondary_cdn_after_primary_timeout(self, urlopen):
        urlopen.side_effect = [
            TimeoutError("primary CDN timeout"),
            FakeResponse(b'{"marketwatch":[{"insCode":"123"}]}'),
        ]
        result = fetch_market_watch(retries=0, retry_delay_seconds=0)
        self.assertEqual(result["row_count"], 1)
        self.assertEqual(result["source_host"], "cdn10.tsetmc.com")
        self.assertEqual(urlopen.call_count, 2)
        self.assertIn("cdn.tsetmc.com/api/ClosingPrice/GetMarketWatch", urlopen.call_args_list[0].args[0].full_url)
        self.assertIn("cdn10.tsetmc.com/api/ClosingPrice/GetMarketWatch", urlopen.call_args_list[1].args[0].full_url)

    @patch("mofid.market_data.urlopen")
    def test_market_watch_does_not_retry_forbidden_http_error(self, urlopen):
        urlopen.side_effect = [
            HTTPError("https://cdn.tsetmc.com/api", 403, "Forbidden", None, None),
            HTTPError("https://cdn10.tsetmc.com/api", 403, "Forbidden", None, None),
        ]
        with self.assertRaisesRegex(MarketDataUnavailable, "HTTP status 403"):
            fetch_market_watch(retries=2, retry_delay_seconds=0)
        self.assertEqual(urlopen.call_count, 2)

    @patch("mofid.market_data.urlopen")
    def test_market_watch_retries_a_transient_timeout(self, urlopen):
        urlopen.side_effect = [
            TimeoutError("temporary timeout"),
            FakeResponse(b'{"marketwatch":[{"insCode":"123"}]}'),
        ]
        with patch("mofid.market_data.time.sleep") as sleep:
            result = fetch_market_watch(retries=2, retry_delay_seconds=0.25)
        self.assertEqual(result["row_count"], 1)
        self.assertEqual(urlopen.call_count, 2)
        sleep.assert_called_once_with(0.25)

    @patch("mofid.market_data.urlopen")
    def test_market_watch_can_request_five_level_book(self, urlopen):
        urlopen.return_value = FakeResponse(b'[{"insCode":"123","blDs":[]}]')
        result = fetch_market_watch(with_best_limits=True)
        self.assertEqual(result["row_count"], 1)
        params = parse_qs(urlparse(urlopen.call_args.args[0].full_url).query)
        self.assertEqual(params["withBestLimits"], ["true"])

    @patch("mofid.market_data.urlopen")
    def test_client_type_rejects_non_json(self, urlopen):
        urlopen.return_value = FakeResponse(b"forbidden")
        with self.assertRaises(MarketDataUnavailable):
            fetch_client_type_all()

    def test_invalid_timeout_is_rejected(self):
        with self.assertRaises(ValueError):
            fetch_client_type_all(timeout=31)


    @patch("mofid.market_data.urlopen")
    def test_current_day_client_type_snapshot_parses_per_instrument_row(self, urlopen):
        payload = {
            "clientType": {
                "buy_I_Volume": 120,
                "sell_I_Volume": 40,
                "buy_N_Volume": 60,
                "sell_N_Volume": 20,
                "buy_CountI": 3,
                "sell_CountI": 2,
                "buy_CountN": 1,
                "sell_CountN": 1,
            }
        }
        urlopen.return_value = FakeResponse(json.dumps(payload).encode())
        result = fetch_client_type_snapshot("123456789")
        self.assertEqual(result["insCode"], "123456789")
        self.assertEqual(result["buy_I_Volume"], 120)
        request = urlopen.call_args.args[0]
        self.assertIn("/api/ClientType/GetClientType/123456789/1/0", request.full_url)

    @patch("mofid.market_data.urlopen")
    def test_current_day_client_type_snapshot_accepts_singleton_list(self, urlopen):
        payload = {"clientType": [{"buy_I_Volume": 10, "sell_I_Volume": 5}]}
        urlopen.return_value = FakeResponse(json.dumps(payload).encode())
        result = fetch_client_type_snapshot("123456789")
        self.assertEqual(result["buy_I_Volume"], 10)

    def test_current_day_client_type_rejects_invalid_instrument_code(self):
        for code in ("", "123", "abcde", "123456789/1"):
            with self.subTest(code=code):
                with self.assertRaises(ValueError):
                    fetch_client_type_snapshot(code)

    @patch("mofid.market_data.urlopen")
    def test_current_day_client_type_batch_returns_coverage_and_failures(self, urlopen):
        def response_for(request, timeout):
            if "222222222" in request.full_url:
                raise TimeoutError("simulated timeout")
            body = json.dumps({
                "clientType": {
                    "buy_I_Volume": 100,
                    "sell_I_Volume": 50,
                    "buy_N_Volume": 20,
                    "sell_N_Volume": 10,
                }
            }).encode()
            return FakeResponse(body)

        urlopen.side_effect = response_for
        result = fetch_client_type_snapshots(
            ["111111111", "222222222", "111111111"],
            max_workers=2,
        )
        self.assertEqual(result["requested_count"], 2)
        self.assertEqual(result["row_count"], 1)
        self.assertEqual(result["failed_count"], 1)
        self.assertEqual(result["rows"][0]["insCode"], "111111111")

    def test_current_day_client_type_batch_caps_requests(self):
        with self.assertRaises(ValueError):
            fetch_client_type_snapshots([str(i + 100000) for i in range(201)])



class HistoricalClientTypeSourceTests(unittest.TestCase):
    @patch("mofid.market_data.urlopen")
    def test_history_day_parses_completed_session_after_market_close(self, urlopen):
        payload = {"clientType": {
            "insCode": "123456789",
            "recDate": 20261206,
            "buy_I_Value": 40_000,
            "sell_I_Value": 50_000,
            "buy_N_Value": 60_000,
            "sell_N_Value": 50_000,
        }}
        urlopen.return_value = FakeResponse(json.dumps(payload).encode())
        result = fetch_client_type_history_day("123456789", "2026-12-06")
        self.assertEqual(result["recDate"], 20261206)
        self.assertEqual(result["buy_N_Value"], 60_000)
        request = urlopen.call_args.args[0]
        self.assertIn("/api/ClientType/GetClientTypeHistory/123456789/20261206", request.full_url)
        self.assertEqual(request.headers["Origin"], "https://www.tsetmc.com")

    @patch("mofid.market_data.urlopen")
    def test_history_day_rejects_instrument_or_date_mismatch(self, urlopen):
        payload = {"clientType": {
            "insCode": "999999999",
            "recDate": 20261206,
            "buy_I_Value": 1, "sell_I_Value": 1,
            "buy_N_Value": 1, "sell_N_Value": 1,
        }}
        urlopen.return_value = FakeResponse(json.dumps(payload).encode())
        with self.assertRaises(MarketDataUnavailable):
            fetch_client_type_history_day("123456789", 20261206)

    def test_history_day_validates_date_and_instrument(self):
        for code, date in [("123", 20261206), ("123456789", 20260230), ("123456789", "yesterday")]:
            with self.subTest(code=code, date=date):
                with self.assertRaises(ValueError):
                    fetch_client_type_history_day(code, date)

    @patch("mofid.market_data.urlopen")
    def test_history_batch_returns_success_and_failure_counts(self, urlopen):
        def response_for(request, timeout):
            if "222222222" in request.full_url:
                raise TimeoutError("simulated timeout")
            body = json.dumps({"clientType": {
                "insCode": "111111111", "recDate": 20261206,
                "buy_I_Value": 100, "sell_I_Value": 80,
                "buy_N_Value": 90, "sell_N_Value": 110,
            }}).encode()
            return FakeResponse(body)
        urlopen.side_effect = response_for
        result = fetch_client_type_history_days(
            ["111111111", "222222222", "111111111"], 20261206, max_workers=2
        )
        self.assertEqual(result["requested_count"], 2)
        self.assertEqual(result["row_count"], 1)
        self.assertEqual(result["failed_count"], 1)

    def test_history_batch_caps_sample(self):
        with self.assertRaises(ValueError):
            fetch_client_type_history_days(
                [str(i + 100000) for i in range(201)], 20261206
            )



class HistoricalClientTypeSeriesTests(unittest.TestCase):
    @patch("mofid.market_data.urlopen")
    def test_history_series_parses_deduplicates_and_sorts_sessions(self, urlopen):
        payload = {"clientType": [
            {"insCode": "123456789", "recDate": 20261206,
             "buy_I_Value": 10, "sell_I_Value": 9, "buy_N_Value": 20, "sell_N_Value": 21},
            {"insCode": "123456789", "recDate": 20261205,
             "buy_I_Value": 8, "sell_I_Value": 7, "buy_N_Value": 22, "sell_N_Value": 23},
            {"insCode": "123456789", "recDate": 20261205,
             "buy_I_Value": 8, "sell_I_Value": 7, "buy_N_Value": 22, "sell_N_Value": 23},
        ]}
        urlopen.return_value = FakeResponse(json.dumps(payload).encode())
        result = fetch_client_type_history("123456789")
        self.assertEqual(result["row_count"], 2)
        self.assertEqual([r["recDate"] for r in result["rows"]], [20261205, 20261206])
        self.assertIn("/api/ClientType/GetClientTypeHistory/123456789", urlopen.call_args.args[0].full_url)
        self.assertEqual(urlopen.call_args.args[0].headers["Origin"], "https://www.tsetmc.com")

    @patch("mofid.market_data.urlopen")
    def test_history_series_fails_on_wrong_instrument_or_schema(self, urlopen):
        urlopen.return_value = FakeResponse(json.dumps({"clientType": [
            {"insCode": "999999999", "recDate": 20261206}
        ]}).encode())
        with self.assertRaises(MarketDataUnavailable):
            fetch_client_type_history("123456789")
        urlopen.return_value = FakeResponse(b'{"history":[]}')
        with self.assertRaises(MarketDataUnavailable):
            fetch_client_type_history("123456789")

    def test_history_series_caps_rows_and_rejects_bad_identity(self):
        with self.assertRaises(ValueError):
            fetch_client_type_history("123")
        with self.assertRaises(ValueError):
            fetch_client_type_history("123456789", max_rows=10001)



if __name__ == "__main__":
    unittest.main()
