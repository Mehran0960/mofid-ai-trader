"""Scheduled after-hours cross-section scan of historical TSETMC client flows.

This is a read-only research job. It uses the last completed per-instrument
ClientType history, produces multi-session flow watchlists, and never submits
or stages a broker order.
"""
from __future__ import annotations

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import defaultdict
from datetime import datetime, time as dt_time
from pathlib import Path
from typing import Callable, Mapping, Sequence
from zoneinfo import ZoneInfo

from .historical_flow import analyze_historical_flow_series
from .market_data import MarketDataUnavailable, fetch_client_type_history, fetch_market_watch
from .smart_money import FLOW_SAMPLE_LIMITS, MIN_TURNOVER_RIAL, _asset_class, _num, market_watch_freshness

TEHRAN = ZoneInfo("Asia/Tehran")
OUTPUT_DIR = Path("reports")
MIN_SUCCESS_COVERAGE_PCT = 60.0
MIN_CLASS_TURNOVER_COVERAGE_PCT = 40.0
MIN_CLASS_INSTRUMENTS = 3
AFTERHOURS_SCAN_START = dt_time(18, 30)


def afterhours_scan_is_allowed(now: datetime | None = None) -> bool:
    """Only permit scheduled/push research after all regular listed sessions close."""
    current = now or datetime.now(TEHRAN)
    if current.tzinfo is None:
        current = current.replace(tzinfo=TEHRAN)
    else:
        current = current.astimezone(TEHRAN)
    local_time = current.timetz().replace(tzinfo=None)
    # Allow a scan that started after close to finish/retry shortly after
    # midnight, while keeping it outside every regular market session.
    return local_time >= AFTERHOURS_SCAN_START or local_time < dt_time(2, 0)


def select_historical_flow_universe(
    market_rows: Sequence[Mapping[str, object]],
    *,
    limits: Mapping[str, int] | None = None,
    min_turnover_rial: int = MIN_TURNOVER_RIAL,
) -> dict:
    """Select liquid instruments by asset class from the last market-watch cache.

    Market-watch rows are used for universe discovery and turnover ranking only.
    Historical ClientType records, not the stale order book, determine the flow.
    """
    budgets = dict(limits or FLOW_SAMPLE_LIMITS)
    if any(not isinstance(value, int) or value < 0 for value in budgets.values()):
        raise ValueError("sample limits must be non-negative integers")

    by_class: dict[str, dict[str, tuple[float, Mapping[str, object]]]] = defaultdict(dict)
    totals: dict[str, dict[str, float]] = defaultdict(lambda: {
        "eligible_instruments": 0,
        "eligible_turnover_rial": 0.0,
    })

    for row in market_rows:
        if not isinstance(row, Mapping):
            continue
        code = str(row.get("insCode") or row.get("ins_code") or "").strip()
        if not code.isdigit():
            continue
        asset_class = _asset_class(row)
        if asset_class is None or asset_class not in budgets:
            continue
        turnover = _num(row, "qtc", "value", "traded_value", default=0.0) or 0.0
        volume = _num(row, "qtj", "volume", "traded_volume", default=0.0) or 0.0
        last = _num(row, "pdv", "last", "last_price")
        if turnover < min_turnover_rial or volume <= 0 or last is None or last <= 0:
            continue
        previous = by_class[asset_class].get(code)
        if previous is None or turnover > previous[0]:
            by_class[asset_class][code] = (turnover, row)

    selected: list[dict] = []
    coverage: dict[str, dict] = {}
    for asset_class, instruments in by_class.items():
        ranked = sorted(
            instruments.values(),
            key=lambda pair: (-pair[0], str(pair[1].get("lva") or pair[1].get("symbol") or "")),
        )
        eligible_turnover = sum(value for value, _ in ranked)
        chosen = ranked[:budgets.get(asset_class, 0)]
        selected_turnover = sum(value for value, _ in chosen)
        totals[asset_class]["eligible_instruments"] = len(ranked)
        totals[asset_class]["eligible_turnover_rial"] = eligible_turnover
        for turnover, source in chosen:
            row = dict(source)
            row["ins_code"] = str(source.get("insCode") or source.get("ins_code"))
            row["symbol"] = str(source.get("lva") or source.get("symbol") or row["ins_code"])
            row["asset_class"] = asset_class
            row["market_turnover_rial"] = turnover
            selected.append(row)

        coverage[asset_class] = {
            "eligible_instruments": len(ranked),
            "eligible_turnover_rial": round(eligible_turnover),
            "selected_instruments": len(chosen),
            "selected_turnover_rial": round(selected_turnover),
            "selected_turnover_coverage_pct": round(
                selected_turnover / eligible_turnover * 100.0, 1
            ) if eligible_turnover else 0.0,
        }

    return {
        "rows": selected,
        "selected_count": len(selected),
        "eligible_count": sum(item["eligible_instruments"] for item in coverage.values()),
        "coverage": coverage,
        "sample_limits": budgets,
    }


