"""Read-only backfill of adjusted daily history for the latest broker session."""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .broker_market_feed import BrokerMarketFeedError, fetch_broker_universe
from .daily_history import BOURSE_VIEW_QUALITY, QUALITY, fetch_daily_history
from .daily_signal_scan import (
    MAX_UNIVERSE,
    MIN_HISTORY_BARS,
    MIN_SYMBOLS,
    WORKERS,
    select_broker_history_universe,
)

TEHRAN = ZoneInfo("Asia/Tehran")


def _write_summary(text: str) -> None:
    print(text)
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        try:
            with open(target, "a", encoding="utf-8") as handle:
                handle.write(text + "\n")
        except OSError:
            print("SUMMARY_WRITE=FAILED")


def main() -> int:
    requested_date = int(datetime.now(TEHRAN).strftime("%Y%m%d"))
    try:
        universe = fetch_broker_universe(requested_date)
    except (BrokerMarketFeedError, ValueError) as exc:
        _write_summary(
            "RESULT=SESSION_UNIVERSE_UNAVAILABLE\n"
            f"DETAIL_CODE={type(exc).__name__}\n"
            "LIVE_ORDERS_ENABLED=false"
        )
        return 2

    session_date = int(universe.get("trade_date") or 0)
    if session_date < 20100101 or session_date > requested_date:
        _write_summary("RESULT=INVALID_SESSION_DATE\nLIVE_ORDERS_ENABLED=false")
        return 2

    rotation_slot = int(datetime.now(TEHRAN).timestamp() // (7 * 86400))
    selected_date, selected = select_broker_history_universe(
        universe,
        expected_trade_date=session_date,
        max_symbols=MAX_UNIVERSE,
        rotation_slot=rotation_slot,
    )
    if selected_date != session_date or len(selected) < MIN_SYMBOLS:
        _write_summary(
            "RESULT=INSUFFICIENT_SESSION_UNIVERSE\n"
            f"SESSION_DATE={session_date}\n"
            f"UNIVERSE_ROWS={len(universe.get('rows') or [])}\n"
            f"SELECTED={len(selected)}\n"
            "LIVE_ORDERS_ENABLED=false"
        )
        return 2

    ready = 0
    failed = 0
    total_bars = 0
    mofid_sources = 0
    tsetmc_sources = 0
    latest_dates: list[int] = []

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [pool.submit(fetch_daily_history, item) for item in selected]
        for future in as_completed(futures):
            try:
                key, bars, has_error = future.result()
            except Exception:
                failed += 1
                continue
            if has_error or len(bars) < MIN_HISTORY_BARS:
                failed += 1
                continue
            bar_dates = [int(bar.trade_date) for bar in bars]
            latest_date = max(bar_dates, default=0)
            if latest_date != session_date:
                failed += 1
                continue
            qualities = {str(bar.quality) for bar in bars}
            if qualities == {BOURSE_VIEW_QUALITY}:
                mofid_sources += 1
            elif qualities == {QUALITY}:
                tsetmc_sources += 1
            else:
                failed += 1
                continue
            ready += 1
            total_bars += len(bars)
            latest_dates.append(latest_date)

    status = "READY" if ready >= MIN_SYMBOLS else "INSUFFICIENT_HISTORY_COVERAGE"
    report = (
        "### Daily history backfill (read-only)\n\n"
        f"- Result: **{status}**\n"
        f"- Session date: **{session_date}**\n"
        f"- Instruments selected: **{len(selected)}**\n"
        f"- Instruments with at least {MIN_HISTORY_BARS} bars and a matching latest date: **{ready}**\n"
        f"- Instruments failed or with incomplete history: **{failed}**\n"
        f"- Total validated daily bars: **{total_bars}**\n"
        f"- Mofid adjusted-history sources: **{mofid_sources}**\n"
        f"- TSETMC history sources: **{tsetmc_sources}**\n"
        f"- Latest bar matches session date: **{bool(latest_dates) and all(day == session_date for day in latest_dates)}**\n"
        "- Real-time freshness verified: **false**\n"
        "- Live orders enabled: **false**"
    )
    _write_summary(report)
    return 0 if ready >= MIN_SYMBOLS else 2


if __name__ == "__main__":
    raise SystemExit(main())
