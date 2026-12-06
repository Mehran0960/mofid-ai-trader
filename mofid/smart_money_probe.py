"""Read-only smoke test for bulk TSETMC market and real/legal investor-flow feeds.

Only aggregate diagnostics are printed; no raw quotes, tickers or account data.
"""
from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from .market_data import (
    MarketDataUnavailable,
    fetch_client_type_snapshots,
    fetch_market_watch,
)
from .smart_money import build_market_flow_report, market_watch_freshness, select_flow_universe

TEHRAN = ZoneInfo("Asia/Tehran")


def main() -> int:
    now = datetime.now(TEHRAN)
    try:
        market = fetch_market_watch(timeout=20, with_best_limits=True)
        freshness = market_watch_freshness(
            market.get("rows", []),
            now=now,
            max_age_seconds=240,
        )
        report = None
        client_types = {"row_count": 0, "failed_count": 0, "rows": []}
        flow_universe = {"rows": [], "selected_count": 0, "eligible_count": 0, "coverage": {}}

        if freshness.get("status") == "FRESH":
            # Keep the CI smoke test intentionally smaller than the continuous
            # session sampler; the main supervisor uses the full class budgets.
            flow_universe = select_flow_universe(
                market.get("rows", []),
                now=now,
                max_age_seconds=240,
                limits={
                    "equity": 12,
                    "gold_fund": 3,
                    "fixed_income": 3,
                    "fixed_income_fund": 3,
                    "fund_other": 2,
                    "commodity": 1,
                    "energy": 1,
                },
            )
            codes = [
                str(row.get("insCode") or row.get("ins_code") or "").strip()
                for row in flow_universe.get("rows", [])
                if str(row.get("insCode") or row.get("ins_code") or "").strip()
            ]
            if codes:
                client_types = fetch_client_type_snapshots(
                    codes,
                    timeout=8,
                    max_workers=6,
                )
            report = build_market_flow_report(
                flow_universe.get("rows", []),
                client_types.get("rows", []),
                freshness=freshness,
                market_coverage=flow_universe.get("coverage", {}),
            )
    except MarketDataUnavailable as exc:
        print("RESULT=SMART_MONEY_SOURCE_UNAVAILABLE")
        print(f"DETAIL={type(exc).__name__}")
        print("RAW_MARKET_ROWS_LOGGED=false")
        print("RAW_FLOW_ROWS_LOGGED=false")
        print("LIVE_ORDERS_ENABLED=false")
        return 1
    except Exception as exc:
        print("RESULT=SMART_MONEY_PROBE_ERROR")
        print(f"DETAIL={type(exc).__name__}")
        print("RAW_MARKET_ROWS_LOGGED=false")
        print("RAW_FLOW_ROWS_LOGGED=false")
        print("LIVE_ORDERS_ENABLED=false")
        return 2

    asset_summary = {
        asset_class: {
            "instruments": values.get("instruments", 0),
            "turnover_rial": values.get("turnover_rial", 0),
            "market_turnover_coverage_pct": values.get("market_turnover_coverage_pct", 0),
            "real_net_flow_rial_estimate": values.get("real_net_value_rial_estimate", 0),
            "legal_net_flow_rial_estimate": values.get("legal_net_value_rial_estimate", 0),
            "flow_balance_residual_rial_estimate": values.get("flow_balance_residual_rial_estimate", 0),
            "institutional_net_flow_rial_estimate": values.get("legal_net_value_rial_estimate", 0),
            "real_net_flow_turnover_pct": values.get("real_net_flow_turnover_pct", 0),
            "legal_net_flow_turnover_pct": values.get("legal_net_flow_turnover_pct", 0),
            "institutional_net_flow_turnover_pct": values.get("legal_net_flow_turnover_pct", 0),
            "flow_direction": values.get("flow_direction"),
            "accumulation_watch": values.get("accumulation_watch", 0),
            "distribution_warning": values.get("distribution_warning", 0),
        }
        for asset_class, values in (report.get("asset_flows", {}).items() if report else [])
    }
    print("RESULT=SMART_MONEY_DATA_CHECK")
    print(f"MARKET_ROWS={market.get('row_count', 0)}")
    print(f"FRESHNESS_STATUS={freshness.get('status')}")
    print(f"LATEST_EVENT_TIME={freshness.get('latest_event_time')}")
    print(f"EVENT_AGE_SECONDS={freshness.get('age_seconds')}")
    print(f"FRESH_ELIGIBLE_ROWS={flow_universe.get('eligible_count', 0)}")
    print(f"FLOW_SAMPLE_ROWS={flow_universe.get('selected_count', 0)}")
    print(f"CURRENT_DAY_CLIENT_TYPE_ROWS={client_types.get('row_count', 0)}")
    print(f"CURRENT_DAY_CLIENT_TYPE_FAILURES={client_types.get('failed_count', 0)}")
    if report:
        print(f"MATCHED_ROWS={report.get('matched_rows', 0)}")
        print(f"FLOW_JOIN_COVERAGE_PCT={report.get('flow_join_coverage_pct', 0)}")
        print(f"ELIGIBLE_INSTRUMENTS={report.get('eligible_instruments', 0)}")
        print(f"ACCUMULATION_WATCH={report.get('accumulation_count', 0)}")
        print(f"DISTRIBUTION_WARNING={report.get('distribution_count', 0)}")
    else:
        print("MATCHED_ROWS=NOT_EVALUATED_STALE")
        print("FLOW_JOIN_COVERAGE_PCT=0")
        print("ELIGIBLE_INSTRUMENTS=0")
        print("ACCUMULATION_WATCH=NOT_EVALUATED_STALE")
        print("DISTRIBUTION_WARNING=NOT_EVALUATED_STALE")
    print("FLOW_SAMPLE_COVERAGE_JSON=" + json.dumps(
        flow_universe.get("coverage", {}),
        ensure_ascii=False,
        separators=(",", ":"),
    ))
    print("ASSET_FLOW_SUMMARY_JSON=" + json.dumps(
        asset_summary,
        ensure_ascii=False,
        separators=(",", ":"),
    ))
    print("FLOW_VALUE_METHOD=" + (
        report.get("flow_value_method") if report else "NOT_EVALUATED_STALE"
    ))
    print("LIVE_FLOW_ENDPOINT=PER_INSTRUMENT_CURRENT_DAY")
    print("RAW_MARKET_ROWS_LOGGED=false")
    print("RAW_FLOW_ROWS_LOGGED=false")
    print("LIVE_ORDERS_ENABLED=false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
