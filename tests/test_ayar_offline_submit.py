import unittest

from mofid.ayar_offline_draft import _read_ayar_order_constraints
from mofid.ayar_offline_submit import validate_one_unit_order
from mofid.ui_offline_order_submission import (
    _parse_ui_positive_integer,
    OfflineOrderPreparationError,
)


ISIN = "IR0TEST00001"


class FakeResponse:
    status = 200

    def json(self):
        return {"marketData": [{
            "symbolIsin": ISIN,
            "lowAllowedPrice": 600000,
            "highAllowedPrice": 700000,
            "minValidBuyVolume": 1,
            "maxValidBuyVolume": 1000,
            "priceTickSize": 100,
            "bestBuyPrice": 999999,
            "lastTradedPrice": 888888,
        }]}


class FakeRequest:
    def __init__(self):
        self.last_url = None

    def post(self, url, **kwargs):
        self.last_url = url
        return FakeResponse()


class FakeContext:
    def __init__(self):
        self.request = FakeRequest()


class AyarOfflineSubmitTests(unittest.TestCase):
    def setUp(self):
        self.constraints = {
            "low_allowed_price": 600000,
            "high_allowed_price": 700000,
            "min_quantity": 1,
            "max_quantity": 1000,
            "price_tick_size": 100,
        }

    def test_ui_price_parser_accepts_persian_digits_and_separators(self):
        self.assertEqual(_parse_ui_positive_integer("۶۵۳٬۵۰۰", error_code="BAD"), 653500)
        self.assertEqual(_parse_ui_positive_integer("653,500", error_code="BAD"), 653500)

    def test_ui_price_parser_rejects_empty_zero_and_ambiguous_decimal(self):
        for value in ("", "۰", "653500.0", "not-a-price"):
            with self.subTest(value=value):
                with self.assertRaises(OfflineOrderPreparationError):
                    _parse_ui_positive_integer(value, error_code="BAD")

    def test_order_limits_reader_does_not_return_any_reference_price(self):
        context = FakeContext()
        result = _read_ayar_order_constraints(context, "x" * 100, ISIN)
        self.assertEqual(result, self.constraints)
        self.assertTrue(context.request.last_url.endswith("/symbols/api/marketdata/v2"))
        self.assertNotIn("preferred_price_rial", result)

    def test_exactly_one_unit_uses_only_prefilled_price_and_fee_buffer(self):
        self.assertEqual(
            validate_one_unit_order(
                price_rial=653500,
                buying_power_rial=700000,
                constraints=self.constraints,
            ),
            (1, 653500, 660035),
        )

    def test_one_unit_rejected_below_minimum_lot_or_above_maximum(self):
        with self.assertRaisesRegex(ValueError, "ONE_UNIT_NOT_ALLOWED"):
            validate_one_unit_order(
                price_rial=653500,
                buying_power_rial=700000,
                constraints={**self.constraints, "min_quantity": 2},
            )
        with self.assertRaisesRegex(ValueError, "ONE_UNIT_NOT_ALLOWED"):
            validate_one_unit_order(
                price_rial=653500,
                buying_power_rial=700000,
                constraints={**self.constraints, "max_quantity": 0},
            )

    def test_one_unit_rejected_for_price_band_tick_or_cash(self):
        with self.assertRaisesRegex(ValueError, "PREFILLED_PRICE_OUTSIDE"):
            validate_one_unit_order(
                price_rial=750000,
                buying_power_rial=800000,
                constraints=self.constraints,
            )
        with self.assertRaisesRegex(ValueError, "TICK_MISMATCH"):
            validate_one_unit_order(
                price_rial=653550,
                buying_power_rial=800000,
                constraints=self.constraints,
            )
        with self.assertRaisesRegex(ValueError, "INSUFFICIENT_AVAILABLE"):
            validate_one_unit_order(
                price_rial=653500,
                buying_power_rial=660034,
                constraints=self.constraints,
            )


if __name__ == "__main__":
    unittest.main()
