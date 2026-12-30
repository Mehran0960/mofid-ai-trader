import io
import json
import unittest
import urllib.error
from unittest.mock import patch

from mofid.broker_market_feed import (
    BrokerMarketFeedError,
    build_quote_payload,
    fetch_broker_universe,
    ingest_quote_batch,
    request_github_oidc_token,
    verify_ingest_oidc_without_write,
    verify_ingest_schema_without_write,
    verify_quote_batch_without_write,
    NO_WRITE_SCHEMA_PROBE_ROWS,
)


def quote(**overrides):
    row = {
        "isin": "IRO1TEST0001",
        "symbol": "نمونه",
        "market_class": "equity",
        "tsetmc_ins_code": "123456",
        "tsetmc_event_date": 20261207,
        "tsetmc_event_time": 95930,
        "market_watch_age_seconds": 30,
        "last_price": 10500,
        "close_price": 10000,
        "traded_value_rial": 5000000000,
        "traded_shares": 500000,
        "best_buy_price": 10400,
        "best_sell_price": 10600,
        "ignored_private_field": "must-not-be-sent",
    }
    row.update(overrides)
    return row


class Response:
    def __init__(self, value, status=200):
        self.payload = value
        self.status = status

    def read(self, size=-1):
        return json.dumps(self.payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class BrokerMarketFeedTests(unittest.TestCase):
    def test_payload_is_strict_allowlist_and_contains_no_private_values(self):
        payload = build_quote_payload([quote()], captured_at_ms=1790000000000, trade_date=20261207)
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(len(payload["quotes"]), 1)
        self.assertNotIn("ignored_private_field", payload["quotes"][0])

    def test_rejects_duplicate_isins_bad_code_and_stale_identity(self):
        with self.assertRaises(ValueError):
            build_quote_payload([quote(), quote()], captured_at_ms=1790000000000, trade_date=20261207)
        with self.assertRaises(ValueError):
            build_quote_payload([quote(tsetmc_ins_code="wrong")], captured_at_ms=1790000000000, trade_date=20261207)
        with self.assertRaises(ValueError):
            build_quote_payload([quote(last_price=0)], captured_at_ms=1790000000000, trade_date=20261207)

    def test_native_broker_quote_can_be_stored_without_tsetmc_identity(self):
        payload = build_quote_payload(
            [quote(
                tsetmc_ins_code=None,
                tsetmc_event_date=None,
                tsetmc_event_time=None,
                market_watch_age_seconds=None,
            )],
            captured_at_ms=1790000000000,
            trade_date=20261207,
        )
        row = payload["quotes"][0]
        self.assertIsNone(row["tsetmc_ins_code"])
        self.assertIsNone(row["tsetmc_event_date"])
        self.assertIsNone(row["market_watch_age_seconds"])

    def test_unmapped_broker_quote_cannot_claim_tsetmc_event_metadata(self):
        with self.assertRaises(ValueError):
            build_quote_payload(
                [quote(
                    tsetmc_ins_code=None,
                    tsetmc_event_date=None,
                    tsetmc_event_time=95930,
                    market_watch_age_seconds=30,
                )],
                captured_at_ms=1790000000000,
                trade_date=20261207,
            )

    def test_requires_github_oidc_environment(self):
        with self.assertRaises(BrokerMarketFeedError):
            request_github_oidc_token(environ={})

    def test_oidc_url_gets_required_audience(self):
        seen = {}
        def opener(request, timeout):
            seen["url"] = request.full_url
            return Response({"value": "x" * 200})
        token = request_github_oidc_token(
            environ={
                "ACTIONS_ID_TOKEN_REQUEST_URL": "https://token.actions.test/?other=1",
                "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "actions-secret"
            },
            opener=opener,
        )
        self.assertEqual(len(token), 200)
        self.assertIn("audience=mofid-broker-market-feed", seen["url"])
        self.assertIn("other=1", seen["url"])

    def test_ingest_uses_fresh_oidc_token_and_checks_stored_count(self):
        calls = []
        def opener(request, timeout):
            calls.append(request)
            if request.get_method() == "GET":
                return Response({"value":"x" * 200})
            body = json.loads(request.data.decode("utf-8"))
            self.assertNotIn("ignored_private_field", request.data.decode("utf-8"))
            self.assertEqual(body["quotes"][0]["isin"], "IRO1TEST0001")
            return Response({"accepted":True,"stored_quotes":1})
        result = ingest_quote_batch(
            [quote()],
            captured_at_ms=1790000000000,
            trade_date=20261207,
            environ={
                "ACTIONS_ID_TOKEN_REQUEST_URL":"https://token.actions.test/",
                "ACTIONS_ID_TOKEN_REQUEST_TOKEN":"actions-secret"
            },
            opener=opener,
        )
        self.assertEqual(result, {"status":"STORED","stored_quotes":1})
        self.assertEqual([item.get_method() for item in calls], ["GET","POST"])
        self.assertTrue(calls[1].get_header("Authorization").startswith("Bearer "))
        self.assertEqual(calls[1].get_header("User-agent"), "mofid-market-feed-ingest/1.0")



    def test_oidc_probe_confirms_worker_authorization_without_database_write(self):
        calls = []
        def opener(request, timeout):
            calls.append(request)
            if request.get_method() == "GET":
                return Response({"value": "x" * 200})
            body = json.loads(request.data.decode("utf-8"))
            self.assertEqual(body["quotes"], [])
            self.assertTrue(request.get_header("Authorization").startswith("Bearer "))
            self.assertEqual(request.get_header("User-agent"), "mofid-market-feed-ingest/1.0")
            raise urllib.error.HTTPError(
                request.full_url, 400, "Bad Request", {},
                io.BytesIO(b'{"error":"QUOTE_BATCH_SIZE_INVALID"}')
            )
        result = verify_ingest_oidc_without_write(
            environ={
                "ACTIONS_ID_TOKEN_REQUEST_URL": "https://token.actions.test/",
                "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "actions-secret",
            },
            opener=opener,
            captured_at_ms=1790000000000,
            trade_date=20261207,
        )
        self.assertEqual(result, {"status": "AUTHORIZED_NO_WRITE", "database_write": False})
        self.assertEqual([request.get_method() for request in calls], ["GET", "POST"])


    def test_oidc_schema_probe_rejects_synthetic_bad_quote_before_database_write(self):
        calls = []
        def opener(request, timeout):
            calls.append(request)
            if request.get_method() == "GET":
                return Response({"value": "x" * 200})
            body = json.loads(request.data.decode("utf-8"))
            self.assertEqual(len(body["quotes"]), NO_WRITE_SCHEMA_PROBE_ROWS)
            self.assertTrue(all(row["isin"].startswith("IRO1DIAGNOSTIC") for row in body["quotes"]))
            self.assertEqual(sum(row["last_price"] == 0 for row in body["quotes"]), 1)
            self.assertTrue(all(row["close_price"] > 0 for row in body["quotes"]))
            self.assertTrue(all(row["traded_value_rial"] > 0 for row in body["quotes"]))
            self.assertTrue(all(row["traded_shares"] > 0 for row in body["quotes"]))
            self.assertTrue(request.get_header("Authorization").startswith("Bearer "))
            raise urllib.error.HTTPError(
                request.full_url, 400, "Bad Request", {},
                io.BytesIO(b'{"error":"QUOTE_SCHEMA_INVALID","valid_quotes":30}')
            )
        result = verify_ingest_schema_without_write(
            environ={
                "ACTIONS_ID_TOKEN_REQUEST_URL": "https://token.actions.test/",
                "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "actions-secret",
            },
            opener=opener,
            captured_at_ms=1790000000000,
            trade_date=20261207,
        )
        self.assertEqual(result, {"status": "SCHEMA_REJECTED_NO_WRITE", "database_write": False, "synthetic_rows": NO_WRITE_SCHEMA_PROBE_ROWS})
        self.assertEqual([request.get_method() for request in calls], ["GET", "POST"])

    def test_oidc_schema_probe_surfaces_edge_403_as_a_safe_code(self):
        def opener(request, timeout):
            if request.get_method() == "GET":
                return Response({"value": "x" * 200})
            raise urllib.error.HTTPError(
                request.full_url, 403, "Forbidden", {}, io.BytesIO(b"")
            )
        with self.assertRaisesRegex(
            BrokerMarketFeedError, "BROKER_FEED_SCHEMA_PROBE_EDGE_BLOCKED_403"
        ):
            verify_ingest_schema_without_write(
                environ={
                    "ACTIONS_ID_TOKEN_REQUEST_URL": "https://token.actions.test/",
                    "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "actions-secret",
                },
                opener=opener,
                captured_at_ms=1790000000000,
                trade_date=20261207,
            )

    def test_oidc_probe_surfaces_edge_403_as_a_safe_code(self):
        def opener(request, timeout):
            if request.get_method() == "GET":
                return Response({"value": "x" * 200})
            raise urllib.error.HTTPError(
                request.full_url, 403, "Forbidden", {}, io.BytesIO(b"")
            )
        with self.assertRaisesRegex(BrokerMarketFeedError, "BROKER_FEED_EDGE_BLOCKED_403"):
            verify_ingest_oidc_without_write(
                environ={
                    "ACTIONS_ID_TOKEN_REQUEST_URL": "https://token.actions.test/",
                    "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "actions-secret",
                },
                opener=opener,
                captured_at_ms=1790000000000,
                trade_date=20261207,
            )

    def test_oidc_probe_rejects_worker_oidc_policy_failure(self):
        def opener(request, timeout):
            if request.get_method() == "GET":
                return Response({"value": "x" * 200})
            raise urllib.error.HTTPError(
                request.full_url, 401, "Unauthorized", {},
                io.BytesIO(b'{"error":"OIDC_REJECTED","code":"OIDC_WORKFLOW_REJECTED"}')
            )
        with self.assertRaisesRegex(
            BrokerMarketFeedError, "BROKER_FEED_OIDC_REJECTED_OIDC_WORKFLOW_REJECTED"
        ):
            verify_ingest_oidc_without_write(
                environ={
                    "ACTIONS_ID_TOKEN_REQUEST_URL": "https://token.actions.test/",
                    "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "actions-secret",
                },
                opener=opener,
                captured_at_ms=1790000000000,
                trade_date=20261207,
            )

    def test_real_quote_batch_probe_rejects_before_any_database_write(self):
        calls = []
        rows = [
            quote(),
            quote(
                isin="IRO1TEST0002",
                symbol="نمونه دوم",
                tsetmc_ins_code="123457",
                last_price=10600,
                close_price=10100,
            ),
        ]

        def opener(request, timeout):
            calls.append(request)
            if request.get_method() == "GET":
                return Response({"value": "x" * 200})
            body = json.loads(request.data.decode("utf-8"))
            self.assertEqual(len(body["quotes"]), 2)
            self.assertEqual(body["quotes"][0]["last_price"], 0)
            self.assertGreater(body["quotes"][1]["last_price"], 0)
            self.assertNotIn("ignored_private_field", request.data.decode("utf-8"))
            self.assertTrue(request.get_header("Authorization").startswith("Bearer "))
            raise urllib.error.HTTPError(
                request.full_url, 400, "Bad Request", {},
                io.BytesIO(b'{"error":"QUOTE_SCHEMA_INVALID","valid_quotes":1}')
            )

        result = verify_quote_batch_without_write(
            rows,
            captured_at_ms=1790000000000,
            trade_date=20261207,
            environ={
                "ACTIONS_ID_TOKEN_REQUEST_URL": "https://token.actions.test/",
                "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "actions-secret",
            },
            opener=opener,
        )
        self.assertEqual(
            result,
            {
                "status": "REAL_QUOTE_SCHEMA_REJECTED_NO_WRITE",
                "database_write": False,
                "quote_rows": 2,
                "schema_valid_quotes": 1,
            },
        )
        self.assertEqual([request.get_method() for request in calls], ["GET", "POST"])

    def test_ingest_rejection_exposes_safe_server_error_code(self):
        def opener(request, timeout):
            if request.get_method() == "GET":
                return Response({"value":"x" * 200})
            return Response({"accepted":False,"error":"OIDC_WORKFLOW_REJECTED","secret":"must-not-leak"})
        with self.assertRaises(BrokerMarketFeedError) as raised:
            ingest_quote_batch(
                [quote()],
                captured_at_ms=1790000000000,
                trade_date=20261207,
                environ={
                    "ACTIONS_ID_TOKEN_REQUEST_URL":"https://token.actions.test/",
                    "ACTIONS_ID_TOKEN_REQUEST_TOKEN":"actions-secret"
                },
                opener=opener,
            )
        message = str(raised.exception)
        self.assertIn("OIDC_WORKFLOW_REJECTED", message)
        self.assertNotIn("must-not-leak", message)
        self.assertNotIn("actions-secret", message)


    def test_ingest_403_exposes_only_safe_cloudflare_response_metadata(self):
        def opener(request, timeout):
            if request.get_method() == "GET":
                return Response({"value": "x" * 200})
            raise urllib.error.HTTPError(
                request.full_url, 403, "Forbidden",
                {
                    "CF-Ray": "a702fbbae831e762-IAD",
                    "Server": "cloudflare",
                    "Content-Type": "text/html; charset=UTF-8",
                },
                io.BytesIO(b"<html>private challenge content</html>")
            )
        with self.assertRaises(BrokerMarketFeedError) as raised:
            ingest_quote_batch(
                [quote()],
                captured_at_ms=1790000000000,
                trade_date=20261207,
                environ={
                    "ACTIONS_ID_TOKEN_REQUEST_URL": "https://token.actions.test/",
                    "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "actions-secret",
                },
                opener=opener,
            )
        message = str(raised.exception)
        self.assertIn("BROKER_FEED_HTTP_403", message)
        self.assertIn("CF_RAY_A702FBBAE831E762_IAD", message)
        self.assertIn("SERVER_CLOUDFLARE", message)
        self.assertIn("CONTENT_TYPE_TEXT_HTML", message)
        self.assertNotIn("challenge content", message)
        self.assertNotIn("actions-secret", message)

    def test_fetch_broker_universe_uses_isin_fallback_for_unmapped_session_rows(self):
        def opener(request, timeout):
            self.assertIn("/session-universe?limit=1000", request.full_url)
            return Response({
                "trade_date": 20261229,
                "rows": [
                    {
                        "isin":"IRO1TEST0001","symbol":"نمونه",
                        "tsetmc_ins_code":"123456","trade_date":20261229,
                        "tsetmc_event_date":20261229,"tsetmc_event_time":95930,
                        "market_watch_age_seconds":30,
                        "traded_value_rial":1000,"traded_shares":50,
                        "last_price":1200,"market_class":"equity"
                    },
                    {
                        "isin":"IRO1OTHER0002","symbol":"صندوق بدون کد",
                        "tsetmc_ins_code":None,"trade_date":20261229,
                        "traded_value_rial":900,"traded_shares":40,
                        "last_price":1100,"market_class":"fixed_income"
                    }
                ]
            })
        result = fetch_broker_universe(20261230, opener=opener)
        self.assertEqual(result["trade_date"], 20261229)
        self.assertEqual(result["row_count"], 2)
        self.assertEqual(result["rows"][0]["ins_code"], "123456")
        self.assertEqual(result["rows"][1]["ins_code"], "IRO1OTHER0002")
        self.assertEqual(result["rows"][1]["broker_isin"], "IRO1OTHER0002")
        self.assertEqual(result["purpose"], "HISTORICAL_UNIVERSE_DISCOVERY_ONLY")

    def test_zero_turnover_or_volume_is_allowed_as_history_not_signal(self):
        zero_value = build_quote_payload(
            [quote(traded_value_rial=0)],
            captured_at_ms=1790000000000,
            trade_date=20261207,
        )
        zero_volume = build_quote_payload(
            [quote(traded_shares=0)],
            captured_at_ms=1790000000000,
            trade_date=20261207,
        )
        self.assertEqual(zero_value["quotes"][0]["traded_value_rial"], 0)
        self.assertEqual(zero_volume["quotes"][0]["traded_shares"], 0)

if __name__ == "__main__":
    unittest.main()
