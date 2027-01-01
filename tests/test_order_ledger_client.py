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
    def test_begin_submission_uses_atomic_transition_route(self, mocked):
        mocked.return_value = FakeResponse({"ok": True, "status": "SUBMITTING"})
        client = MofidOrderLedgerClient("https://ledger.example.test", token="oidc.jwt")
        result = client.begin_submission("intent_00000001", "a" * 64)
        self.assertEqual("SUBMITTING", result["status"])
        request = mocked.call_args.args[0]
        self.assertEqual("POST", request.method)
        self.assertEqual(
            "https://ledger.example.test/v1/intents/begin-submission",
            request.full_url,
        )
        self.assertEqual(
            {"intent_id": "intent_00000001", "idempotency_key": "a" * 64},
            json.loads(request.data.decode()),
        )


    @patch("mofid.order_ledger_client.urlopen")
    def test_one_shot_authorization_uses_isolated_ledger_route(self, mocked):
        mocked.return_value = FakeResponse({
            "ok": True, "duplicate": False, "status": "AUTHORIZED",
            "fingerprint": "f" * 64, "global_kill_switch_unchanged": True,
        })
        client = MofidOrderLedgerClient("https://ledger.example.test", token="oidc.jwt")
        payload = {
            "request_id": "oneshot_123456_1",
            "idempotency_key": "a" * 64,
            "symbol": "صنم",
            "isin": "IRO3SANAM001",
            "side": "BUY",
            "channel": "offline",
            "limit_price": 123456,
            "quantity": 1,
            "price_policy": "broker_prefilled",
            "evidence_sha256": "b" * 64,
            "created_at": "2027-01-01T10:00:00+00:00",
            "expires_at": "2027-01-01T10:04:00+00:00",
            "confirmation": "AUTHORIZE_EXACTLY_ONE_MOFID_ORDER",
        }
        result = client.authorize_one_shot_order(payload)
        self.assertEqual("AUTHORIZED", result["status"])
        request = mocked.call_args.args[0]
        self.assertEqual("POST", request.method)
        self.assertEqual("https://ledger.example.test/v1/one-shot/authorize", request.full_url)
        self.assertEqual(payload, json.loads(request.data.decode()))

    @patch("mofid.order_ledger_client.urlopen")
    def test_one_shot_begin_sends_fingerprint_for_atomic_transition(self, mocked):
        mocked.return_value = FakeResponse({"ok": True, "status": "SUBMITTING", "duplicate": False})
        client = MofidOrderLedgerClient("https://ledger.example.test", token="oidc.jwt")
        result = client.begin_one_shot_order("oneshot_123456_1", "a" * 64, "f" * 64)
        self.assertEqual("SUBMITTING", result["status"])
        request = mocked.call_args.args[0]
        self.assertEqual("https://ledger.example.test/v1/one-shot/begin", request.full_url)
        self.assertEqual(
            {"request_id": "oneshot_123456_1", "idempotency_key": "a" * 64, "fingerprint": "f" * 64},
            json.loads(request.data.decode()),
        )

    @patch("mofid.order_ledger_client.urlopen")
    def test_one_shot_result_persists_broker_reconciliation(self, mocked):
        mocked.return_value = FakeResponse({"ok": True, "status": "ACKNOWLEDGED"})
        client = MofidOrderLedgerClient("https://ledger.example.test", token="oidc.jwt")
        client.record_one_shot_order_result(
            "oneshot_123456_1", "ACKNOWLEDGED", "BROKER_OFFLINE_DRAFT_RECONCILED", "draft-123"
        )
        request = mocked.call_args.args[0]
        self.assertEqual("https://ledger.example.test/v1/one-shot/result", request.full_url)
        self.assertEqual(
            {
                "request_id": "oneshot_123456_1",
                "to_status": "ACKNOWLEDGED",
                "reason_code": "BROKER_OFFLINE_DRAFT_RECONCILED",
                "broker_order_id": "draft-123",
            },
            json.loads(request.data.decode()),
        )

    @patch("mofid.order_ledger_client.urlopen")
    def test_one_shot_readback_uses_exact_request_id_route(self, mocked):
        mocked.return_value = FakeResponse({
            "ok": True,
            "order": {"request_id": "oneshot_123456", "status": "ACKNOWLEDGED"},
            "events": [],
        })
        client = MofidOrderLedgerClient("https://ledger.example.test", token="oidc.jwt")
        result = client.get_one_shot_order("oneshot_123456")
        self.assertEqual("ACKNOWLEDGED", result["order"]["status"])
        request = mocked.call_args.args[0]
        self.assertEqual(
            "https://ledger.example.test/v1/one-shot/oneshot_123456",
            request.full_url,
        )
        self.assertEqual("GET", request.method)

    @patch("mofid.order_ledger_client.urlopen")
    def test_enable_continuous_automation_only_sets_persistent_flag(self, mocked):
        mocked.return_value = FakeResponse({
            "ok": True,
            "continuous_automation_enabled": True,
            "live_submission_enabled": False,
            "global_kill_switch_active": True,
            "first_order_not_submitted": True,
        })
        client = MofidOrderLedgerClient("https://ledger.example.test", token="oidc.jwt")
        with self.assertRaises(OrderLedgerError):
            client.enable_continuous_automation(
                "main_filters", 3, reason="Owner enabled the scheduled engine", confirm=False
            )
        result = client.enable_continuous_automation(
            "main_filters", 3, reason="Owner enabled the scheduled engine", confirm=True
        )
        self.assertTrue(result["continuous_automation_enabled"])
        self.assertFalse(result["live_submission_enabled"])
        self.assertTrue(result["global_kill_switch_active"])
        request = mocked.call_args.args[0]
        self.assertEqual("https://ledger.example.test/v1/automation/enable", request.full_url)
        self.assertEqual(
            {
                "profile_id": "main_filters",
                "profile_version": 3,
                "reason": "Owner enabled the scheduled engine",
                "confirmation": "ENABLE_CONTINUOUS_MOFID_AUTOMATION",
            },
            json.loads(request.data.decode()),
        )

    @patch("mofid.order_ledger_client.urlopen")
    def test_disable_continuous_automation_turns_off_live_and_persistent_modes(self, mocked):
        mocked.return_value = FakeResponse({
            "ok": True,
            "continuous_automation_enabled": False,
            "live_submission_enabled": False,
            "global_kill_switch_active": True,
        })
        client = MofidOrderLedgerClient("https://ledger.example.test", token="oidc.jwt")
        with self.assertRaises(OrderLedgerError):
            client.disable_continuous_automation(reason="Operator stop", confirm=False)
        result = client.disable_continuous_automation(reason="Operator stop", confirm=True)
        self.assertFalse(result["continuous_automation_enabled"])
        self.assertFalse(result["live_submission_enabled"])
        self.assertTrue(result["global_kill_switch_active"])
        request = mocked.call_args.args[0]
        self.assertEqual("https://ledger.example.test/v1/automation/disable", request.full_url)
        self.assertEqual(
            {
                "reason": "Operator stop",
                "confirmation": "DISABLE_CONTINUOUS_MOFID_AUTOMATION",
            },
            json.loads(request.data.decode()),
        )

    @patch("mofid.order_ledger_client.urlopen")
    def test_continuous_lease_renewal_is_separate_from_user_enable_control(self, mocked):
        mocked.return_value = FakeResponse({
            "ok": True,
            "continuous_automation_enabled": True,
            "live_submission_enabled": True,
            "global_kill_switch_active": False,
            "live_until": "2027-01-02T07:10:00Z",
        })
        client = MofidOrderLedgerClient("https://ledger.example.test", token="oidc.jwt")
        result = client.renew_continuous_execution_lease(
            "main_filters", 3, workflow_run_id="987654"
        )
        self.assertTrue(result["live_submission_enabled"])
        request = mocked.call_args.args[0]
        self.assertEqual("https://ledger.example.test/v1/automation/renew", request.full_url)
        self.assertEqual(
            {
                "profile_id": "main_filters",
                "profile_version": 3,
                "workflow_run_id": "987654",
            },
            json.loads(request.data.decode()),
        )

    @patch("mofid.order_ledger_client.urlopen")
    def test_arm_requires_explicit_confirmation_and_uses_fixed_ten_minute_phrase(self, mocked):
        mocked.return_value = FakeResponse({"ok": True, "live_until": "2027-01-01T10:10:00Z"})
        client = MofidOrderLedgerClient("https://ledger.example.test", token="oidc.jwt")
        with self.assertRaises(OrderLedgerError):
            client.arm_execution("gold_rules_01", 1, reason="Owner approved testing", confirm=False)
        result = client.arm_execution(
            "gold_rules_01", 1, reason="Owner approved testing", confirm=True
        )
        self.assertTrue(result["ok"])
        request = mocked.call_args.args[0]
        self.assertEqual("https://ledger.example.test/v1/execution/arm", request.full_url)
        self.assertEqual(
            {
                "profile_id": "gold_rules_01",
                "profile_version": 1,
                "reason": "Owner approved testing",
                "confirmation": "ARM_LIVE_MOFID_ORDERS_FOR_10_MINUTES",
            },
            json.loads(request.data.decode()),
        )

    @patch("mofid.order_ledger_client.urlopen")
    def test_record_broker_result_can_include_reconciled_order_id(self, mocked):
        mocked.return_value = FakeResponse({"ok": True, "status": "ACKNOWLEDGED"})
        client = MofidOrderLedgerClient("https://ledger.example.test", token="oidc.jwt")
        client.record_broker_result(
            "intent_00000001", "ACKNOWLEDGED", "BROKER_OFFLINE_DRAFT_RECONCILED",
            "draft-123",
        )
        request = mocked.call_args.args[0]
        self.assertEqual(
            "https://ledger.example.test/v1/intents/broker-result",
            request.full_url,
        )
        self.assertEqual(
            {
                "intent_id": "intent_00000001",
                "to_status": "ACKNOWLEDGED",
                "reason_code": "BROKER_OFFLINE_DRAFT_RECONCILED",
                "broker_order_id": "draft-123",
            },
            json.loads(request.data.decode()),
        )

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
