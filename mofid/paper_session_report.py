"""Multi-session Paper Trading report using TSETMC historical trade ticks.

Only public market data is retrieved. Raw ticks and private broker account data
are never logged. Ticks are aggregated to native one-minute OHLCV bars, and the
backtest is skipped if the native-history feed is unavailable or too thin.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from zoneinfo import ZoneInfo

from .backtest import BacktestConfig, run_backtest
from .tick_history import build_tick_minute_bars

TEHRAN = ZoneInfo("Asia/Tehran")
BASE_URL = "https://mofid-market-monitor.m-hoseyni-6966.workers.dev"
TSETMC_API = "https://cdn.tsetmc.com/api"
MAX_SYMBOLS = 15
MAX_HISTORY_DAYS = 8
MAX_WORKERS = 6
MIN_BARS_PER_SYMBOL_DAY = 90
MIN_SYMBOLS_FOR_SESSION = 5


def fetch_json(path: str, *, timeout: float = 25.0) -> dict:
    request = urllib.request.Request(
        BASE_URL + path,
        headers={
            "Accept": "application/json",
            "User-Agent": "mofid-paper-session-report/2.0",
        },
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read(5_000_000).decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("unexpected market-monitor JSON response")
    return payload


def fetch_tick_bars(item: dict, trade_date: int) -> tuple[str, int, list, bool]:
    """Fetch one public TSETMC session and aggregate it into 1-minute bars."""
    code = str(item.get("ins_code") or "")
    symbol = str(item.get("symbol") or "").strip()
    if not re.fullmatch(r"\d{5,24}", code) or not symbol:
        return "", trade_date, [], True

    url = f"{TSETMC_API}/Trade/GetTradeHistory/{code}/{trade_date}/false"
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json,text/plain,*/*",
            "User-Agent": "mofid-paper-session-report/2.0",
            "Referer": "https://www.tsetmc.com/",
        },
        method="GET",
    )
    last_error = False
    payload = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                if response.status != 200:
                    last_error = True
                    break
                payload = json.loads(response.read(8_000_000).decode("utf-8"))
                break
        except urllib.error.HTTPError as exc:
            last_error = True
            if exc.code in (403, 404, 410):
                break
            if exc.code == 429 or 500 <= exc.code < 600:
                time.sleep(0.5 * (attempt + 1))
                continue
            break
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
            last_error = True
            time.sleep(0.5 * (attempt + 1))

    if not isinstance(payload, dict):
        return f"{symbol}|{code}", trade_date, [], True
    rows = payload.get("tradeHistory")
    if not isinstance(rows, list) or not rows:
        return f"{symbol}|{code}", trade_date, [], False

    bars = build_tick_minute_bars(
        rows,
        symbol=f"{symbol}|{code}",
        trade_date=trade_date,
        session_start="09:00",
        session_end="12:30",
    )
    return f"{symbol}|{code}", trade_date, bars, False


def main() -> int:
    virtual_cash = int(os.environ.get("PAPER_STARTING_CASH_RIAL", "100000000"))
    if virtual_cash <= 0:
        print("RESULT=INVALID_VIRTUAL_CAPITAL")
        return 2

    try:
        health = fetch_json("/health")
        latest = fetch_json("/latest?limit=500")
        context_payload = fetch_json("/context-history?limit=2500")
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError) as exc:
        print("RESULT=MARKET_HISTORY_UNAVAILABLE")
        print(f"ERROR_TYPE={type(exc).__name__}")
        print("LIVE_ORDERS_ENABLED=false")
        return 1

    if health.get("service") != "mofid-equity-shadow" or health.get("live_orders_enabled") is not False:
        print("RESULT=INVALID_OR_UNSAFE_MARKET_MONITOR")
        print("LIVE_ORDERS_ENABLED=false")
        return 2

    latest_rows = latest.get("rows")
    context_rows = context_payload.get("rows")
    if not isinstance(latest_rows, list) or not latest_rows:
        print("RESULT=NO_MARKET_SNAPSHOTS")
        print("PAPER_TRADES=0")
        print("LIVE_ORDERS_ENABLED=false")
        return 0
    if not isinstance(context_rows, list) or len(context_rows) < 100:
        print("RESULT=INSUFFICIENT_MARKET_CONTEXT")
        print(f"CONTEXT_ROWS={len(context_rows) if isinstance(context_rows, list) else 0}")
        print("LIVE_ORDERS_ENABLED=false")
        return 0

    tehran_date = int(datetime.now(TEHRAN).strftime("%Y%m%d"))
    todays = [
        row for row in latest_rows
        if int(row.get("trade_date") or 0) == tehran_date
    ]
    if not todays:
        print("RESULT=NO_CURRENT_SESSION_SNAPSHOT")
        print("PAPER_TRADES=0")
        print("LIVE_ORDERS_ENABLED=false")
        return 0

    # Latest Worker rows are ordered by traded value, so this is a liquid universe.
    selected: list[dict] = []
    seen_codes: set[str] = set()
    for row in todays:
        code = str(row.get("ins_code") or "")
        if re.fullmatch(r"\d{5,24}", code) and code not in seen_codes:
            selected.append(row)
            seen_codes.add(code)
        if len(selected) >= MAX_SYMBOLS:
            break

    trade_dates = sorted(
        {
            int(row.get("trade_date") or 0)
            for row in context_rows
            if 20100101 <= int(row.get("trade_date") or 0) <= tehran_date
        },
        reverse=True,
    )[:MAX_HISTORY_DAYS]
    if tehran_date not in trade_dates or len(trade_dates) < 3:
        print("RESULT=INSUFFICIENT_RECENT_SESSION_DATES")
        print(f"TRADING_DATES_AVAILABLE={len(trade_dates)}")
        print("LIVE_ORDERS_ENABLED=false")
        return 0

    context_by_timestamp = {
        int(row["snapshot_slot_ms"]): row
        for row in context_rows
        if row.get("snapshot_slot_ms") is not None
    }

    tasks = [
        (item, trade_date)
        for item in selected
        for trade_date in trade_dates
    ]
    histories: dict[str, list] = {}
    sessions_by_symbol: dict[str, set[int]] = {}
    session_symbols: dict[int, set[str]] = {}
    empty_history_count = 0
    failed_history_count = 0
    tick_requests = len(tasks)

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {
            pool.submit(fetch_tick_bars, item, trade_date): (item, trade_date)
            for item, trade_date in tasks
        }
        for future in as_completed(futures):
            try:
                key, date, bars, failed = future.result()
            except Exception:
                failed_history_count += 1
                continue
            if failed:
                failed_history_count += 1
                continue
            if not bars:
                empty_history_count += 1
                continue
            if len(bars) < MIN_BARS_PER_SYMBOL_DAY:
                empty_history_count += 1
                continue
            histories.setdefault(key, []).extend(bars)
            sessions_by_symbol.setdefault(key, set()).add(date)
            session_symbols.setdefault(date, set()).add(key)

    eligible_dates = {
        date for date, symbols in session_symbols.items()
        if len(symbols) >= MIN_SYMBOLS_FOR_SESSION
    }
    if tehran_date not in eligible_dates:
        print("RESULT=INSUFFICIENT_NATIVE_TICK_DATA")
        print(f"SYMBOLS_REQUESTED={len(selected)}")
        print(f"TICK_REQUESTS={tick_requests}")
        print(f"TICK_REQUEST_FAILURES={failed_history_count}")
        print(f"EMPTY_OR_THIN_HISTORIES={empty_history_count}")
        print(f"CURRENT_SESSION_SYMBOLS_WITH_BARS={len(session_symbols.get(tehran_date, set()))}")
        print("DATA_SOURCE=TSETMC_TRADE_HISTORY")
        print("PAPER_TRADES=0")
        print("LIVE_ORDERS_ENABLED=false")
        return 0

    # Exclude old dates that produced only a few valid tick histories.
    for key in list(histories):
        histories[key] = [
            bar for bar in histories[key]
            if bar.trade_date in eligible_dates
        ]
        if not histories[key]:
            del histories[key]

    histories = {
        key: bars for key, bars in histories.items()
        if sum(1 for bar in bars if bar.trade_date == tehran_date) >= MIN_BARS_PER_SYMBOL_DAY
    }
    if len(histories) < MIN_SYMBOLS_FOR_SESSION:
        print("RESULT=INSUFFICIENT_LIQUID_NATIVE_UNIVERSE")
        print(f"SYMBOLS_WITH_NATIVE_HISTORY={len(histories)}")
        print("PAPER_TRADES=0")
        print("LIVE_ORDERS_ENABLED=false")
        return 0

    all_dates = {
        bar.trade_date for bars in histories.values() for bar in bars
    }
    total_bars = sum(len(bars) for bars in histories.values())
    config = BacktestConfig(
        starting_cash_rial=float(virtual_cash),
        risk_per_trade_pct=0.005,
        max_daily_loss_pct=0.015,
        max_total_drawdown_pct=0.20,
        max_single_position_pct=0.35,
        max_gross_exposure_pct=0.70,
        signal_every_n_bars=3,
        signal_lookback_bars=120,
        max_orders_per_day=2,
        max_open_positions=2,
        max_holding_bars=60,
        min_net_edge_pct=0.005,
        signal_strategy="trend_confluence",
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
    print(f"SYMBOLS_WITH_NATIVE_HISTORY={len(histories)}")
    print(f"TICK_REQUESTS={tick_requests}")
    print(f"TICK_REQUEST_FAILURES={failed_history_count}")
    print(f"EMPTY_OR_THIN_HISTORIES={empty_history_count}")
    print(f"SESSIONS_COVERED={len(all_dates)}")
    print(f"SESSIONS_WITH_CROSS_SECTION={len(eligible_dates)}")
    print(f"MARKET_CONTEXT_SNAPSHOTS={len(context_by_timestamp)}")
    print(f"NATIVE_MINUTE_BARS={total_bars}")
    print(f"PAPER_TRADES={result.trade_count}")
    print(f"WIN_RATE_PCT={result.win_rate_pct:.4f}")
    print(f"NET_PNL_RIAL={result.net_pnl_rial:.2f}")
    print(f"RETURN_PCT={result.total_return_pct:.4f}")
    print(
        "PROFIT_FACTOR="
        + (f"{result.profit_factor:.4f}" if result.profit_factor is not None else "NOT_DEFINED")
    )
    print(f"MAX_DRAWDOWN_PCT={result.max_drawdown_pct:.4f}")
    print(f"DATA_SOURCE=TSETMC_TRADE_HISTORY_TICK_LEVEL")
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