def _aggregate_asset_flows(
    observations: Sequence[Mapping[str, object]],
    coverage: Mapping[str, Mapping[str, object]],
) -> dict:
    grouped: dict[str, dict[str, float]] = defaultdict(lambda: {
        "instrument_count": 0,
        "legal_net_flow_rial": 0,
        "real_net_flow_rial": 0,
        "turnover_rial_estimate": 0,
        "accumulation_count": 0,
        "distribution_count": 0,
    })
    for item in observations:
        group = grouped[str(item["asset_class"])]
        group["instrument_count"] += 1
        group["legal_net_flow_rial"] += float(item.get("legal_net_flow_rial") or 0)
        group["real_net_flow_rial"] += float(item.get("real_net_flow_rial") or 0)
        group["turnover_rial_estimate"] += float(item.get("turnover_rial_estimate") or 0)
        group["accumulation_count"] += item.get("signal") == "SUSTAINED_LEGAL_ACCUMULATION"
        group["distribution_count"] += item.get("signal") == "SUSTAINED_LEGAL_DISTRIBUTION"

    result = {}
    for asset_class, group in grouped.items():
        turnover = float(group["turnover_rial_estimate"])
        legal_pct = float(group["legal_net_flow_rial"]) / turnover * 100 if turnover else 0
        real_pct = float(group["real_net_flow_rial"]) / turnover * 100 if turnover else 0
        market_coverage = coverage.get(asset_class, {})
        selected_coverage = float(market_coverage.get("selected_turnover_coverage_pct") or 0)
        state = "MIXED_OR_UNCONFIRMED"
        if (
            int(group["instrument_count"]) >= MIN_CLASS_INSTRUMENTS
            and selected_coverage >= MIN_CLASS_TURNOVER_COVERAGE_PCT
        ):
            if legal_pct >= 1.0 and real_pct <= -1.0:
                state = "LEGAL_INFLOW"
            elif legal_pct <= -1.0 and real_pct >= 1.0:
                state = "LEGAL_OUTFLOW"
            elif abs(legal_pct) >= 1.0 or abs(real_pct) >= 1.0:
                state = "MIXED_FLOW"
        result[asset_class] = {
            **{key: round(value) if key not in {"instrument_count", "accumulation_count", "distribution_count"} else int(value)
               for key, value in group.items()},
            "legal_net_turnover_pct": round(legal_pct, 4),
            "real_net_turnover_pct": round(real_pct, 4),
            "selected_turnover_coverage_pct": selected_coverage,
            "market_flow_state": state,
            "interpretation": "legal-person flow proxy; real-person counterflow is corroboration, not additive money",
        }
    return result


