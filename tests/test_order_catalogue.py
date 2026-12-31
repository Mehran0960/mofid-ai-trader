import unittest

from mofid.order_catalogue import load_active_probe_symbols, safe_ticket_diagnostics
from mofid.order_form_probe import get_catalogue_probe_symbol


class OrderCatalogueTests(unittest.TestCase):
    def test_authenticated_catalogue_probe_selects_an_active_equity(self):
        class Response:
            status = 200

            def json(self):
                return {
                    "symbols": [
                        {
                            "symbolIsin": "IR0000000001",
                            "symbolName": "نماد سهام آزمایشی",
                            "marketName": "بورس تهران",
                            "isActive": True,
                        },
                        {
                            "symbolIsin": "IR0000000002",
                            "symbolName": "غیرفعال",
                            "marketName": "بورس تهران",
                            "isActive": False,
                        },
                    ]
                }

        class RequestContext:
            def __init__(self):
                self.calls = []

            def post(self, url, **kwargs):
                self.calls.append((url, kwargs))
                return Response()

        class Context:
            def __init__(self):
                self.request = RequestContext()

        context = Context()
        symbols, status = load_active_probe_symbols(context, "x" * 100)
        self.assertEqual(status, "OK")
        self.assertEqual(len(symbols), 2)
        self.assertEqual(get_catalogue_probe_symbol(symbols), "نماد سهام آزمایشی")
        self.assertEqual(len(context.request.calls), 1)
        self.assertIn("/symbols/api/symbols/all", context.request.calls[0][0])

    def test_catalogue_probe_fails_closed_without_auth(self):
        class Context:
            class Request:
                def post(self, *args, **kwargs):
                    raise AssertionError("request must not be sent")

            request = Request()

        symbols, status = load_active_probe_symbols(Context(), "")
        self.assertEqual(symbols, [])
        self.assertEqual(status, "CATALOGUE_AUTH_UNAVAILABLE")


    def test_ticket_diagnostics_discard_dynamic_button_and_label_text(self):
        controls = safe_ticket_diagnostics([
            {
                "tag": "div",
                "button_text": "عیار ۰ سهم 749,091",
                "label_text": "قیمت 612,893",
                "placeholder": "قیمت ۴۵۰۰۰",
                "data_cy": "order-form-header-symbol-name",
            },
            {
                "tag": "button",
                "button_text": "عادی",
                "class_name": "order-form-buy-tab active",
            },
        ])
        self.assertEqual(controls[0]["button_text"], "")
        self.assertEqual(controls[0]["label_text"], "")
        self.assertEqual(controls[0]["placeholder"], "")
        self.assertEqual(controls[1]["button_text"], "عادی")
        self.assertNotIn("749,091", str(controls))
        self.assertNotIn("612,893", str(controls))


    def test_ticket_diagnostics_never_preserve_live_values(self):
        controls = safe_ticket_diagnostics([
            {
                "tag": "input",
                "name": "price",
                "placeholder": "قیمت",
                "min_attribute": "1000",
                "value": "45000",
                "token": "secret",
            }
        ])
        self.assertEqual(len(controls), 1)
        self.assertEqual(controls[0]["min_attribute"], "1000")
        self.assertNotIn("value", controls[0])
        self.assertNotIn("token", controls[0])


if __name__ == "__main__":
    unittest.main()
