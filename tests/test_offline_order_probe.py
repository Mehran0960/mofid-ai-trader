import unittest

from mofid.offline_order_probe import (
    OFFLINE_ORDER_READ_PATHS,
    probe_offline_order_endpoints,
    summarise_order_response,
)


class OfflineOrderProbeTests(unittest.TestCase):
    def test_summary_keeps_schema_but_never_order_values(self):
        payload = {
            "orders": [
                {
                    "order": {
                        "id": "PRIVATE-ID",
                        "symbolName": "PRIVATE-SYMBOL",
                        "quantity": 123,
                        "status": "ACTIVE",
                    }
                }
            ],
            "success": True,
        }
        summary = summarise_order_response(
            OFFLINE_ORDER_READ_PATHS[0], 200, payload
        )
        self.assertEqual(summary["method"], "GET")
        self.assertEqual(summary["http_status"], 200)
        self.assertEqual(summary["top_level_keys"], ["orders", "success"])
        self.assertEqual(summary["list_fields"], ["orders"])
        self.assertEqual(
            summary["row_field_names"],
            ["id", "order", "quantity", "status", "symbolName"],
        )
        rendered = repr(summary)
        self.assertNotIn("PRIVATE-ID", rendered)
        self.assertNotIn("PRIVATE-SYMBOL", rendered)
        self.assertNotIn("123", rendered)

    def test_non_success_status_does_not_parse_or_expose_body(self):
        summary = summarise_order_response(
            OFFLINE_ORDER_READ_PATHS[0], 404, {"secret": "must-not-appear"}
        )
        self.assertEqual(summary["body_type"], "unavailable")
        self.assertEqual(summary["top_level_keys"], [])
        self.assertNotIn("must-not-appear", repr(summary))

    def test_probe_uses_only_get_and_reports_shapes(self):
        class Response:
            status = 200

            def json(self):
                return {"data": [], "items": []}

        class RequestContext:
            def __init__(self):
                self.calls = []

            def get(self, url, **kwargs):
                self.calls.append((url, kwargs))
                return Response()

        fake = RequestContext()
        result = probe_offline_order_endpoints(fake, "x" * 100)
        self.assertEqual(len(result), 2)
        self.assertEqual(len(fake.calls), 2)
        self.assertTrue(all(call[1]["timeout"] == 15_000 for call in fake.calls))
        self.assertTrue(all("Authorization" in call[1]["headers"] for call in fake.calls))
        self.assertEqual([item["path"] for item in result], list(OFFLINE_ORDER_READ_PATHS))
        self.assertTrue(all(item["method"] == "GET" for item in result))

    def test_missing_auth_fails_closed_without_network(self):
        class RequestContext:
            def get(self, *args, **kwargs):
                raise AssertionError("network must not be used")

        result = probe_offline_order_endpoints(RequestContext(), "")
        self.assertTrue(all(item["error_code"] == "AUTH_TOKEN_UNAVAILABLE" for item in result))


if __name__ == "__main__":
    unittest.main()