def build_afterhours_flow_report(
    market_rows: Sequence[Mapping[str, object]],
    history_fetcher: Callable[[str], Mapping[str, object]],
    *,
    request_delay_seconds: float = 1.0,
    now: datetime | None = None,
    limits: Mapping[str, int] | None = None,
    max_workers: int = 4,
) -> dict:
    if not 0 <= request_delay_seconds <= 5:
        raise ValueError("request_delay_seconds must be between 0 and 5")
    if not 1 <= max_workers <= 8:
        raise ValueError("max_workers must be between 1 and 8")
    freshness = market_watch_freshness(market_rows, now=now)
    if freshness.get("status") == "FRESH":
        raise RuntimeError("MARKET_STILL_ACTIVE: after-hours flow scan refuses a live/partial session")

    universe = select_historical_flow_universe(market_rows, limits=limits)
    observations: list[dict] = []
    failed: list[dict] = []

    def fetch_one(candidate: Mapping[str, object]) -> tuple[str, dict | None, str | None]:
        code = str(candidate["ins_code"])
        try:
            response = history_fetcher(code)
            history = response.get("rows") if isinstance(response, Mapping) else response
            if not isinstance(history, list):
                raise MarketDataUnavailable("history response omitted rows")
            result = analyze_historical_flow_series(
                code,
                history,
                symbol=str(candidate["symbol"]),
                asset_class=str(candidate["asset_class"]),
                lookback_sessions=5,
                min_sessions=3,
            )
            result["market_turnover_rial"] = round(float(candidate["market_turnover_rial"]))
            return code, result, None
        except Exception as exc:
            return code, None, type(exc).__name__

    candidates = universe["rows"]
    if candidates:
        # Keep concurrency tightly bounded. Requests are staggered so a slow
        # upstream does not turn the sample into a burst against TSETMC.
        with ThreadPoolExecutor(max_workers=min(max_workers, len(candidates))) as executor:
            futures = []
            for index, candidate in enumerate(candidates):
                futures.append(executor.submit(fetch_one, candidate))
                if request_delay_seconds and index + 1 < len(candidates):
                    time.sleep(request_delay_seconds)
            for future in as_completed(futures):
                code, result, error = future.result()
                if result is not None:
                    observations.append(result)
                else:
                    failed.append({"ins_code": code, "error": error or "HISTORY_FAILED"})

    observations.sort(key=lambda item: str(item.get("ins_code") or ""))
    failed.sort(key=lambda item: str(item.get("ins_code") or ""))

    requested = int(universe["selected_count"])
    successful = len(observations)
    success_coverage = successful / requested * 100.0 if requested else 0.0
    qualified = [
        item for item in observations
        if item.get("signal") in {
            "SUSTAINED_LEGAL_ACCUMULATION", "SUSTAINED_LEGAL_DISTRIBUTION"
        }
    ]
    accumulation = sorted(
        (item for item in qualified if item["signal"] == "SUSTAINED_LEGAL_ACCUMULATION"),
        key=lambda item: (-float(item.get("legal_net_turnover_pct") or 0), -int(item.get("market_turnover_rial") or 0)),
    )
    distribution = sorted(
        (item for item in qualified if item["signal"] == "SUSTAINED_LEGAL_DISTRIBUTION"),
        key=lambda item: (float(item.get("legal_net_turnover_pct") or 0), -int(item.get("market_turnover_rial") or 0)),
    )
    data_status = (
        "DATA_COVERAGE_OK"
        if requested >= 1 and success_coverage >= MIN_SUCCESS_COVERAGE_PCT
        else "INSUFFICIENT_DATA_COVERAGE"
    )
    return {
        "generated_at_tehran": (now or datetime.now(TEHRAN)).astimezone(TEHRAN).isoformat(),
        "source": "TSETMC market-watch + full historical ClientType series",
        "freshness": freshness,
        "market_universe": {
            "eligible_instruments": universe["eligible_count"],
            "selected_instruments": requested,
            "successful_history_requests": successful,
            "failed_history_requests": len(failed),
            "history_request_coverage_pct": round(success_coverage, 1),
            "turnover_coverage_by_asset_class": universe["coverage"],
        },
        "data_status": data_status,
        "asset_flows": _aggregate_asset_flows(observations, universe["coverage"]),
        "sustained_accumulation_watchlist": accumulation[:20],
        "sustained_distribution_watchlist": distribution[:20],
        "observations": observations,
        "failed_requests": failed[:50],
        "live_orders_enabled": False,
        "broker_orders_submitted": False,
        "note": "historical legal-person flow is a proxy, not named-fund tracking; not a buy/sell instruction",
    }


