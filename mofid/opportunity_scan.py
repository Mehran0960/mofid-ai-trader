"""Read-only opportunity watch.

For a closed market, the latest actual trade session is retained as the offline
reference until the next real trade session is ingested. During open trading,
only fresh intraday quotes qualify. This module never submits broker orders.
"""
from __future__ import annotations
from collections import defaultdict
from datetime import datetime
import json, os
from pathlib import Path
from typing import Callable, Mapping, Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo
from .live_opportunities import LiveOpportunityEngine
from .market_sessions import market_state
from .native_quote_signals import DEFAULT_NATIVE_POLICIES, qualify_native_quote_candidates

TEHRAN=ZoneInfo("Asia/Tehran")
DEFAULT_FEED_URL="https://mofid-broker-market-feed.m-hoseyni-6966.workers.dev"
DEFAULT_CENTRAL_INTELLIGENCE_URL="https://mofid-cross-asset-watch.m-hoseyni-6966.workers.dev"
INTRADAY_HISTORY_HOURS=12
SYMBOL_LIMIT=300
DISCOVERY_CANDIDATE_LIMIT=100
SAMPLES_PER_SYMBOL=40
MAX_QUOTE_AGE_SECONDS=20*60


def fetch_opportunity_history(*, base_url: str=DEFAULT_FEED_URL, opener: Callable=urlopen) -> dict:
    query=urlencode({"session":"latest","symbols":SYMBOL_LIMIT,"samples":SAMPLES_PER_SYMBOL})
    request=Request(base_url.rstrip("/")+"/opportunity-history?"+query,
        headers={"Accept":"application/json","User-Agent":"mofid-intraday-opportunity-watch/1.0"},method="GET")
    try:
        with opener(request,timeout=25) as response:
            if not 200 <= int(getattr(response,"status",200)) < 300:
                raise RuntimeError("OPPORTUNITY_HISTORY_HTTP_ERROR")
            payload=json.loads(response.read(4_000_000).decode("utf-8"))
    except HTTPError as exc:
        raise RuntimeError("OPPORTUNITY_HISTORY_HTTP_"+str(exc.code)) from None
    except (URLError,TimeoutError,OSError,json.JSONDecodeError):
        raise RuntimeError("OPPORTUNITY_HISTORY_UNAVAILABLE") from None
    if (not isinstance(payload,dict)
        or payload.get("purpose")!="PUBLIC_PRICE_HISTORY_FOR_OPPORTUNITY_WATCH_ONLY"
        or payload.get("execution_authorized") is not False
        or payload.get("live_orders_enabled") is not False
        or not isinstance(payload.get("trade_date"), int)
        or payload.get("trade_date") < 20100101
        or not isinstance(payload.get("rows"),list)
        or len(payload["rows"])>SYMBOL_LIMIT*SAMPLES_PER_SYMBOL):
        raise RuntimeError("OPPORTUNITY_HISTORY_SCHEMA_OR_CAPABILITY_REJECTED")
    return payload



def fetch_central_intelligence_context(
    *,
    base_url: str=DEFAULT_CENTRAL_INTELLIGENCE_URL,
    opener: Callable=urlopen,
) -> dict:
    """Read the shared macro/news context; never converts it into an order signal."""
    request=Request(base_url.rstrip("/")+"/trading-context",
        headers={"Accept":"application/json","User-Agent":"mofid-central-intelligence-reader/1.0"},
        method="GET")
    try:
        with opener(request,timeout=20) as response:
            if not 200 <= int(getattr(response,"status",200)) < 300:
                raise RuntimeError("CENTRAL_INTELLIGENCE_HTTP_ERROR")
            payload=json.loads(response.read(2_000_000).decode("utf-8"))
    except HTTPError as exc:
        raise RuntimeError("CENTRAL_INTELLIGENCE_HTTP_"+str(exc.code)) from None
    except (URLError,TimeoutError,OSError,json.JSONDecodeError):
        raise RuntimeError("CENTRAL_INTELLIGENCE_UNAVAILABLE") from None

    authority=payload.get("decision_authority") if isinstance(payload,dict) else None
    if (
        not isinstance(payload,dict)
        or payload.get("schema_version")!=1
        or payload.get("service")!="mofid-cross-asset-watch"
        or payload.get("status") not in {"RESEARCH_CONTEXT_READY","DEGRADED"}
        or not isinstance(payload.get("freshness"),dict)
        or not isinstance(payload.get("market_regime"),dict)
        or not isinstance(authority,dict)
        or authority.get("buy_sell_instruction") is not None
        or authority.get("order_authorized") is not False
        or authority.get("live_orders_enabled") is not False
        or authority.get("probability") is not None
    ):
        raise RuntimeError("CENTRAL_INTELLIGENCE_SCHEMA_OR_AUTHORITY_REJECTED")
    return {
        "schema_version":1,
        "status":payload["status"],
        "as_of":payload.get("as_of"),
        "purpose":"RESEARCH_CONTEXT_ONLY",
        "freshness":payload["freshness"],
        "market_regime":payload["market_regime"],
        "event_analysis":payload.get("event_analysis"),
        "calendar":payload.get("calendar"),
        "local_market_references":payload.get("local_market_references") if isinstance(payload.get("local_market_references"),dict) else None,
        "decision_authority":authority,
        "affects_candidate_rank":False,
        "order_authorized":False,
        "live_orders_enabled":False
    }

