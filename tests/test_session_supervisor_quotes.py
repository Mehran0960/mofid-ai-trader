import unittest
from unittest.mock import Mock

from mofid.session_supervisor import fetch_easytrader_quote_batch


class FakeResponse:
    status = 200
    def __init__(self, payload): self._payload = payload
    def json(self): return self._payload


class FakeRequest:
    def __init__(self, payload): self.payload=payload; self.calls=[]
    def post(self, url, **kwargs):
        self.calls.append((url,kwargs))
        return FakeResponse(self.payload)


class FakeContext:
    def __init__(self, payload): self.request=FakeRequest(payload)


class SessionSupervisorQuoteTests(unittest.TestCase):
    def test_includes_broker_price_and_volume_limits(self):
        isin="IR0TEST00001"
        context=FakeContext([{
            "symbolIsin":isin,
            "lastTradedPrice":1030,
            "closingPrice":1020,
            "totalTradeValue":100000000,
            "totalNumberOfSharesTraded":5000,
            "bestBuyPrice":1025,
            "bestSellPrice":1030,
            "lowAllowedPrice":918,
            "highAllowedPrice":1122,
            "minValidBuyVolume":1,
            "maxValidBuyVolume":5000,
            "minValidSellVolume":1,
            "maxValidSellVolume":3200,
            "priceTickSize":1,
            "minDailyTradedPrice":918,
            "maxDailyTradedPrice":1122,
            "symbolState":"A",
        }])
        result=fetch_easytrader_quote_batch(context,"a"*80,[{
            "isin":isin,"name":"نمونه","market_class":"equity"
        }])
        self.assertEqual(result["status"],"OK")
        row=result["observations"][0]
        self.assertEqual(row["low_allowed_price"],918)
        self.assertEqual(row["high_allowed_price"],1122)
        self.assertEqual(row["max_valid_buy_volume"],5000)
        self.assertEqual(row["max_valid_sell_volume"],3200)
        self.assertTrue(row["buy_volume_limit_confirmed"])
        self.assertTrue(row["sell_volume_limit_confirmed"])

    def test_portfolio_probe_can_keep_zero_turnover_reference_quotes(self):
        isin = "IR0TEST00002"
        context = FakeContext([{
            "symbolIsin": isin,
            "lastTradedPrice": 653500,
            "closingPrice": 653500,
            "totalTradeValue": 0,
            "totalNumberOfSharesTraded": 0,
            "bestBuyPrice": 653400,
            "bestSellPrice": 653600,
        }])
        skipped = fetch_easytrader_quote_batch(
            context, "a" * 80,
            [{"isin": isin, "name": "صندوق عیار", "market_class": "gold_silver"}],
        )
        self.assertEqual(skipped["observations"], [])

        included = fetch_easytrader_quote_batch(
            context, "a" * 80,
            [{"isin": isin, "name": "صندوق عیار", "market_class": "gold_silver"}],
            include_zero_turnover=True,
        )
        self.assertEqual(included["status"], "OK")
        self.assertEqual(len(included["observations"]), 1)
        self.assertEqual(included["observations"][0]["traded_value_rial"], 0)

    def test_missing_or_invalid_broker_limits_remain_unverified(self):
        isin="IR0TEST00001"
        context=FakeContext([{
            "symbolIsin":isin,
            "lastTradedPrice":1030,
            "closingPrice":1020,
            "totalTradeValue":100000000,
            "totalNumberOfSharesTraded":5000,
        }])
        result=fetch_easytrader_quote_batch(context,"a"*80,[{
            "isin":isin,"name":"نمونه","market_class":"equity"
        }])
        row=result["observations"][0]
        self.assertIsNone(row["max_valid_buy_volume"])
        self.assertIsNone(row["max_valid_sell_volume"])
        self.assertFalse(row["buy_volume_limit_confirmed"])
        self.assertFalse(row["sell_volume_limit_confirmed"])


if __name__ == "__main__":
    unittest.main()
