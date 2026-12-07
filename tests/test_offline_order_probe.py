import unittest

from mofid.offline_order_probe import (
    OFFLINE_ORDER_READ_PATHS,
    probe_offline_order_endpoints,
    summarise_order_response,
    extract_offline_order_rows,
    offline_order_ids,
    read_active_offline_order_rows,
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


    def test_extracts_only_whitelisted_offline_order_identity_fields(self):
        payload = {"orderItemDto": [{
            "draftId": 12345, "parentId": 9, "draftState": "ACTIVE",
            "state": "PENDING", "symbolIsin": "IRTEST00001", "side": "BUY",
            "sentDatetime": "2026-12-08T00:00:00", "descriptionCode": "OFFLINE",
            "price": "12000", "volume": 25, "volumeDone": 0,
            "privateField": "MUST_NOT_ESCAPE",
        }]}
        rows = extract_offline_order_rows(payload)
        self.assertEqual(rows[0]["draft_id"], "12345")
        self.assertEqual(rows[0]["price"], 12000)
        self.assertEqual(rows[0]["volume"], 25)
        self.assertNotIn("privateField", rows[0])
        self.assertNotIn("MUST_NOT_ESCAPE", repr(rows))
        self.assertEqual(offline_order_ids(rows), {"12345"})

    def test_rejects_malformed_or_missing_offline_rows(self):
        self.assertEqual(extract_offline_order_rows(None), [])
        self.assertEqual(extract_offline_order_rows({"orderItemDto": {}}), [])
        self.assertEqual(offline_order_ids([{}, {"draft_id": ""}]), set())


    def test_summary_exposes_only_side_and_state_enum_hints(self):
        payload = {"orderItemDto": [{
            "draftId": "PRIVATE-ID", "side": "1", "state": "PENDING",
            "draftState": "ACTIVE", "descriptionCode": "OFFLINE",
            "price": 123456, "volume": 4,
        }]}
        summary = summarise_order_response(OFFLINE_ORDER_READ_PATHS[0], 200, payload)
        self.assertEqual(summary["row_enum_values"]["side"], ["1"])
        self.assertEqual(summary["row_enum_values"]["state"], ["PENDING"])
        self.assertNotIn("PRIVATE-ID", repr(summary))
        self.assertNotIn("123456", repr(summary))


    def test_active_offline_order_reader_uses_only_get_and_returns_allowlisted_rows(self):
        class Response:
            status = 200
            def json(self):
                return {"orderItemDto": [{
                    "draftId": 99, "symbolIsin": "IRTEST00001", "side": 0,
                    "price": 12000, "volume": 8, "volumeDone": 0,
                    "private": "do-not-retain",
                }]}
        class Request:
            def __init__(self): self.calls=[]
            def get(self, url, **kwargs):
                self.calls.append((url, kwargs))
                return Response()
        request = Request()
        rows = read_active_offline_order_rows(request, "t" * 100)
        self.assertEqual(len(request.calls), 1)
        self.assertTrue(request.calls[0][0].endswith("/algo/api/offline/order/active"))
        self.assertEqual(rows[0]["draft_id"], "99")
        self.assertNotIn("private", rows[0])

    def test_active_offline_order_reader_fails_closed_without_auth(self):
        class Request:
            def get(self, *args, **kwargs):
                raise AssertionError("must not call network")
        with self.assertRaisesRegex(RuntimeError, "AUTH_UNAVAILABLE"):
            read_active_offline_order_rows(Request(), "")


if __name__ == "__main__":
    unittest.main()
