import unittest
import json
from datetime import datetime
from zoneinfo import ZoneInfo
from mofid.opportunity_scan import build_opportunity_report, fetch_central_intelligence_context

TEHRAN=ZoneInfo("Asia/Tehran")
NOW=datetime(2026,12,9,10,0,tzinfo=TEHRAN)


def history_rows(*,symbols=20,samples=9,now=NOW,age_seconds=0,market_class="equity"):
    rows=[]; base=now.timestamp()-4*3600-age_seconds
    for i in range(samples):
        timestamp=base+i*(4*3600/max(1,samples-1))
        trade_date=int(datetime.fromtimestamp(timestamp,TEHRAN).strftime("%Y%m%d"))
        price=100.0+i*0.8; value=1_000_000_000+i*1_000_000_000
        for j in range(symbols):
            rows.append({"captured_at_ms":int(timestamp*1000),"trade_date":trade_date,
                "isin":f"ISIN{j:03d}","symbol":f"SYMBOL{j:03d}","market_class":market_class,
                "last_price":price,"close_price":100.0,"traded_value_rial":value,
                "traded_shares":100000,"best_bid":price*0.999,"best_ask":price*1.001,
                "tsetmc_ins_code":f"{j+100000:06d}"})
    return rows


class OpportunityScanTests(unittest.TestCase):
    def test_persistent_history_rebuilds_baseline_and_ranks_three(self):
        report=build_opportunity_report(history_rows(),now=NOW)
        self.assertEqual(report["status"],"QUALIFIED_WATCHLIST_READY")
        self.assertIs(report["private_account_data_used"],False)
        self.assertIs(report["execution_authorized"],False)
        self.assertIs(report["live_orders_enabled"],False)
        self.assertGreaterEqual(report["samples_replayed"],20*6)
        self.assertEqual(len(report["top_opportunities"]),3)
        self.assertEqual(len(report["discovery_candidates"]),20)
        self.assertEqual(report["candidate_summary"]["discovery_candidates"],20)
        self.assertEqual(report["candidate_summary"]["paper_eligible"],0)
        self.assertTrue(all(x["candidate_status"]=="DISCOVERY_ONLY" and
            x["execution_authorized"] is False for x in report["discovery_candidates"]))
        self.assertTrue(all(x["execution_authorized"] is False and x["live_execution_allowed"] is False
            and x["evidence_status"]=="NOT_BACKTEST_VALIDATED" for x in report["top_opportunities"]))

    def test_no_history_never_generates_candidate(self):
        report=build_opportunity_report([])
        self.assertEqual(report["status"],"NO_HISTORY"); self.assertEqual(report["top_opportunities"],[])

    def test_stale_latest_quotes_are_not_promoted(self):
        report=build_opportunity_report(history_rows(age_seconds=30*60),now=NOW)
        self.assertEqual(report["status"],"NO_FRESH_QUOTES"); self.assertEqual(report["top_opportunities"],[])

    def test_closed_market_uses_last_session_reference_for_offline_route(self):
        closed=datetime(2026,12,9,20,0,tzinfo=TEHRAN)
        report=build_opportunity_report(history_rows(now=closed,age_seconds=2*3600),now=closed)
        self.assertEqual(report["status"],"OFFLINE_WATCHLIST_READY")
        self.assertEqual(len(report["top_opportunities"]),3)
        self.assertTrue(all(
            item["candidate_market_state"]=="CLOSED"
            and item["candidate_channel_hint"]=="offline"
            and item["offline_reference_eligible"] is True
            and item["market_trade_date"]==20261209
            and item["quote_age_seconds"]==2*3600
            and item["execution_authorized"] is False
            for item in report["top_opportunities"]
        ))

    def test_non_trading_weekday_can_use_previous_sessions_offline_reference(self):
        thursday=datetime(2026,12,10,20,0,tzinfo=TEHRAN)
        report=build_opportunity_report(
            history_rows(now=thursday,age_seconds=26*3600),now=thursday
        )
        self.assertEqual(report["status"],"OFFLINE_WATCHLIST_READY")
        self.assertEqual(len(report["top_opportunities"]),3)
        self.assertTrue(all(
            item["market_trade_date"]==20261209
            and item["offline_reference_eligible"] is True
            and item["quote_age_seconds"]==26*3600
            for item in report["top_opportunities"]
        ))

    def test_closed_market_reference_has_no_wall_clock_expiry(self):
        closed=datetime(2026,12,9,20,0,tzinfo=TEHRAN)
        report=build_opportunity_report(history_rows(now=closed,age_seconds=173*3600),now=closed)
        self.assertEqual(report["status"],"OFFLINE_WATCHLIST_READY")
        self.assertEqual(len(report["top_opportunities"]),3)
        self.assertTrue(all(x["offline_reference_eligible"] for x in report["top_opportunities"]))
        self.assertFalse(report["live_orders_enabled"])

    def test_extended_hour_funds_are_included_in_market_state_and_scan(self):
        report=build_opportunity_report(
            history_rows(symbols=8,market_class="extended_fund"),now=NOW
        )
        self.assertEqual(report["market_states"]["extended_fund"],"OPEN")
        self.assertIn("extended_fund",report["class_diagnostics"])
        self.assertEqual(report["class_diagnostics"]["extended_fund"]["universe_count"],8)

    def test_option_contracts_are_rejected_even_when_history_mislabels_them(self):
        rows=history_rows(symbols=8,market_class="extended_fund")
        option_row=dict(rows[-1])
        option_row.update({
            "isin":"OPTION-ISIN",
            "symbol":"ضفنقره11031",
            "market_class":"extended_fund",
        })
        report=build_opportunity_report(rows+[option_row],now=NOW)
        self.assertEqual(report["instruments_restored"],8)
        self.assertEqual(report["rows_rejected"],1)
        self.assertNotIn("ضفنقره11031",{item["symbol"] for item in report["watchlist"]})
        self.assertNotIn("ضفنقره11031",{item["symbol"] for item in report["top_opportunities"]})

    def test_insufficient_breadth_does_not_pad_top_three(self):
        report=build_opportunity_report(history_rows(symbols=8),now=NOW)
        self.assertNotEqual(report["status"],"QUALIFIED_WATCHLIST_READY")
        self.assertEqual(report["top_opportunities"],[])
        self.assertEqual(len(report["discovery_candidates"]),8)
        self.assertEqual(report["qualified_opportunities"],[])
        self.assertEqual(report["candidate_summary"]["qualified_watch_candidates"],0)
        self.assertTrue(all(x["execution_authorized"] is False for x in report["discovery_candidates"]))

    def test_naive_datetime_is_rejected(self):
        with self.assertRaises(ValueError): build_opportunity_report([],now=datetime(2026,12,9,10,0))


