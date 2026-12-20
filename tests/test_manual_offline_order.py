import unittest

from mofid.manual_offline_order import (
    EXPECTED_ISIN,
    available_buying_power_rial,
    select_ayar_symbol,
    validate_manual_intent,
)


class ManualOfflineOrderTests(unittest.TestCase):
    def test_selects_exact_active_ayar_isin(self):
        row = {
            "symbolIsin": EXPECTED_ISIN,
            "symbolName": "عیار",
            "symbolTitle": "صندوق سرمایه‌گذاری عیار",
            "isActive": True,
        }
        selected = select_ayar_symbol({"symbols": [row]})
        self.assertEqual(selected["broker_symbol_name"], "عیار")

    def test_rejects_missing_inactive_or_ambiguous_symbol(self):
        inactive = {
            "symbolIsin": EXPECTED_ISIN,
            "symbolName": "عیار",
            "isActive": False,
        }
        with self.assertRaisesRegex(ValueError, "NOT_UNIQUE"):
            select_ayar_symbol({"symbols": [inactive]})
        with self.assertRaisesRegex(ValueError, "NOT_UNIQUE"):
            select_ayar_symbol({"symbols": [
                dict(inactive, isActive=True),
                dict(inactive, isActive=True),
            ]})

    def test_reads_only_cash_fields_not_credit_and_parses_formatted_values(self):
        self.assertEqual(
            available_buying_power_rial({
                "buyPowerT0": "1,000,000",
                "buyPowerT1": "2,000,000.0",
                "t0": 1_500_000,
                "credit": 99_000_000,
            }),
            2_000_000,
        )

    def test_allows_exact_four_unit_order_with_funds_and_etf_minimum(self):
        notional, required = validate_manual_intent(
            quantity=4,
            price_rial=653_490,
            buying_power_rial=3_000_000,
        )
        self.assertEqual(notional, 2_613_960)
        self.assertEqual(required, 2_640_100)

    def test_rejects_wrong_quantity_price_and_insufficient_funds(self):
        with self.assertRaisesRegex(ValueError, "FOUR_UNIT"):
            validate_manual_intent(
                quantity=5,
                price_rial=653_490,
                buying_power_rial=3_000_000,
            )
        with self.assertRaisesRegex(ValueError, "PRICE_OUTSIDE"):
            validate_manual_intent(
                quantity=4,
                price_rial=900_000,
                buying_power_rial=3_000_000,
            )
        with self.assertRaisesRegex(ValueError, "INSUFFICIENT"):
            validate_manual_intent(
                quantity=4,
                price_rial=653_490,
                buying_power_rial=2_600_000,
            )


if __name__ == "__main__":
    unittest.main()
