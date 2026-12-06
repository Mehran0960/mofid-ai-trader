"""Read-only smoke test for bulk TSETMC market and real/legal investor-flow feeds.

Only aggregate diagnostics are printed; no raw quotes, tickers or account data.
"""
from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from .market_data import MarketDataUnavailable, fetch_client_type_all, fetch_market_watch
from .smart_money import build_market_flow_report, market_watch_freshness

TEHRAN = ZoneInfo("Asia/Tehran")


def main() -> int:
    now = datetime.now(TEHRAN)
    try:
        market = fetch_market_watch(timeout=20, with_best_limits=True)
        client_types = fetch_client_type_all(timeout=20)
        freshness = market_watch_freshness(
            market.get("rows", []),
            now=now,
            max_age_seconds=240,
        )
        report = None
        if freshness.get("status") == "FRESH":
            report = build_market_flow_report(
                market.get("rows", []),
                client_types.get("rows", []),
                freshness=freshness,
            )
    except MarketDataUnavailable as exc:
        print("RESULT=SMART_MONEY_SOURCE_UNAVAILABLE")
        print(f"DETAIL={type(exc).__name__}")
        print("RAW_MARKET_ROWS_LOGGED=false")
        print("LIVE_ORDERS_ENABLED=false")
        return 1
    except Exception as exc:
        print("RESULT=SMART_MONEY_PROBE_ERROR")
        print(f"DETAIL={type(exc).__name__}")
        print("RAW_MARKET_ROWS_LOGGED=false")
        print("LIVE_ORDERS_ENABLED=false")
        return 2

    asset_summary = {
        asset_class: {
            "instruments": values.get("instruments", 0),
            "turnover_rial": values.get("turnover_rial", 0),
            "real_net_value_rial_estimate": values.get("real_net_value_rial_estimate", 0),
            "legal_net_value_rial_estimate": values.get("legal_net_value_rial_estimate", 0),
            "accumulation_watch": values.get("accumulation_watch", 0),
            "distribution_warning": values.get("distribution_warning", 0),
        }
        for asset_class, values in (report.get("asset_flows", {}).items() if report else [])
    }
    print("RESULT=SMART_MONEY_DATA_OK")
    print(f"MARKET_ROWS={market.get('row_count', 0)}")
    print(f"FLOW_ROWS={client_types.get('row_count', 0)}")
    if report:
        print(f"MATCHED_ROWS={report.get('matched_rows', 0)}")
        print(f"ELIGIBLE_INSTRUMENTS={report.get('eligible_instruments', 0)}")
        print(f"ACCUMULATION_WATCH={report.get('accumulation_count', 0)}")
        print(f"DISTRIBUTION_WARNING={report.get('distribution_count', 0)}")
    else:
        print("MATCHED_ROWS=NOT_EVALUATED_STALE")
        print("ELIGIBLE_INSTRUMENTS=NOT_EVALUATED_STALE")
        print("ACCUMULATION_WATCH=NOT_EVALUATED_STALE")
        print("DISTRIBUTION_WARNING=NOT_EVALUATED_STALE")
    print(f"FRESHNESS_STATUS={freshness.get('status')}")
    print(f"LATEST_EVENT_TIME={freshness.get('latest_event_time')}")
    print(f"EVENT_AGE_SECONDS={freshness.get('age_seconds')}")
    print(
        "FLOW_VALUE_METHOD="
        + (report.get("flow_value_method") if report else "NOT_EVALUATED_STALE")
    )
    print("ASSET_FLOW_SUMMARY_JSON=" + json.dumps(asset_summary, ensure_ascii=False, separators=(",", ":")))
    print("RAW_MARKET_ROWS_LOGGED=false")
    print("RAW_FLOW_ROWS_LOGGED=false")
    print("LIVE_ORDERS_ENABLED=false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