if __name__=="__main__": unittest.main()


class _FakeResponse:
    status = 200
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")
    def __enter__(self):
        return self
    def __exit__(self, *_args):
        return False
    def read(self, _limit):
        return self.payload


def valid_central_context():
    return {
        "schema_version":1,
        "service":"mofid-cross-asset-watch",
        "status":"RESEARCH_CONTEXT_READY",
        "as_of":"2026-12-10T03:00:00Z",
        "freshness":{"quality_checks":{"monitor":True,"quotes":True,"news":True,"ai":True,"calendar":True}},
        "market_regime":{"status":"RESEARCH_CONTEXT_ONLY","direction":"MIXED","assets":{}},
        "event_analysis":{"events":[],"calibration_status":"NOT_CALIBRATED"},
        "calendar":{"upcoming_events":[]},
        "decision_authority":{
            "buy_sell_instruction":None,"order_authorized":False,
            "live_orders_enabled":False,"probability":None
        }
    }


class CentralIntelligenceIntegrationTests(unittest.TestCase):
    def test_reader_validates_contract_and_keeps_research_only_boundary(self):
        payload=valid_central_context()
        seen={}
        def opener(request,timeout):
            seen["url"]=request.full_url
            seen["method"]=request.get_method()
            seen["timeout"]=timeout
            return _FakeResponse(payload)
        result=fetch_central_intelligence_context(
            base_url="https://hub.example.test",opener=opener
        )
        self.assertEqual(seen["url"],"https://hub.example.test/trading-context")
        self.assertEqual(seen["method"],"GET")
        self.assertEqual(seen["timeout"],20)
        self.assertEqual(result["status"],"RESEARCH_CONTEXT_READY")
        self.assertFalse(result["affects_candidate_rank"])
        self.assertFalse(result["order_authorized"])
        self.assertFalse(result["live_orders_enabled"])

    def test_rejects_context_that_claims_order_authority(self):
        payload=valid_central_context()
        payload["decision_authority"]["order_authorized"]=True
        with self.assertRaisesRegex(RuntimeError,"CENTRAL_INTELLIGENCE_SCHEMA_OR_AUTHORITY_REJECTED"):
            fetch_central_intelligence_context(
                base_url="https://hub.example.test",
                opener=lambda *_args,**_kwargs:_FakeResponse(payload)
            )

    def test_context_is_attached_but_never_changes_candidate_ranking(self):
        ordinary=build_opportunity_report(history_rows(),now=NOW)
        context=valid_central_context()
        enriched=build_opportunity_report(history_rows(),now=NOW,central_intelligence=context)
        self.assertEqual(
            [x["symbol"] for x in ordinary["top_opportunities"]],
            [x["symbol"] for x in enriched["top_opportunities"]]
        )
        self.assertEqual(enriched["central_intelligence"]["status"],"RESEARCH_CONTEXT_READY")
        self.assertFalse(enriched["central_intelligence"]["affects_candidate_rank"])
        self.assertFalse(enriched["central_intelligence"]["order_authorized"])
        self.assertFalse(enriched["execution_authorized"])
        self.assertFalse(enriched["live_orders_enabled"])

    def test_unavailable_context_does_not_authorize_or_block_read_only_report(self):
        enriched=build_opportunity_report(
            history_rows(),now=NOW,
            central_intelligence={"status":"UNAVAILABLE","order_authorized":False,
                "live_orders_enabled":False}
        )
        self.assertEqual(enriched["status"],"QUALIFIED_WATCHLIST_READY")
        self.assertEqual(enriched["central_intelligence"]["status"],"UNAVAILABLE")
        self.assertFalse(enriched["central_intelligence"]["affects_candidate_rank"])
        self.assertFalse(enriched["central_intelligence"]["order_authorized"])
        self.assertFalse(enriched["live_orders_enabled"])
