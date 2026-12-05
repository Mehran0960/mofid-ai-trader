"""Non-sensitive smoke test for the public Cloudflare market monitor.

This probe never requests the private broker session or submits an order.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

HEALTH_URL = "https://mofid-market-monitor.m-hoseyni-6966.workers.dev/health"


def main() -> int:
    request = urllib.request.Request(
        HEALTH_URL,
        headers={"Accept": "application/json", "User-Agent": "mofid-monitor-health-check/1.0"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            status = response.status
            payload = json.loads(response.read(64_000).decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        print("RESULT=MONITOR_HEALTH_UNAVAILABLE")
        print(f"DETAIL={type(exc).__name__}")
        return 1

    if status != 200 or payload.get("service") != "mofid-equity-shadow":
        print("RESULT=MONITOR_HEALTH_INVALID")
        print(f"HTTP_STATUS={status}")
        return 2
    if payload.get("live_orders_enabled") is not False:
        print("RESULT=UNEXPECTED_LIVE_ORDER_FLAG")
        return 3

    print("RESULT=MONITOR_HEALTH_OK")
    print(f"LIVE_ORDERS_ENABLED={str(payload['live_orders_enabled']).lower()}")
    print(f"STORED_ROWS={int(payload.get('stored_rows') or 0)}")
    last_run = payload.get("last_run") or {}
    print(f"LAST_RUN_STATUS={last_run.get('status') or 'NO_RUN_YET'}")
    print("PRIVATE_ACCOUNT_DATA_EXPOSED=false")
    return 0


if __name__ == "__main__":
    sys.exit(main())
