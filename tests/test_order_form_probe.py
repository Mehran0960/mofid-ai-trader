import unittest

from mofid.order_form_probe import (
    find_offline_related_controls,
    get_catalogue_probe_symbol,
    get_catalogue_probe_symbol_for_class,
    _active_order_mode_confirmed,
    sanitise_visible_ticket_control,
)


class OrderFormProbeMetadataTests(unittest.TestCase):
    def test_detects_persian_offline_and_conditional_controls(self):
        controls = [
            {"tag": "button", "button_text": "سفارش آفلاین"},
            {"tag": "input", "name": "validityDate"},
            {"tag": "button", "button_text": "ثبت سفارش"},
        ]
        found = find_offline_related_controls(controls)
        self.assertEqual(len(found), 2)

    def test_ordinary_price_and_quantity_fields_are_not_offline_controls(self):
        controls = [
            {"tag": "input", "name": "price", "placeholder": "قیمت"},
            {"tag": "input", "name": "quantity", "placeholder": "تعداد"},
            {"tag": "button", "button_text": "خرید"},
        ]
        self.assertEqual(find_offline_related_controls(controls), ())

    def test_probe_symbol_prefers_active_cash_market_and_skips_inactive_rows(self):
        symbols = [
            {"name": "سهم غیرفعال", "market_class": "equity", "is_active": False},
            {"name": "صندوق طلا", "market_class": "gold_silver", "is_active": True},
            {"name": "سهم فعال", "market_class": "equity", "is_active": True},
            {"name": "درآمد ثابت", "market_class": "fixed_income", "is_active": True},
        ]
        self.assertEqual(get_catalogue_probe_symbol(symbols, 0), "سهم فعال")
        self.assertEqual(get_catalogue_probe_symbol(symbols, 1), "صندوق طلا")
        self.assertEqual(get_catalogue_probe_symbol(symbols, 2), "درآمد ثابت")
        self.assertIsNone(get_catalogue_probe_symbol(symbols, 3))

    def test_visible_ticket_metadata_keeps_min_max_step_without_input_values(self):
        clean = sanitise_visible_ticket_control(
            {
                "tag": "input",
                "type": "number",
                "name": "price",
                "min_attribute": "1000",
                "max_attribute": "50000",
                "step_attribute": "10",
                "value": "12345",
                "secret": "not-allowed",
            },
            side="BUY",
        )
        self.assertEqual(clean["min_attribute"], "1000")
        self.assertEqual(clean["max_attribute"], "50000")
        self.assertEqual(clean["step_attribute"], "10")
        self.assertNotIn("value", clean)
        self.assertNotIn("secret", clean)
        self.assertEqual(clean["side"], "BUY")

    def test_ticket_metadata_rejects_invalid_rows_and_sides(self):
        self.assertIsNone(sanitise_visible_ticket_control(None, side="BUY"))
        self.assertIsNone(sanitise_visible_ticket_control({"tag": "input"}, side="UNKNOWN"))


    def test_probe_symbol_can_select_an_exact_extended_market_class(self):
        symbols = [
            {"name": "صندوق سهامی", "market_class": "equity", "is_active": True},
            {"name": "صندوق درآمد ثابت", "market_class": "fixed_income", "is_active": True},
            {"name": "صندوق املاک", "market_class": "extended_fund", "is_active": True},
            {"name": "صندوق غیرفعال", "market_class": "extended_fund", "is_active": False},
        ]
        self.assertEqual(
            get_catalogue_probe_symbol_for_class(symbols, "extended_fund"),
            "صندوق املاک",
        )
        self.assertEqual(
            get_catalogue_probe_symbol_for_class(symbols, "fixed_income"),
            "صندوق درآمد ثابت",
        )
        self.assertIsNone(get_catalogue_probe_symbol_for_class(symbols, "gold_silver"))
        self.assertIsNone(get_catalogue_probe_symbol_for_class(symbols, "extended_fund", -1))

    def test_online_mode_probe_requires_one_active_ordinary_tab_per_side(self):
        controls = [
            {
                "button_text": "عادی",
                "class_name": "order-form-buy-tab tab-button active",
                "disabled": "false",
            },
            {
                "button_text": "آفلاین",
                "class_name": "order-form-buy-tab tab-button",
                "disabled": "false",
            },
            {
                "button_text": "عادی",
                "class_name": "order-form-sell-tab tab-button active",
                "disabled": "false",
            },
        ]
        self.assertTrue(_active_order_mode_confirmed(controls, side="BUY", label="عادی"))
        self.assertTrue(_active_order_mode_confirmed(controls, side="SELL", label="عادی"))
        self.assertFalse(_active_order_mode_confirmed(controls, side="BUY", label="آفلاین"))
        self.assertFalse(_active_order_mode_confirmed(controls + [controls[0]], side="BUY", label="عادی"))

    def test_probe_symbol_rejects_negative_rank(self):
        self.assertIsNone(get_catalogue_probe_symbol([], -1))


if __name__ == "__main__":
    unittest.main()
