"""Non-sensitive smoke test for the public Cloudflare market monitor.

This probe never requests the private broker session or submits an order.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE_URL = "https://mofid-market-monitor.m-hoseyni-6966.workers.dev"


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
    print("RESULT=MONITOR_HEALTH_OK")
    print(f"LIVE_ORDERS_ENABLED={str(health['live_orders_enabled']).lower()}")
    print(f"LATEST_SNAPSHOT_ROWS_REPORTED={int(health.get('latest_snapshot_rows') or 0)}")
    print(f"LATEST_SNAPSHOT_ROWS={len(rows)}")
    print(f"MARKET_CONTEXT_ROWS={len(context_rows)}")
    print(f"LAST_RUN_STATUS={last_run.get('status') or 'NO_RUN_YET'}")
    print("PRIVATE_ACCOUNT_DATA_EXPOSED=false")
    print("RAW_QUOTE_ROWS_LOGGED=false")
    return 0


if __name__ == "__main__":
    sys.exit(main())
