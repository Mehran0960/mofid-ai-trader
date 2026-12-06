"""Non-sensitive smoke test for the public Cloudflare market monitor.

This probe never requests the private broker session or submits an order.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, time as dt_time
from zoneinfo import ZoneInfo

BASE_URL = "https://mofid-market-monitor.m-hoseyni-6966.workers.dev"
TEHRAN = ZoneInfo("Asia/Tehran")
ALLOWED_WEEKDAYS = frozenset({5, 6, 0, 1, 2})
SESSION_START = dt_time(8, 45)
SESSION_END = dt_time(12, 35)
MAX_DATA_AGE_SECONDS = 180


def is_market_session_open(now: datetime | None = None) -> bool:
    current = now or datetime.now(TEHRAN)
    return (
        current.weekday() in ALLOWED_WEEKDAYS
        and SESSION_START <= current.timetz().replace(tzinfo=None) <= SESSION_END
    )


def current_data_problem(health: dict, latest: dict, context: dict, now: datetime | None = None) -> str | None:
    """Fail closed only while the Tehran equity session should be producing data."""
    current = now or datetime.now(TEHRAN)
    if not is_market_session_open(current):
        return None

    today = int(current.strftime("%Y%m%d"))
    last_run = health.get("last_run") or {}
    last_status = str(last_run.get("status") or "NO_RUN_YET")
    if last_status != "OK":
        return "LAST_RUN_" + last_status

    try:
        run_age = time.time() - (int(last_run.get("started_at_ms") or 0) / 1000)
    except (TypeError, ValueError, OverflowError):
        return "LAST_RUN_TIMESTAMP_INVALID"
    if run_age < -30 or run_age > MAX_DATA_AGE_SECONDS:
        return "LAST_RUN_STALE"

    snapshot_ms = health.get("latest_snapshot_ms")
    try:
        snapshot_age = time.time() - (int(snapshot_ms) / 1000)
    except (TypeError, ValueError, OverflowError):
        return "NO_LATEST_SNAPSHOT"
    if snapshot_age < -30 or snapshot_age > MAX_DATA_AGE_SECONDS:
        return "LATEST_SNAPSHOT_STALE"

    reported_rows = int(health.get("latest_snapshot_rows") or 0)
    if reported_rows < 25:
        return "INSUFFICIENT_LATEST_SNAPSHOT_ROWS"
    rows = latest.get("rows")
    if not isinstance(rows, list) or not rows:
        return "LATEST_SNAPSHOT_ROWS_UNAVAILABLE"
    if any(int(row.get("trade_date") or 0) != today for row in rows if isinstance(row, dict)):
        return "LATEST_SNAPSHOT_NOT_TODAY"

    context_rows = context.get("rows")
    if not isinstance(context_rows, list) or not context_rows:
        return "NO_LIVE_MARKET_CONTEXT"
    if int(context_rows[0].get("trade_date") or 0) != today:
        return "LIVE_MARKET_CONTEXT_NOT_TODAY"
    return None


def get_json(path: str) -> tuple[int, dict]:
    request = urllib.request.Request(
        BASE_URL + path,
        headers={"Accept": "application/json", "User-Agent": "mofid-monitor-health-check/1.0"},
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return response.status, json.loads(response.read(256_000).decode("utf-8"))


def main() -> int:
    try:
        status, health = get_json("/health")
        latest_status, latest = get_json("/latest?limit=5")
        context_status, context = get_json("/context-history?limit=3")
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        print("RESULT=MONITOR_HEALTH_UNAVAILABLE")
        print(f"DETAIL={type(exc).__name__}")
        return 1

    if status != 200 or health.get("service") != "mofid-equity-shadow":
        print("RESULT=MONITOR_HEALTH_INVALID")
        print(f"HTTP_STATUS={status}")
        return 2
    if health.get("live_orders_enabled") is not False:
        print("RESULT=UNEXPECTED_LIVE_ORDER_FLAG")
        return 3
    latest_count = int(health.get("latest_snapshot_rows") or 0)
    if latest_count < 0 or latest_count > 50:
        print("RESULT=MONITOR_LATEST_COUNT_INVALID")
        return 6
    rows = latest.get("rows")
    if latest_status != 200 or not isinstance(rows, list) or len(rows) > 5:
        print("RESULT=MONITOR_LATEST_INVALID")
        return 4
    context_rows = context.get("rows")
    if context_status != 200 or not isinstance(context_rows, list) or len(context_rows) > 3:
        print("RESULT=MONITOR_CONTEXT_INVALID")
        return 5

    last_run = health.get("last_run") or {}
    session_open = is_market_session_open()
    problem = current_data_problem(health, latest, context)
    if problem:
        print("RESULT=MONITOR_DATA_STALE")
        print(f"DETAIL={problem}")
        print(f"LAST_RUN_STATUS={last_run.get('status') or 'NO_RUN_YET'}")
        print(f"LAST_RUN_NOTE_CODE={last_run.get('note_code') or 'NONE'}")
        print(f"LATEST_SNAPSHOT_ROWS={len(rows)}")
        print("LIVE_ORDERS_ENABLED=false")
        print("PRIVATE_ACCOUNT_DATA_EXPOSED=false")
        return 7

    print("RESULT=MONITOR_HEALTH_OK")
    print(f"MARKET_SESSION_OPEN={str(session_open).lower()}")
    print(f"LIVE_ORDERS_ENABLED={str(health['live_orders_enabled']).lower()}")
    print(f"LATEST_SNAPSHOT_ROWS_REPORTED={int(health.get('latest_snapshot_rows') or 0)}")
    print(f"LATEST_SNAPSHOT_ROWS={len(rows)}")
    print(f"MARKET_CONTEXT_ROWS={len(context_rows)}")
    print(f"LAST_RUN_STATUS={last_run.get('status') or 'NO_RUN_YET'}")
    print(f"LAST_RUN_NOTE_CODE={last_run.get('note_code') or 'NONE'}")
    print("PRIVATE_ACCOUNT_DATA_EXPOSED=false")
    print("RAW_QUOTE_ROWS_LOGGED=false")
    return 0


if __name__ == "__main__":
    sys.exit(main())
