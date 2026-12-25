import unittest

from mofid.account_snapshot_security import summarise_conditional_order_page


class ConditionalOrderPrivacyTests(unittest.TestCase):
    def test_summary_retains_only_status_route_and_counts(self):
        probe = {
            "status": "REDIRECTED",
            "path": "/main-menu(sidebar-menu/conditional)",
            "title": "Private account title with balance 123456",
            "controls": [
                {
                    "data_cy": "order-list-item-container-7658567",
                    "button_text": "نماد محرمانه خرید آفلاین 66 قیمت 16,147",
                },
                {
                    "data_cy": "order-list-item-container-7658565",
                    "button_text": "نماد دوم خرید آفلاین 16 قیمت 68,350",
                },
                {
                    "data_cy": "portfolio-menu-icon",
                    "button_text": "پرتفوی",
                },
                {
                    "data_cy": "order-list-item-container-7658567",
                    "button_text": "duplicate row must not increase count",
                },
            ],
            "links": [
                {"text": "نماد محرمانه", "path": "/symbol/private"},
            ],
        }
        summary = summarise_conditional_order_page(probe)
        self.assertEqual(summary, {
            "status": "REDIRECTED",
            "path": "/main-menu(sidebar-menu/conditional)",
            "control_count": 4,
            "link_count": 1,
            "order_item_count": 2,
        })
        rendered = repr(summary)
        for private_fragment in (
            "Private account title",
            "123456",
            "نماد محرمانه",
            "7658567",
            "16,147",
            "68,350",
            "button_text",
        ):
            self.assertNotIn(private_fragment, rendered)

    def test_unrecognised_paths_are_reduced_to_other(self):
        summary = summarise_conditional_order_page({
            "status": "LOADED",
            "path": "/account/private/123456",
            "controls": [],
            "links": [],
        })
        self.assertEqual(summary["path"], "OTHER")
        self.assertNotIn("123456", repr(summary))

    def test_invalid_input_fails_to_empty_summary(self):
        summary = summarise_conditional_order_page(None)
        self.assertEqual(summary, {
            "status": "UNKNOWN",
            "path": "OTHER",
            "control_count": 0,
            "link_count": 0,
            "order_item_count": 0,
        })


if __name__ == "__main__":
    unittest.main()