def build_opportunity_report(rows: Sequence[Mapping[str,object]], *, now: datetime|None=None, central_intelligence: Mapping[str,object]|None=None) -> dict:
    current=now or datetime.now(TEHRAN)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    now_epoch=current.timestamp()
    grouped: dict[float,list[dict]]=defaultdict(list)
    rejected=0
    isins=set()
    for source in rows:
        if not isinstance(source,Mapping):
            rejected+=1; continue
        try: timestamp=float(source.get("captured_at_ms"))/1000.0
        except (TypeError,ValueError,OverflowError):
            rejected+=1; continue
        isin=str(source.get("isin") or "").strip()
        symbol=str(source.get("symbol") or "").strip()
        # Historic rows can carry a stale/misclassified asset_class. Exclude
        # ض/ط-prefixed numeric option contracts from every cash-market signal.
        if symbol.startswith(("ض","ط")) and any(char.isdigit() for char in symbol):
            rejected+=1; continue
        market_class=str(source.get("market_class") or "instrument_specific")
        state=market_state(market_class,current)
        trade_date=source.get("trade_date")
        try:
            trade_date=int(str(trade_date).strip())
            observed_date=int(datetime.fromtimestamp(timestamp,TEHRAN).strftime("%Y%m%d"))
        except (TypeError,ValueError,OverflowError,OSError):
            rejected+=1; continue
        offline_reference=state=="CLOSED"
        if (
            timestamp<=0 or timestamp>now_epoch+60 or not isin or not symbol
            or trade_date!=observed_date
            or (offline_reference and trade_date>int(current.strftime("%Y%m%d")))
            or (not offline_reference and now_epoch-timestamp>INTRADAY_HISTORY_HOURS*3600)
        ):
            rejected+=1; continue
        row=dict(source)
        row["best_buy_price"]=source.get("best_bid")
        row["best_sell_price"]=source.get("best_ask")
        grouped[timestamp].append(row); isins.add(isin)

    engine=LiveOpportunityEngine(max_history_seconds=INTRADAY_HISTORY_HOURS*3600,
        max_quote_age_seconds=MAX_QUOTE_AGE_SECONDS,max_samples_per_symbol=SAMPLES_PER_SYMBOL)
    accepted=0
    for timestamp in sorted(grouped):
        accepted+=engine.observe(grouped[timestamp],observed_at=timestamp)
    ranked=engine.rank(
        now=now_epoch,
        limit=SYMBOL_LIMIT,
        allow_closed_market_reference=True,
    )
    classes=("equity","fixed_income","extended_fund","gold_silver","agriculture")
    states={name:market_state(name,current) for name in classes}
    open_classes=[name for name,state in states.items() if state=="OPEN"]
    # Closed-market candidates use the last actual trade session returned by
    # the feed. Its reference remains valid until a newer session is ingested;
    # every order still rechecks the live Mofid offline ticket and price band.
    candidate_classes=[
        name for name,state in states.items() if state in {"OPEN","CLOSED"}
    ]
    diagnostics={}
    candidates=[]
    for asset_class in candidate_classes:
        result=qualify_native_quote_candidates(ranked,market_class=asset_class,
            policy=DEFAULT_NATIVE_POLICIES[asset_class])
        diagnostics[asset_class]={k:result[k] for k in ("status","universe_count","positive_count","positive_breadth")}
        diagnostics[asset_class]["candidate_count"]=len(result["candidates"])
        for raw in result["candidates"]:
            item=dict(raw)
            item.update(
                candidate_market_state=states[asset_class],
                candidate_channel_hint="online" if states[asset_class]=="OPEN" else "offline",
                source="BROKER_MARKET_FEED_PUBLIC_QUOTES",
                evidence_status="NOT_BACKTEST_VALIDATED",
                execution_authorized=False,order_authorized=False,live_execution_allowed=False,
            )
            candidates.append(item)
    candidates.sort(key=lambda x:(-float(x.get("priority_score") or 0),
        -float(x.get("change_1h_pct") or 0),str(x.get("symbol") or "")))
    watchlist=[x for x in ranked if x.get("watch_state") in {"SHORT_TERM_WATCH","OBSERVE_ONLY"}][:10]
    discovery_candidates=[]
    if open_classes:
        discovery_candidates=[{
            **item,
            "candidate_status":"DISCOVERY_ONLY",
            "discovery_rank":index+1,
            "requires_strict_qualification":True,
            "execution_authorized":False,
            "order_authorized":False,
            "live_execution_allowed":False,
        } for index,item in enumerate(
            x for x in ranked if x.get("priority_score") is not None
        )][:DISCOVERY_CANDIDATE_LIMIT]
    if not rows: status="NO_HISTORY"
    elif not grouped or accepted==0: status="NO_VALID_HISTORY_ROWS"
    elif candidates and not open_classes: status="OFFLINE_WATCHLIST_READY"
    elif candidates: status="QUALIFIED_WATCHLIST_READY"
    elif not open_classes: status="LOCAL_MARKETS_CLOSED"
    elif not ranked: status="NO_FRESH_QUOTES"
    elif any(x["status"] in {"BLOCKED_INSUFFICIENT_NATIVE_UNIVERSE","BLOCKED_WEAK_NATIVE_MARKET_BREADTH"} for x in diagnostics.values()):
        status="INSUFFICIENT_HISTORY_OR_MARKET_BREADTH"
    else: status="NO_SETUP_PASSED"
    context=dict(central_intelligence) if isinstance(central_intelligence,Mapping) else {
        "status":"NOT_FETCHED","purpose":"RESEARCH_CONTEXT_ONLY"
    }
    context["affects_candidate_rank"]=False
    context["order_authorized"]=False
    context["live_orders_enabled"]=False
    return {
        "schema_version":1,"observed_at_tehran":current.isoformat(timespec="seconds"),
        "source":"BROKER_MARKET_FEED_PERSISTED_HISTORY",
        "private_account_data_used":False,
        "status":status,
        "intraday_history_hours":INTRADAY_HISTORY_HOURS,"symbol_limit":SYMBOL_LIMIT,
        "offline_reference_valid_until":"NEXT_TRADE_SESSION",
        "samples_per_symbol_limit":SAMPLES_PER_SYMBOL,"rows_received":len(rows),
        "rows_accepted":sum(len(v) for v in grouped.values()),"rows_rejected":rejected,
        "instruments_restored":len(isins),"samples_replayed":accepted,
        "fresh_ranked_instruments":len(ranked),"market_states":states,
        "class_diagnostics":diagnostics,
        "watchlist":watchlist,
        "discovery_candidates":discovery_candidates,
        "qualified_opportunities":candidates[:DISCOVERY_CANDIDATE_LIMIT],
        "top_opportunities":candidates[:3],
        "candidate_summary":{
            "discovery_candidates":len(discovery_candidates),
            "qualified_watch_candidates":len(candidates),
            "online_watch_candidates":sum(1 for item in candidates if item.get("candidate_channel_hint")=="online"),
            "offline_watch_candidates":sum(1 for item in candidates if item.get("candidate_channel_hint")=="offline"),
            "paper_eligible":0,
            "execution_eligible":0,
            "candidate_rank_is_not_success_probability":True
        },
        "central_intelligence":context,
        "qualification":"READ_ONLY_WATCHLIST_ONLY; NOT_BACKTEST_VALIDATED; FRESH_ACCOUNT_PRICE_BAND_FEE_AND_ORDER_RECONCILIATION_REQUIRED",
        "execution_authorized":False,"live_orders_enabled":False
    }