def write_report(report: Mapping[str, object]) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUTPUT_DIR / "afterhours-flow-scan.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    lines = [
        "# After-hours historical smart-flow scan",
        "",
        f"- Status: {report.get('data_status')}",
        f"- Generated: {report.get('generated_at_tehran')}",
        f"- Successful history coverage: {report.get('market_universe', {}).get('history_request_coverage_pct', 0)}%",
        f"- Accumulation watchlist: {len(report.get('sustained_accumulation_watchlist', []))}",
        f"- Distribution watchlist: {len(report.get('sustained_distribution_watchlist', []))}",
        "",
        "## Asset-class flow",
        "",
        "| Asset class | State | Legal net / turnover | Real net / turnover | Sample coverage |",
        "|---|---|---:|---:|---:|",
    ]
    for asset_class, item in report.get("asset_flows", {}).items():
        lines.append(
            f"| {asset_class} | {item['market_flow_state']} | "
            f"{item['legal_net_turnover_pct']}% | {item['real_net_turnover_pct']}% | "
            f"{item['selected_turnover_coverage_pct']}% |"
        )
    lines.extend(["", "## Sustained accumulation", ""])
    lines.extend(
        f"- {item['symbol']}: legal net {item['legal_net_turnover_pct']}% over {item['sessions']} sessions"
        for item in report.get("sustained_accumulation_watchlist", [])
    )
    lines.extend(["", "## Sustained distribution", ""])
    lines.extend(
        f"- {item['symbol']}: legal net {item['legal_net_turnover_pct']}% over {item['sessions']} sessions"
        for item in report.get("sustained_distribution_watchlist", [])
    )
    (OUTPUT_DIR / "afterhours-flow-scan.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    now = datetime.now(TEHRAN)
    if not afterhours_scan_is_allowed(now):
        print(json.dumps({
            "data_status": "SKIPPED_NOT_AFTER_HOURS",
            "generated_at_tehran": now.isoformat(),
            "live_orders_enabled": False,
            "broker_orders_submitted": False,
        }, ensure_ascii=False))
        return 0

    try:
        market = fetch_market_watch()
        freshness = market_watch_freshness(market["rows"], now=now)
        if freshness.get("status") == "FRESH":
            # A push can happen while a market is still active. This is a safe
            # no-op, not a workflow failure and never a reason to use partial flows.
            print(json.dumps({
                "data_status": "SKIPPED_MARKET_STILL_ACTIVE",
                "generated_at_tehran": now.isoformat(),
                "freshness": freshness,
                "live_orders_enabled": False,
                "broker_orders_submitted": False,
            }, ensure_ascii=False))
            return 0

        report = build_afterhours_flow_report(
            market["rows"],
            fetch_client_type_history,
            request_delay_seconds=float(os.environ.get("TSETMC_HISTORY_DELAY_SECONDS", "1.0")),
            now=now,
        )
        write_report(report)
        print(json.dumps({
            "data_status": report["data_status"],
            "eligible_instruments": report["market_universe"]["eligible_instruments"],
            "selected_instruments": report["market_universe"]["selected_instruments"],
            "successful_history_requests": report["market_universe"]["successful_history_requests"],
            "history_request_coverage_pct": report["market_universe"]["history_request_coverage_pct"],
            "asset_flows": report["asset_flows"],
            "accumulation_count": len(report["sustained_accumulation_watchlist"]),
            "distribution_count": len(report["sustained_distribution_watchlist"]),
            "broker_orders_submitted": False,
        }, ensure_ascii=False))
        if report["data_status"] != "DATA_COVERAGE_OK":
            print("Historical flow scan did not meet its minimum data-coverage gate.", file=sys.stderr)
            return 2
        return 0
    except Exception as exc:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        failure = {
            "data_status": "SOURCE_OR_VALIDATION_ERROR",
            "error_type": type(exc).__name__,
            "message": str(exc),
            "live_orders_enabled": False,
            "broker_orders_submitted": False,
        }
        (OUTPUT_DIR / "afterhours-flow-scan.json").write_text(
            json.dumps(failure, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps(failure, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
