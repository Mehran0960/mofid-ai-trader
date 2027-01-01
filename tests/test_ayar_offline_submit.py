import unittest

from mofid.ayar_offline_draft import _read_ayar_order_constraints, size_ayar_draft
from mofid.ayar_offline_submit import submit_ayar_offline_order_once
from mofid.order_execution import LiveTradingDisabled
from mofid.ui_offline_order_submission import _parse_ui_positive_integer, OfflineOrderPreparationError


ISIN = "IR0TEST00001"


class FakeResponse:
    status = 200
    def json(self):
        return {"marketData":[{
            "symbolIsin":ISIN,"lowAllowedPrice":600000,"highAllowedPrice":700000,
            "minValidBuyVolume":1,"maxValidBuyVolume":1000,"priceTickSize":100,
            "bestBuyPrice":999999,"lastTradedPrice":888888,
        }]}


class FakeRequest:
    def __init__(self): self.last_url=None
    def post(self,url,**kwargs): self.last_url=url; return FakeResponse()


class FakeContext:
    def __init__(self): self.request=FakeRequest()


class AyarOfflineSubmitTests(unittest.TestCase):
    def test_ui_price_parser_accepts_persian_digits_and_separators(self):
        self.assertEqual(_parse_ui_positive_integer("۶۵۳٬۵۰۰",error_code="BAD"),653500)
        self.assertEqual(_parse_ui_positive_integer("653,500",error_code="BAD"),653500)

    def test_ui_price_parser_rejects_empty_zero_and_ambiguous_decimal(self):
        for value in ("","۰","653500.0","not-a-price"):
            with self.subTest(value=value):
                with self.assertRaises(OfflineOrderPreparationError):
                    _parse_ui_positive_integer(value,error_code="BAD")

    def test_order_limits_reader_does_not_return_quote_price(self):
        context=FakeContext()
        result=_read_ayar_order_constraints(context,"x"*100,ISIN)
        self.assertEqual(result,{
            "low_allowed_price":600000,"high_allowed_price":700000,
            "min_quantity":1,"max_quantity":1000,"price_tick_size":100,
        })
        self.assertTrue(context.request.last_url.endswith("/symbols/api/marketdata/v2"))
        self.assertNotIn("preferred_price_rial",result)

    def test_size_uses_prefilled_rial_price_and_one_percent_buffer(self):
        values=size_ayar_draft(
            budget_toman=200000,price_rial=653500,buying_power_rial=3000000,
            low_allowed_price=600000,high_allowed_price=700000,min_quantity=1,
            max_quantity=1000,price_tick_size=100,
        )
        self.assertEqual(values,(3,1960500,1980105))

    def test_legacy_ayar_submitter_is_disabled_before_any_broker_or_ui_access(self):
        with self.assertRaisesRegex(LiveTradingDisabled,"LEGACY_AYAR_OFFLINE_SUBMIT_DISABLED"):
            submit_ayar_offline_order_once(
                object(),isin=ISIN,symbol_name="عیار",budget_toman=200000,
                buying_power_rial=3000000,constraints={},before_rows=[],
                pre_submit_validate=lambda *_:True,reconcile=lambda:[],
            )


if __name__ == "__main__":
    unittest.main()
