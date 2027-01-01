import json
import unittest
from unittest.mock import patch

from mofid.order_ledger_client import (
    MofidOrderLedgerClient,
    OrderLedgerError,
    _oidc_request_url,
    get_github_actions_id_token,
)


class FakeResponse:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return json.dumps(self.value).encode("utf-8")


class OrderLedgerClientTests(unittest.TestCase):
    def test_oidc_url_adds_expected_audience_without_dropping_existing_query(self):
        url = _oidc_request_url("https://example.test/token?foo=bar")
        self.assertIn("foo=bar", url)
        self.assertIn("audience=mofid-order-ledger", url)

    def test_missing_oidc_environment_fails_closed(self):
        with self.assertRaises(OrderLedgerError):
            get_github_actions_id_token({})

    @patch("mofid.order_ledger_client.urlopen")
    def test_oidc_token_is_requested_with_runtime_token(self, mocked):
        mocked.return_value = FakeResponse({"value": "short-lived.jwt"})
        token = get_github_actions_id_token({
            "ACTIONS_ID_TOKEN_REQUEST_URL": "https://example.test/token",
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "runtime-request-token",
        })
        self.assertEqual(token, "short-lived.jwt")
        request = mocked.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "bearer runtime-request-token")
        self.assertIn("audience=mofid-order-ledger", request.full_url)

    @patch("mofid.order_ledger_client.urlopen")
    def test_status_uses_bearer_token_and_expected_endpoint(self, mocked):
        mocked.return_value = FakeResponse({"live_submission_enabled": False})
        client = MofidOrderLedgerClient(
            "https://ledger.example.test",
            token="oidc.jwt",
        )
        result = client.status()
        self.assertFalse(result["live_submission_enabled"])
        request = mocked.call_args.args[0]
        self.assertEqual(request.full_url, "https://ledger.example.test/v1/status")
        self.assertEqual(request.get_header("Authorization"), "Bearer oidc.jwt")

    def test_http_base_url_must_be_https(self):
        with self.assertRaises(OrderLedgerError):
            MofidOrderLedgerClient("http://insecure.example.test", token="x")

    @patch("mofid.order_ledger_client.urlopen")
    def test_profile_and_intent_requests_are_json_posts(self, mocked):
        mocked.return_value = FakeResponse({"ok": True})
        client = MofidOrderLedgerClient("https://ledger.example.test", token="oidc.jwt")
        client.save_profile_draft({"profile_id": "main_filters"})
        request = mocked.call_args.args[0]
        self.assertEqual(request.method, "POST")
        self.assertEqual(request.full_url, "https://ledger.example.test/v1/profiles/draft")
        self.assertEqual(json.loads(request.data.decode()), {"profile_id": "main_filters"})

if __name__ == "__main__":
    unittest.main()