def main() -> int:
    try:
        payload=fetch_opportunity_history(base_url=os.environ.get("MOFID_MARKET_FEED_URL",DEFAULT_FEED_URL))
        try:
            central=fetch_central_intelligence_context(
                base_url=os.environ.get("MOFID_CENTRAL_INTELLIGENCE_URL",DEFAULT_CENTRAL_INTELLIGENCE_URL)
            )
        except Exception as exc:
            central={"status":"UNAVAILABLE","purpose":"RESEARCH_CONTEXT_ONLY",
                "error_code":type(exc).__name__+":"+str(exc)[:100],
                "affects_candidate_rank":False,"order_authorized":False,"live_orders_enabled":False}
        report=build_opportunity_report(payload["rows"],central_intelligence=central)
        report["universe_selection"]={
            "policy":payload.get("selection_policy","LEGACY_GLOBAL_TURNOVER"),
            "rotation_slot":payload.get("rotation_slot"),
            "selected_class_symbol_counts":payload.get("selected_class_symbol_counts",{}),
            "selected_symbols":payload.get("symbol_count",0),
            "symbol_limit":payload.get("symbol_limit",SYMBOL_LIMIT),
        }
        path=Path(os.environ.get("MOFID_OPPORTUNITY_REPORT_PATH","reports/market-opportunity-watch.json"))
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        print(json.dumps(report,ensure_ascii=False,separators=(",",":")))
        return 0
    except Exception as exc:
        print(json.dumps({"status":"OPPORTUNITY_SCAN_FAILED","error_code":type(exc).__name__+":"+str(exc)[:120],
            "execution_authorized":False,"live_orders_enabled":False},ensure_ascii=False))
        return 2

if __name__=="__main__":
    raise SystemExit(main())
