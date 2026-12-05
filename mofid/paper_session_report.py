"""Run a non-sensitive multi-session paper backtest from the public Cloudflare store.

Only public market snapshots are retrieved. The capital is a virtual research
amount, not the broker account's balance or buying power.
"""
from __future__ import annotations

import os
import re
import sys
import json
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from zoneinfo import ZoneInfo

from .backtest import BacktestConfig, run_backtest
from .observations import build_sampled_bars

TEHRAN = ZoneInfo("Asia/Tehran")
BASE_URL = "https://mofid-market-monitor.m-hoseyni-6966.workers.dev"
MAX_SYMBOLS = 60
HISTORY_LIMIT = 5000
MAX_WORKERS = 12
MIN_BARS_PER_SYMBOL = 60


def fetch_json(path: str, *, timeout: float = 25.0) -> dict:
    request = urllib.request.Request(
        BASE_URL + path,
        headers={
            "Accept": "application/json",
            "User-Agent": "mofid-paper-session-report/1.0",
        },
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read(5_000_000).decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("unexpected JSON response")
    return payload


def fetch_symbol_history(item: dict) -> tuple[str, list]:
    code = str(item.get("ins_code") or "")
    symbol = str(item.get("symbol") or "")
    if not re.fullmatch(r"\d{5,24}", code):
        return symbol, []
    query = urllib.parse.urlencode({"ins_code": code, "limit": HISTORY_LIMIT})
    payload = fetch_json("/history?" + query, timeout=30.0)
    rows = payload.get("rows")
    if not isinstance(rows, list):
        return symbol, []
    return symbol, build_sampled_bars(rows, max_event_age_seconds=300, max_snapshot_gap_seconds=90)


def main() -> int:
    virtual_cash = int(os.environ.get("PAPER_STARTING_CASH_RIAL", "10000000"))
    if virtual_cash <= 0:
        print("RESULT=INVALID_VIRTUAL_CAPITAL")
        return 2

    try:
        health = fetch_json("/health")
        latest = fetch_json("/latest?limit=500")
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError) as exc:
        print("RESULT=MARKET_HISTORY_UNAVAILABLE")
        print(f"ERROR_TYPE={type(exc).__name__}")
        return 1

    if health.get("service") != "mofid-equity-shadow":
        print("RESULT=INVALID_MARKET_MONITOR")
        return 2
    if health.get("live_orders_enabled") is not False:
        print("RESULT=UNEXPECTED_LIVE_ORDER_FLAG")
        return 3

    rows = latest.get("rows")
    if not isinstance(rows, list) or not rows:
        print("RESULT=NO_MARKET_SNAPSHOTS")
        print("PAPER_TRADES=0")
        print("LIVE_ORDERS_ENABLED=false")
        return 0

    now = datetime.now(TEHRAN)
    tehran_date = int(now.strftime("%Y%m%d"))
    todays = [row for row in rows if int(row.get("trade_date") or 0) == tehran_date]
    if not todays:
        print("RESULT=NO_CURRENT_SESSION_SNAPSHOT")
        print("PAPER_TRADES=0")
        print("LIVE_ORDERS_ENABLED=false")
        return 0

    # Latest rows are already ordered by traded value descending by the Worker.
    selected: list[dict] = []
    seen_codes: set[str] = set()
    for row in todays:
        code = str(row.get("ins_code") or "")
        if re.fullmatch(r"\d{5,24}", code) and code not in seen_codes:
            selected.append(row)
            seen_codes.add(code)
        if len(selected) >= MAX_SYMBOLS:
            break

    try:
        context_payload = fetch_json("/context-history?limit=2500")
    except Exception as exc:
        print("RESULT=MARKET_CONTEXT_UNAVAILABLE")
        print(f"ERROR_TYPE={type(exc).__name__}")
        print("LIVE_ORDERS_ENABLED=false")
        return 0
    context_rows = context_payload.get("rows")
    if not isinstance(context_rows, list) or len(context_rows) < 50:
        print("RESULT=INSUFFICIENT_MARKET_CONTEXT")
        print(f"CONTEXT_ROWS={len(context_rows) if isinstance(context_rows, list) else 0}")
        print("LIVE_ORDERS_ENABLED=false")
        return 0
    context_by_timestamp = {
        int(row["snapshot_slot_ms"]): row
        for row in context_rows
        if row.get("snapshot_slot_ms") is not None
    }

    histories: dict[str, list] = {}
    failed_histories = 0
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {
            pool.submit(fetch_symbol_history, item): str(item.get("symbol") or "")
            for item in selected
        }
        for future in as_completed(futures):
            try:
                symbol, bars = future.result()
            except Exception:
                failed_histories += 1
                continue
            if len(bars) >= MIN_BARS_PER_SYMBOL:
                histories[symbol] = bars

    if not histories:
        print("RESULT=INSUFFICIENT_VALID_HISTORY")
        print(f"SYMBOLS_REQUESTED={len(selected)}")
        print(f"HISTORY_REQUEST_FAILURES={failed_histories}")
        print("LIVE_ORDERS_ENABLED=false")
        return 0

    all_dates = {
        bar.trade_date
        for bars in histories.values()
        for bar in bars
    }
    total_bars = sum(len(bars) for bars in histories.values())
    config = BacktestConfig(
        starting_cash_rial=float(virtual_cash),
        risk_per_trade_pct=0.006,
        max_single_position_pct=0.50,
        max_gross_exposure_pct=0.50,
        signal_every_n_bars=3,
        signal_lookback_bars=120,
        max_orders_per_day=6,
        max_open_positions=1,
        max_holding_bars=60,
    )
    result = run_backtest(
        histories,
        config,
        market_context_by_timestamp=context_by_timestamp,
    )

    print("RESULT=PAPER_BACKTEST_COMPLETE")
    print("CAPITAL_TYPE=VIRTUAL_NOT_BROKER_BALANCE")
    print(f"VIRTUAL_STARTING_CAPITAL_RIAL={virtual_cash}")
    print(f"SYMBOLS_REQUESTED={len(selected)}")
    print(f"SYMBOLS_WITH_VALID_HISTORY={len(histories)}")
    print(f"HISTORY_REQUEST_FAILURES={failed_histories}")
    print(f"SESSIONS_COVERED={len(all_dates)}")
    print(f"MARKET_CONTEXT_SNAPSHOTS={len(context_by_timestamp)}")
    print(f"SAMPLED_BARS={total_bars}")
    print(f"PAPER_TRADES={result.trade_count}")
    print(f"WIN_RATE_PCT={result.win_rate_pct:.4f}")
    print(f"NET_PNL_RIAL={result.net_pnl_rial:.2f}")
    print(f"RETURN_PCT={result.total_return_pct:.4f}")
    print(
        "PROFIT_FACTOR="
        + (f"{result.profit_factor:.4f}" if result.profit_factor is not None else "NOT_DEFINED")
    )
    print(f"MAX_DRAWDOWN_PCT={result.max_drawdown_pct:.4f}")
    print(f"DATA_QUALITY={result.data_quality}")
    print(f"EXECUTION_MODEL={result.execution_model}")
    if len(all_dates) < 5:
        print("VALIDATION_STATUS=INSUFFICIENT_SESSIONS_FOR_STABILITY_CLAIM")
    else:
        print("VALIDATION_STATUS=RESEARCH_SAMPLE_ONLY_NEEDS_OUT_OF_SAMPLE_WALK_FORWARD")
    print("PRIVATE_ACCOUNT_DATA_USED=false")
    print("LIVE_ORDERS_ENABLED=false")
    return 0


if __name__ == "__main__":
    sys.exit(main())
