import unittest

from mofid.offline_frontend_probe import extract_frontend_order_routes, extract_offline_code_hints


class OfflineFrontendRouteTests(unittest.TestCase):
    def test_extracts_only_order_or_offline_route_literals(self):
        source = """
          const active = "/algo/api/offline/order/active";
          const create = "/algo/api/offline/order";
          const cancel = "/algo/api/offline/order/cancel";
          const money = "/easy/api/money";
          api.post(create, payload);
          client.delete(cancel);
          http.get(active);
        """
        rows = extract_frontend_order_routes(source, asset_path="/assets/app.js")
        paths = {row["path"] for row in rows}
        self.assertIn("/algo/api/offline/order/active", paths)
        self.assertIn("/algo/api/offline/order", paths)
        self.assertIn("/algo/api/offline/order/cancel", paths)
        self.assertNotIn("/easy/api/money", paths)
        by_path = {row["path"]: row["method_hints"] for row in rows}
        self.assertIn("POST", by_path["/algo/api/offline/order"])
        self.assertIn("DELETE", by_path["/algo/api/offline/order/cancel"])

    def test_does_not_emit_arbitrary_string_values_or_query_parameters(self):
        source = """
          const url = "/algo/api/order/active?secret=SHOULD_NOT_APPEAR";
          const title = "My private title";
        """
        rows = extract_frontend_order_routes(source)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["path"], "/algo/api/order/active")
        self.assertNotIn("SHOULD_NOT_APPEAR", repr(rows))
        self.assertNotIn("My private title", repr(rows))

    def test_empty_or_non_source_input_returns_empty(self):
        self.assertEqual(extract_frontend_order_routes(""), [])
        self.assertEqual(extract_frontend_order_routes(None), [])


    def test_extracts_bounded_offline_submission_contract_context(self):
        source = (
            'const x={offlineUrl:this.mtsPath+this.apiUrls.offline,'
            'offlineHistoryUrl:this.mtsPath+this.apiUrls.offlineHistory};'
            'function submitOffline(){return client.post(offlineUrl, payload)}'
        )
        rows = extract_offline_code_hints(source, asset_path="/main.js")
        terms = {row["term"] for row in rows}
        self.assertIn("offlineUrl", terms)
        self.assertIn("offlineHistoryUrl", terms)
        self.assertLessEqual(len(rows), 30)
        self.assertTrue(all(len(row["context"]) <= 1500 for row in rows))
        self.assertTrue(all(row["asset_path"] == "/main.js" for row in rows))

    def test_offline_context_empty_input(self):
        self.assertEqual(extract_offline_code_hints(""), [])
        self.assertEqual(extract_offline_code_hints(None), [])


if __name__ == "__main__":
    unittest.main()
