"""One-shot read-only connectivity check. Logs only provider health and row count."""
from __future__ import annotations

import sys

from .market_data import MarketDataUnavailable, fetch_market_watch


def main() -> int:
    try:
        snapshot = fetch_market_watch()
    except MarketDataUnavailable as exc:
        print("RESULT=MARKET_DATA_UNAVAILABLE")
        print(f"DETAIL={exc}")
        return 1
    except Exception as exc:
        print("RESULT=MARKET_DATA_ERROR")
        print(f"DETAIL={type(exc).__name__}")
        return 2

    print("RESULT=MARKET_DATA_OK")
    print(f"ROW_COUNT={snapshot['row_count']}")
    print(f"FETCHED_AT_UTC={snapshot['fetched_at_utc']}")
    print("RAW_QUOTES_LOGGED=false")
    return 0


if __name__ == "__main__":
    sys.exit(main())
