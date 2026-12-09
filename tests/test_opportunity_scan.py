import unittest
from datetime import datetime
from zoneinfo import ZoneInfo
from mofid.opportunity_scan import build_opportunity_report

TEHRAN=ZoneInfo("Asia/Tehran")
NOW=datetime(2026,12,9,10,0,tzinfo=TEHRAN)


def history_rows(*,symbols=20,samples=9,now=NOW,age_seconds=0):
    rows=[]; base=now.timestamp()-4*3600
    for i in range(samples):
        timestamp=base+i*(4*3600/max(1,samples-1))
        if i==samples-1: timestamp-=age_seconds
        price=100.0+i*0.8; value=1_000_000_000+i*1_000_000_000
        for j in range(symbols):
            rows.append({"captured_at_ms":int(timestamp*1000),"trade_date":20261209,
                "isin":f"ISIN{j:03d}","symbol":f"SYMBOL{j:03d}","market_class":"equity",
                "last_price":price,"close_price":100.0,"traded_value_rial":value,
                "traded_shares":100000,"best_bid":price*0.999,"best_ask":price*1.001,
                "tsetmc_ins_code":f"{j+100000:06d}"})
    return rows


class OpportunityScanTests(unittest.TestCase):
    def test_persistent_history_rebuilds_baseline_and_ranks_three(self):
        report=build_opportunity_report(history_rows(),now=NOW)
        self.assertEqual(report["status"],"QUALIFIED_WATCHLIST_READY")
        self.assertGreaterEqual(report["samples_replayed"],20*6)
        self.assertEqual(len(report["top_opportunities"]),3)
        self.assertTrue(all(x["execution_authorized"] is False and x["live_execution_allowed"] is False
            and x["evidence_status"]=="NOT_BACKTEST_VALIDATED" for x in report["top_opportunities"]))

    def test_no_history_never_generates_candidate(self):
        report=build_opportunity_report([])
        self.assertEqual(report["status"],"NO_HISTORY"); self.assertEqual(report["top_opportunities"],[])

    def test_stale_latest_quotes_are_not_promoted(self):
        report=build_opportunity_report(history_rows(age_seconds=30*60),now=NOW)
        self.assertEqual(report["status"],"NO_FRESH_QUOTES"); self.assertEqual(report["top_opportunities"],[])

    def test_closed_market_has_no_current_shortlist(self):
        closed=datetime(2026,12,9,20,0,tzinfo=TEHRAN)
        report=build_opportunity_report(history_rows(now=closed),now=closed)
        self.assertEqual(report["status"],"LOCAL_MARKETS_CLOSED"); self.assertEqual(report["top_opportunities"],[])

    def test_insufficient_breadth_does_not_pad_top_three(self):
        report=build_opportunity_report(history_rows(symbols=8),now=NOW)
        self.assertNotEqual(report["status"],"QUALIFIED_WATCHLIST_READY")
        self.assertEqual(report["top_opportunities"],[])

    def test_naive_datetime_is_rejected(self):
        with self.assertRaises(ValueError): build_opportunity_report([],now=datetime(2026,12,9,10,0))


if __name__=="__main__": unittest.main()
