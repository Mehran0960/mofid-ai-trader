import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from mofid.market_data import (
    MarketDataUnavailable,
    fetch_client_type_all,
    fetch_market_watch,
)


class FakeResponse:
    def __init__(self, body, status=200):
        self.body = body
        self.status = status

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

    @patch("mofid.market_data.urlopen")
    def test_client_type_empty_payload_fails_closed(self, urlopen):
        urlopen.return_value = FakeResponse(b'{"clientTypeAllDto":[]}')
        with self.assertRaises(MarketDataUnavailable):
            fetch_client_type_all()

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


if __name__ == "__main__":
    unittest.main()
