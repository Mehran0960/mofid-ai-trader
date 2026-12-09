import unittest

from mofid.opportunity_policy import select_top_opportunities


def candidate(symbol, edge=2.0, rr=2.0, **overrides):
    values={
        "symbol":symbol, "strategy":"breakout_20", "paper_eligible":True,
        "market_regime":"BULL", "history_bars":150, "signal_score":80,
        "target_net_pct":edge, "entry_min":99.0, "entry_max":100.0,
        "stop_reference":96.0, "target_reference":100.0+rr*4.0,
    }
    values.update(overrides)
    return values


class OpportunityPolicyTests(unittest.TestCase):
    def test_returns_at_most_three_ranked_opportunities(self):
        rows=[candidate("A",2.0),candidate("B",3.0),candidate("C",1.5),candidate("D",4.0)]
        result=select_top_opportunities(rows)
        self.assertEqual(len(result),3)
        self.assertEqual([x["symbol"] for x in result],["D","B","A"])
        self.assertEqual([x["opportunity_rank"] for x in result],[1,2,3])

    def test_does_not_fill_three_slots_with_unqualified_candidates(self):
        rows=[
            candidate("research",paper_eligible=False),
            candidate("poor-rr",rr=0.5),
            candidate("zero-edge",edge=0.0),
        ]
        self.assertEqual(select_top_opportunities(rows),[])

    def test_rejects_bad_regime_short_history_and_invalid_prices(self):
        rows=[
            candidate("bear",market_regime="BEAR"),
            candidate("short",history_bars=50),
            candidate("bad-band",entry_max=0),
            candidate("bad-stop",stop_reference=100),
            candidate("bad-target",target_reference=100),
        ]
        self.assertEqual(select_top_opportunities(rows),[])

    def test_never_authorizes_order_submission(self):
        result=select_top_opportunities([candidate("A")])[0]
        self.assertFalse(result["live_execution_allowed"])
        self.assertFalse(result["order_authorized"])
        self.assertEqual(result["execution_state"],"PAPER_REVALIDATION_ONLY")

    def test_limit_cannot_exceed_three(self):
        with self.assertRaises(ValueError):
            select_top_opportunities([],limit=4)


if __name__=="__main__":
    unittest.main()
