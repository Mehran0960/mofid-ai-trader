import unittest
from mofid.short_horizon_scalper import Quote, evaluate_scalper

class ShortHorizonScalperTests(unittest.TestCase):
    def series(self, prices, start=1_000_000):
        return [Quote(start+i*900, p, 0.2) for i,p in enumerate(prices)]

    def test_rejects_stale_quotes(self):
        q=self.series([100,100,100,100,100])
        result=evaluate_scalper(q, now=q[-1].timestamp+2000, market_class="equity",
                                cash_rial=10_000_000, quantity=0, average_cost=0)
        self.assertEqual(result.reason,"STALE_OR_FUTURE_QUOTE")

    def test_excludes_fixed_income(self):
        q=self.series([100,100,100,100,100])
        result=evaluate_scalper(q, now=q[-1].timestamp, market_class="fixed_income",
                                cash_rial=10_000_000, quantity=0, average_cost=0)
        self.assertEqual(result.reason,"ASSET_CLASS_NOT_ENABLED")

    def test_waits_for_baseline(self):
        q=self.series([100,99])
        result=evaluate_scalper(q, now=q[-1].timestamp, market_class="equity",
                                cash_rial=10_000_000, quantity=0, average_cost=0)
        self.assertEqual(result.reason,"INSUFFICIENT_INTRADAY_BASELINE")

    def test_partial_profit_is_cost_aware(self):
        q=self.series([100,100,100,100,102])
        result=evaluate_scalper(q, now=q[-1].timestamp, market_class="equity",
                                cash_rial=0, quantity=90, average_cost=100)
        self.assertEqual(result.action,"SELL")
        self.assertEqual(result.quantity,30)

    def test_never_returns_live_authorization(self):
        q=self.series([100,100,100,100,100])
        result=evaluate_scalper(q, now=q[-1].timestamp, market_class="equity",
                                cash_rial=10_000_000, quantity=0, average_cost=0)
        self.assertNotIn(result.action, {"SUBMIT","LIVE_ORDER"})

if __name__ == "__main__":
    unittest.main()
